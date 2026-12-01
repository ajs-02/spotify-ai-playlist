import copy
import os
import io
import json
import sys
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from playlist.ingestion import ProviderFailure, ReviewInput, export_catalog, ingest_batch, ingest_review


@pytest.fixture
def database():
    base = os.environ["TEST_DATABASE_URL"]
    schema = "batch_" + uuid4().hex
    with psycopg.connect(base, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    try:
        yield make_conninfo(base, options=f"-c search_path={schema}")
    finally:
        with psycopg.connect(base, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.fixture
def albums():
    recording_id = str(uuid4())
    reviews, releases = [], {}
    for index in range(2):
        release_id = str(uuid4())
        reviews.append(ReviewInput.model_validate({
            "source": f"test:review-{index}", "artist": "Artist", "album": f"Album {index}",
            "published": "2020-01-01", "edition_id": release_id,
            "edition_date": "2019-01-01", "country": "US", "track_titles": ["Song"],
            "resolution_note": "Curator verified original edition.",
            "passages": [{"text": "Song is quiet", "scope": "recording", "track_titles": ["Song"]}],
        }))
        releases[release_id] = {
            "id": release_id, "title": f"Album {index}", "date": "2019-01-01", "country": "US",
            "artist-credit": [{"name": "Artist"}], "media": [{"tracks": [
                {"title": "Song", "length": 200000,
                 "recording": {"id": recording_id.upper() if index else recording_id, "title": "Song"}}]}],
        }
    def provider(url):
        if "musicbrainz.org" in url:
            return copy.deepcopy(releases[url.split("/release/")[1].split("?")[0]])
        if "low-level" in url:
            return {"rhythm": {"bpm": 100}, "tonal": {"key_key": "A", "key_scale": "minor"}}
        return {"highlevel": {}}
    return reviews, provider, recording_id


def test_resume_after_interruption_skips_completed_albums(database, albums, tmp_path):
    reviews, provider, recording_id = albums
    def interrupt(url):
        if str(reviews[1].edition_id) in url:
            raise KeyboardInterrupt()
        return provider(url)
    with pytest.raises(KeyboardInterrupt):
        ingest_batch(database, reviews, tmp_path, get_json=interrupt)
    assert len(export_catalog(database)["reviews"]) == 1

    def resume(url):
        assert str(reviews[0].edition_id) not in url
        return provider(url)
    result = ingest_batch(database, reviews, tmp_path, get_json=resume)
    assert result["resumed"] == [reviews[0].source]
    snapshot = export_catalog(database)
    assert len(snapshot["reviews"]) == 2
    assert [r["recording_id"] for r in snapshot["recordings"]] == [recording_id]
    assert len(snapshot["memberships"]) == 2
    assert all(r["passages"][0]["recording_ids"] == [recording_id] for r in snapshot["reviews"])

    def offline(url):
        pytest.fail(f"Completed inputs must not fetch {url}")
    repeated = ingest_batch(database, reviews + reviews, tmp_path, get_json=offline)
    assert len(repeated["reports"]) == 2
    assert export_catalog(database) == snapshot


def test_shared_normalized_recording_reuses_selected_responses_after_restart(database, albums, tmp_path):
    reviews, provider, recording_id = albums
    ingest_batch(database, [reviews[0]], tmp_path, get_json=provider)

    def cached(url):
        assert "acousticbrainz.org" not in url, "Shared recording must use its selected cached responses"
        return provider(url)
    ingest_batch(database, [reviews[1]], tmp_path, get_json=cached)
    snapshot = export_catalog(database)
    assert len(snapshot["memberships"]) == 2
    recording, = snapshot["recordings"]
    assert recording["recording_id"] == recording_id
    assert recording["eligible"]
    assert all(p["submission_offset"] == 0 and p["url"].endswith("?n=0")
               for p in recording["provenance"])


@pytest.mark.parametrize("outcome", ["ambiguous", "missing", "invalid_features", "permanent", "transient"])
def test_outcomes_stay_outside_eligible_catalog_and_only_transient_failures_retry(
        database, albums, tmp_path, outcome):
    reviews, provider, _ = albums
    requests = []
    def unavailable(url):
        requests.append(url)
        document = provider(url)
        if "musicbrainz.org" in url:
            if outcome == "ambiguous":
                document["title"] = "Wrong version"
            return document
        if outcome == "missing":
            return None
        if outcome == "invalid_features" and "low-level" in url:
            document["rhythm"]["bpm"] = 0
        if outcome in {"permanent", "transient"} and "high-level" in url:
            raise ProviderFailure("http_503" if outcome == "transient" else "http_403")
        return document
    result = ingest_batch(database, reviews, tmp_path, get_json=unavailable)
    assert not any(r["eligible"] for r in export_catalog(database)["recordings"])
    for report in result["reports"]:
        assert not report["eligible"]
        assert report[{"ambiguous": "rejected", "missing": "missing", "invalid_features": "invalid_features",
                       "permanent": "failures", "transient": "failures"}[outcome]]
    # A shared failure is attempted only once per batch, even across albums.
    assert len(requests) == len(set(requests))
    retried = []
    def recover(url):
        assert outcome == "transient", "Terminal outcomes must not retry"
        assert "high-level?n=0" in url, "Only the failed request should be retried"
        retried.append(url)
        return provider(url)
    resumed = ingest_batch(database, reviews, tmp_path, get_json=recover)
    if outcome == "transient":
        assert len(retried) == 1
        assert all(r["retained"] and not r["failures"] for r in resumed["reports"])
        assert len(export_catalog(database)["memberships"]) == 2
    else:
        assert resumed["resumed"] == [r.source for r in reviews]
        assert resumed["reports"] == result["reports"]


def test_checkpoint_commit_failure_rolls_back_catalog_and_resumes_offline(database, albums, tmp_path):
    reviews, provider, _ = albums
    ingest_batch(database, [], tmp_path, get_json=provider)
    before = export_catalog(database)
    # Fail at COMMIT, after both catalog and checkpoint writes have executed.
    with psycopg.connect(database) as connection:
        connection.execute("""CREATE FUNCTION interrupt_commit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'injected interruption'; END $$;
            CREATE CONSTRAINT TRIGGER interrupt_commit AFTER INSERT ON ingestion_checkpoints
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION interrupt_commit();""")
    with pytest.raises(psycopg.Error, match="injected interruption"):
        ingest_batch(database, [reviews[0]], tmp_path, get_json=provider)
    assert export_catalog(database) == before
    with psycopg.connect(database) as connection:
        connection.execute("DROP TRIGGER interrupt_commit ON ingestion_checkpoints")
    def offline(url):
        pytest.fail(f"Fetched response must survive a later catalog rollback: {url}")
    resumed = ingest_batch(database, [reviews[0]], tmp_path, get_json=offline)
    assert resumed["resumed"] == []
    assert resumed["reports"][0]["retained"]
    assert len(export_catalog(database)["reviews"]) == 1


def test_batch_command_writes_repeatable_snapshot_and_report(database, albums, tmp_path, monkeypatch, capsys):
    from playlist.cli import main
    reviews, provider, _ = albums
    manifest = tmp_path / "batch.json"
    manifest.write_text(json.dumps({"schema_version": 1, "reviews": [r.model_dump(mode="json") for r in reviews]}), encoding="utf-8-sig")
    output = tmp_path / "output"
    monkeypatch.setenv("DATABASE_URL", database)
    monkeypatch.setattr(sys, "argv", ["playlist", "ingest-batch", "--input", str(manifest), "--output", str(output)])
    monkeypatch.setattr("playlist.ingestion.urlopen", lambda request, timeout: io.BytesIO(json.dumps(provider(request.full_url)).encode()))
    assert main() == 0
    snapshot_path, = output.glob("catalog-*.json")
    snapshot = json.loads(snapshot_path.read_text())
    assert snapshot == export_catalog(database)
    assert snapshot_path.name == f"catalog-{snapshot['catalog_version']}.json"
    def offline(*args, **kwargs):
        pytest.fail("Repeated CLI run should be offline")
    monkeypatch.setattr("playlist.ingestion.urlopen", offline)
    assert main() == 0
    assert len(list(output.glob("catalog-*.json"))) == 1
    reports = [json.loads(p.read_text()) for p in output.glob("batch-*.json")]
    assert len(reports) == 2
    assert all(r["catalog_version"] == snapshot["catalog_version"] for r in reports)
    assert sorted(len(r["resumed"]) for r in reports) == [0, 2]
    assert "Catalog export:" in capsys.readouterr().out


def test_changed_manifest_replaces_checkpoint_and_revalidates_evidence(database, albums, tmp_path):
    reviews, provider, _ = albums
    ingest_batch(database, reviews, tmp_path, get_json=provider)
    changed = reviews[0].model_copy(deep=True)
    changed.passages[0] = changed.passages[0].model_copy(update={"text": "Corrected review evidence"})
    def offline(url):
        pytest.fail(f"Manifest corrections must reuse selected provider responses: {url}")
    result = ingest_batch(database, [changed, reviews[1]], tmp_path, get_json=offline)
    assert result["resumed"] == [reviews[1].source]
    snapshot = export_catalog(database)
    assert next(r for r in snapshot["reviews"] if r["source"] == changed.source)["passages"][0]["text"] == "Corrected review evidence"
    # Reverting an input must not find a historical checkpoint for the old input.
    ingest_batch(database, reviews, tmp_path, get_json=offline)
    snapshot = export_catalog(database)
    assert next(r for r in snapshot["reviews"] if r["source"] == changed.source)["passages"][0]["text"] == "Song is quiet"


def test_conflicting_inputs_fail_before_any_album_is_written(database, albums, tmp_path):
    reviews, provider, _ = albums
    changed = reviews[0].model_copy(update={"album": "Conflicting album"})
    before = export_catalog(database)
    with pytest.raises(ValueError, match="conflicting"):
        ingest_batch(database, reviews + [changed], tmp_path, get_json=provider)
    assert export_catalog(database) == before


def test_single_review_refresh_invalidates_its_batch_checkpoint(database, albums, tmp_path):
    reviews, provider, _ = albums
    ingest_batch(database, reviews, tmp_path, get_json=provider)
    changed = reviews[0].model_copy(deep=True)
    changed.passages[0] = changed.passages[0].model_copy(update={"text": "Fresh evidence"})
    ingest_review(database, changed, tmp_path, get_json=provider)
    result = ingest_batch(database, reviews, tmp_path, get_json=provider)
    assert result["resumed"] == [reviews[1].source]
    assert next(r for r in export_catalog(database)["reviews"] if r["source"] == changed.source)["passages"][0]["text"] == "Song is quiet"
