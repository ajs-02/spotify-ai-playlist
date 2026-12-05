import csv
import json
from uuid import UUID

import pytest

from playlist.preparation import select_reviews, discover_editions, export_candidates


def dataset(path):
    rows = []
    for i in range(8):
        rows.append({"artist": f"Artist {i}", "album": f"Album {i}", "year_released": "2020",
                     "reviewed": "January 1, 2020", "genre": "Rock" if i % 2 else "Electronic",
                     "small_text": f"Album {i} is an original studio album.", "review": "Evidence body"})
    rows.append({**rows[0], "reviewed": "January 1, 2023"})
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return rows


def test_selection_pins_dataset_rows_and_cutoff_before_network(tmp_path):
    source = tmp_path / "reviews.csv"
    dataset(source)
    selection = select_reviews(source, tmp_path / "selection.json", limit=6)
    assert len(selection["reviews"]) == 6
    assert {r["row"]["genre"] for r in selection["reviews"]} == {"Rock", "Electronic"}
    assert all(r["row"]["reviewed"] == "January 1, 2020" for r in selection["reviews"])
    assert selection["excluded"]["after_cutoff"] == 1
    assert select_reviews(source, tmp_path / "selection.json", limit=6) == selection
    source.write_text(source.read_text() + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="different"):
        select_reviews(source, tmp_path / "selection.json", limit=6)


def test_discovery_retains_ambiguity_and_caches_only_musicbrainz(tmp_path):
    source = tmp_path / "reviews.csv"
    rows = dataset(source)
    selection = select_reviews(source, tmp_path / "selection.json", limit=1)
    row = selection["reviews"][0]["row"]
    rid = str(UUID(int=1))
    calls = []
    def provider(url):
        assert url.startswith("https://musicbrainz.org/ws/2/release/")
        calls.append(url)
        release = {"id": rid, "title": row["album"], "artist-credit": [{"name": row["artist"]}],
                   "date": "2020-01-01", "country": "US", "status": "Official", "media": [{"format": "CD", "tracks": [
                       {"title": "Song", "recording": {"id": str(UUID(int=50)), "title": "Song"}}]}]}
        return {"releases": [release], "count": 1} if "query=" in url else release
    report = discover_editions(selection, tmp_path / "discovery", get_json=provider)
    assert report["reviews"][0]["state"] == "needs_review"
    assert report["reviews"][0]["proposal"]["id"] == rid
    assert len(calls) == 2
    def offline(url):
        pytest.fail("Cached discovery must be repeatable offline")
    assert discover_editions(selection, tmp_path / "discovery", get_json=offline) == report


def test_export_requires_reviewed_evidence_and_preserves_unresolved_cases(tmp_path):
    source = tmp_path / "reviews.csv"
    dataset(source)
    selection = select_reviews(source, tmp_path / "selection.json", limit=2)
    chosen = selection["reviews"][0]
    row = chosen["row"]
    release = {"id": str(UUID(int=10)), "title": row["album"], "date": "2020-01-01", "country": "US",
               "status": "Official", "artist-credit": [{"name": row["artist"]}],
               "media": [{"tracks": [{"title": "Song", "length": 200000,
                                        "recording": {"id": str(UUID(int=99)), "title": "Song"}}]}]}
    discovery = {"selection_id": selection["selection_id"], "reviews": [
        {"row_id": chosen["row_id"], "state": "needs_review", "proposal": release},
        {"row_id": selection["reviews"][1]["row_id"], "state": "ambiguous", "proposal": None}]}
    decision = {"row_id": chosen["row_id"], "release_id": release["id"], "rationale": "Original reviewed program verified",
                "passage": row["small_text"], "version": "studio"}
    decisions = {"selection_id": selection["selection_id"], "decisions": [decision]}
    report = export_candidates(selection, discovery, decisions, tmp_path / "pool")
    assert report["unique_recordings"] == 1
    assert report["states"] == {"approved": 1, "ambiguous": 1}
    from playlist.coverage import CoverageInput
    pool = CoverageInput.model_validate_json((tmp_path / "pool" / "candidates.json").read_text())
    assert pool.candidates[0].review.passages[0].text == row["small_text"]
    assert selection["settings"]["dataset_sha256"] in pool.candidates[0].review.source
    decisions["decisions"][0]["passage"] = "Invented review text"
    with pytest.raises(ValueError, match="verbatim"):
        export_candidates(selection, discovery, decisions, tmp_path / "invalid")


def test_discovery_retries_outages_without_reselecting_or_repeating_cached_queries(tmp_path):
    from playlist.ingestion import ProviderFailure
    source = tmp_path / "reviews.csv"
    dataset(source)
    selection = select_reviews(source, tmp_path / "selection.json", limit=2)
    calls = []
    def outage(url):
        calls.append(url)
        if len(calls) == 1:
            raise ProviderFailure("http_503")
        return {"count": 0, "releases": []}
    report = discover_editions(selection, tmp_path / "discovery", get_json=outage)
    assert [r["state"] for r in report["reviews"]] == ["operational_failure", "missing"]
    retried = []
    def recover(url):
        retried.append(url)
        return {"count": 0, "releases": []}
    resumed = discover_editions(selection, tmp_path / "discovery", get_json=recover)
    assert retried == [calls[0]]
    assert all(r["state"] == "missing" for r in resumed["reviews"])
    assert resumed["selection_id"] == selection["selection_id"]


def test_select_command_writes_reusable_selection(tmp_path, monkeypatch, capsys):
    import sys
    from playlist.preparation import main
    source = tmp_path / "reviews.csv"
    dataset(source)
    monkeypatch.setattr(sys, "argv", ["prepare", "select", "--input", str(source),
                                     "--output", str(tmp_path / "output"), "--limit", "6"])
    assert main() == 0
    assert len(json.loads((tmp_path / "output" / "selection.json").read_text())["reviews"]) == 6
    assert "selection_id" in capsys.readouterr().out


@pytest.mark.parametrize("malformed", [{}, {"error": "temporary failure"}])
def test_malformed_release_is_operational_and_can_recover(tmp_path, malformed):
    source = tmp_path / "reviews.csv"
    dataset(source)
    selection = select_reviews(source, tmp_path / "selection.json", limit=1)
    row = selection["reviews"][0]["row"]
    release = {"id": str(UUID(int=10)), "title": row["album"], "date": "2020-01-01", "country": "US",
               "status": "Official", "artist-credit": [{"name": row["artist"]}],
               "media": [{"tracks": [{"title": "Song", "recording": {"id": str(UUID(int=99)), "title": "Song"}}]}]}
    def bad(url):
        return {"releases": [release], "count": 1} if "query=" in url else malformed
    report = discover_editions(selection, tmp_path / "discovery", get_json=bad)
    assert report["reviews"][0]["state"] == "operational_failure"
    def recover(url):
        assert "query=" not in url
        return release
    resumed = discover_editions(selection, tmp_path / "discovery", get_json=recover)
    assert resumed["reviews"][0]["state"] == "needs_review"


def test_empty_eligible_selection_reports_a_clear_input_error(tmp_path):
    source = tmp_path / "reviews.csv"
    dataset(source)
    source.write_text(source.read_text().replace("January 1, 2020", "January 1, 2023"))
    selection = select_reviews(source, tmp_path / "selection.json")
    with pytest.raises(ValueError, match="No eligible"):
        discover_editions(selection, tmp_path / "discovery")


def test_export_deduplicates_tracks_but_preserves_review_relationships_and_version_evidence(tmp_path):
    source = tmp_path / "reviews.csv"
    dataset(source)
    source.write_text(source.read_text().replace("is an original studio album.", "is a live concert album."))
    selection = select_reviews(source, tmp_path / "selection.json", limit=2)
    discovery = {"selection_id": selection["selection_id"], "reviews": []}
    decisions = {"selection_id": selection["selection_id"], "decisions": []}
    for i, chosen in enumerate(selection["reviews"]):
        row = chosen["row"]
        track = {"title": "Song (live)", "recording": {"id": str(UUID(int=99)).upper(), "title": "Song"}}
        release = {"id": str(UUID(int=i + 10)), "title": row["album"], "date": "2020", "country": "US",
                   "status": "Official", "artist-credit": [{"name": row["artist"]}],
                   "media": [{"tracks": [track, track]}]}
        discovery["reviews"].append({"row_id": chosen["row_id"], "state": "needs_review", "proposal": release})
        decisions["decisions"].append({"row_id": chosen["row_id"], "release_id": release["id"],
            "rationale": "Reviewed live edition", "passage": row["small_text"], "version": "live"})
    with pytest.raises(ValueError, match="evidence"):
        export_candidates(selection, discovery, decisions, tmp_path / "pool")
    for decision in decisions["decisions"]:
        decision["version_evidence"] = "live concert album"
    report = export_candidates(selection, discovery, decisions, tmp_path / "pool")
    assert report["unique_recordings"] == 1
    assert report["relationships"] == 2
    assert report["states"] == {"approved": 2}
    candidates = json.loads((tmp_path / "pool" / "candidates.json").read_text())["candidates"]
    assert all(c["version"] == "live" for c in candidates)
    assert len({c["review"]["source"] for c in candidates}) == 2


def test_malformed_search_fields_can_recover_and_null_fields_are_supported(tmp_path):
    source = tmp_path / "reviews.csv"
    dataset(source)
    selection = select_reviews(source, tmp_path / "selection.json", limit=1)
    row = selection["reviews"][0]["row"]
    release = {"id": str(UUID(int=10)), "title": row["album"], "date": "2020", "country": "US",
               "status": "Official", "artist-credit": [{"name": row["artist"], "joinphrase": None}],
               "media": [{"tracks": [{"title": "Song", "recording": {"id": str(UUID(int=99)), "title": "Song"}}]}]}
    def bad(url):
        return {"count": 1, "releases": [{**release, "disambiguation": 42}]}
    first = discover_editions(selection, tmp_path / "discovery", get_json=bad)
    assert first["reviews"][0]["state"] == "operational_failure"
    requests = []
    def recover(url):
        requests.append(url)
        return {"count": 1, "releases": [{**release, "disambiguation": None}]} if "query=" in url else release
    second = discover_editions(selection, tmp_path / "discovery", get_json=recover)
    assert len(requests) == 2
    assert second["reviews"][0]["state"] == "needs_review"
