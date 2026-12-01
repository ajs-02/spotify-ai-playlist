import json
from uuid import UUID

import pytest

from playlist.coverage import CoverageCandidate, freeze_coverage, measure_coverage
from playlist.ingestion import ProviderFailure


def candidate(index):
    return CoverageCandidate.model_validate({
        "recording_id": str(UUID(int=index + 1)), "track_title": f"Song {index}",
        "genre": "rock" if index % 2 else "electronic",
        "review": {
            "source": f"test:review-{index}", "dataset_source": "test:dataset-v1",
            "artist": f"Artist {index % 20}", "album": f"Album {index}",
            "published": "2020-01-01", "edition_id": str(UUID(int=index + 1000)),
            "edition_date": "1999" if index % 2 else "2010", "country": "US",
            "track_titles": [f"Song {index}"], "resolution_note": "Reviewed original program",
            "passages": [{"text": "Review evidence", "scope": "album"}],
        },
    })


def test_freeze_unique_ids_before_requests_preserves_provenance_and_never_replaces(tmp_path):
    candidates = [candidate(i) for i in range(510)]
    duplicate = candidates[0].model_copy(update={
        "review": candidates[0].review.model_copy(update={"source": "test:another-review"})})
    path = tmp_path / "sample.json"
    sample = freeze_coverage(candidates + [duplicate], path)
    assert len(sample.recordings) == 500
    assert len({r.recording_id for r in sample.recordings}) == 500
    assert sample.unique_candidates == 510
    assert {p.genre for r in sample.recordings for p in r.provenance} == {"rock", "electronic"}
    assert {p.review.edition_date for r in sample.recordings for p in r.provenance} == {"1999", "2010"}
    assert json.loads(path.read_text())["sample_id"] == sample.sample_id
    assert freeze_coverage(list(reversed(candidates + [duplicate])), path) == sample
    with pytest.raises(ValueError, match="different"):
        freeze_coverage(candidates[:500], path)
    with pytest.raises(ValueError, match="500"):
        freeze_coverage(candidates[:499], tmp_path / "short.json")


def provider(url):
    if "musicbrainz.org" in url:
        index = UUID(url.split("/release/")[1].split("?")[0]).int - 1000
        c = candidate(index)
        return {"id": str(c.review.edition_id), "title": c.review.album,
                "date": c.review.edition_date, "country": "US",
                "artist-credit": [{"name": c.review.artist}],
                "media": [{"tracks": [{"title": c.track_title, "length": 200000,
                    "recording": {"id": str(c.recording_id), "title": c.track_title}}]}]}
    if "low-level" in url:
        return {"rhythm": {"bpm": 120, "danceability": 1.2},
                "tonal": {"key_key": "A", "key_scale": "minor"}}
    return {"highlevel": {"mood_happy": {"value": "happy", "probability": 0.8},
                          "genre_dortmund": {"value": "rock", "probability": 0.7}}}


def test_measurement_keeps_failures_and_original_denominators(tmp_path):
    sample = freeze_coverage([candidate(i) for i in range(500)], tmp_path / "sample.json")
    requests = []
    def controlled(url):
        assert (tmp_path / "sample.json").exists()
        requests.append(url)
        document = provider(url)
        if "musicbrainz.org" in url:
            index = UUID(url.split("/release/")[1].split("?")[0]).int - 1000
            if index == 0:
                document["title"] = "Ambiguous edition"
            return document
        assert url.endswith("?n=0")
        index = UUID(url.split("/api/v1/")[1].split("/")[0]).int - 1
        if index == 1:
            return None
        if index == 2:
            raise ProviderFailure("http_503")
        if index == 3 and "low-level" in url:
            document["rhythm"].pop("danceability")
        if index == 4 and "low-level" in url:
            document["rhythm"]["bpm"] = -1
        return document
    report = measure_coverage(sample, tmp_path / "run", get_json=controlled)
    assert len(requests) == len(set(requests))
    assert len(report["recordings"]) == 500
    assert report["summary"]["denominator"] == 500
    assert report["summary"]["resolution"]["available"] == 499
    assert report["summary"]["resolution"]["ambiguous"] == 1
    assert report["summary"]["bpm"]["available"] == 496
    assert report["summary"]["bpm"]["missing"] == 1
    assert report["summary"]["bpm"]["operational_failure"] == 1
    assert report["summary"]["bpm"]["invalid"] == 1
    assert report["summary"]["joint_required"]["available"] == 496
    assert report["summary"]["joint_all"]["available"] == 495
    assert report["summary"]["joint_all"]["fraction"] == 0.99
    assert report["by_genre"]["electronic"]["denominator"] == 250
    assert report["by_period"]["1990s"]["denominator"] == 250
    assert report["sample_id"] == sample.sample_id
    assert report["complete"] is False
    assert json.loads((tmp_path / "run" / "report.json").read_text()) == report


def test_cli_freezes_then_measures_without_database_or_overwriting(tmp_path, monkeypatch, capsys):
    import io
    import sys
    from playlist.cli import main
    manifest = tmp_path / "input.json"
    manifest.write_text(json.dumps({"candidates": [candidate(i).model_dump(mode="json")
                                                 for i in range(500)]}), encoding="utf-8-sig")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr("playlist.coverage.time.sleep", lambda seconds: None)
    output = tmp_path / "coverage"
    monkeypatch.setattr(sys, "argv", ["playlist", "freeze-coverage", "--input", str(manifest),
                                     "--output", str(output)])
    def offline(*args, **kwargs):
        pytest.fail("Freezing must not query provider availability")
    monkeypatch.setattr("playlist.ingestion.urlopen", offline)
    assert main() == 0
    frozen = (output / "sample.json").read_bytes()
    monkeypatch.setattr(sys, "argv", ["playlist", "measure-coverage", "--input", str(output / "sample.json"),
                                     "--output", str(output)])
    monkeypatch.setattr("playlist.ingestion.urlopen", lambda request, timeout:
                        io.BytesIO(json.dumps(provider(request.full_url)).encode()))
    assert main() == 0
    assert (output / "sample.json").read_bytes() == frozen
    report_path, = output.glob("run-*/report.json")
    assert json.loads(report_path.read_text())["summary"]["joint_all"]["available"] == 500
    assert "Coverage report:" in capsys.readouterr().out


@pytest.mark.parametrize("change", [
    {"version": "live"}, {"version": "remix"}, {"track_title": "Unreviewed bonus track"},
    {"review_change": {"published": "2023-01-01"}},
    {"review_change": {"dataset_source": None}},
    {"review_change": {"passages": [{"text": "Other song", "scope": "recording", "track_titles": []}]}},
])
def test_sampling_rejects_unsupported_review_or_version(change):
    data = candidate(0).model_dump(mode="json")
    data["review"].update(change.get("review_change", {}))
    data.update({k: v for k, v in change.items() if k != "review_change"})
    with pytest.raises(ValueError):
        CoverageCandidate.model_validate(data)


def test_shared_recording_keeps_both_reviews_and_reports_identity_failure(tmp_path):
    candidates = [candidate(i) for i in range(500)]
    duplicate = candidates[0].model_copy(update={
        "review": candidates[0].review.model_copy(update={"source": "test:second-source"})})
    sample = freeze_coverage(candidates + [duplicate, duplicate], tmp_path / "sample.json")
    selected = next(r for r in sample.recordings if r.recording_id == candidates[0].recording_id)
    assert len(selected.provenance) == 2
    requests = []
    def wrong_identity(url):
        requests.append(url)
        document = provider(url)
        if str(candidates[0].recording_id) in url:
            document["metadata"] = {"tags": {"musicbrainz_recordingid": [str(UUID(int=99999))]}}
        return document
    report = measure_coverage(sample, tmp_path / "run", get_json=wrong_identity)
    assert len(requests) == len(set(requests))
    assert report["summary"]["bpm"]["operational_failure"] == 1
    assert report["summary"]["bpm"]["missing"] == 0
    assert report["summary"]["joint_all"]["available"] == 499
    assert report["complete"] is False


@pytest.mark.parametrize("outcome", ["outage", "malformed", "missing"])
def test_resolution_failures_never_shrink_sample_or_request_features(tmp_path, outcome):
    sample = freeze_coverage([candidate(i) for i in range(500)], tmp_path / "sample.json")
    def unavailable(url):
        assert "musicbrainz.org" in url
        if outcome == "outage":
            raise ProviderFailure("http_503")
        return {"media": None} if outcome == "malformed" else None
    report = measure_coverage(sample, tmp_path / "run", get_json=unavailable)
    state = {"outage": "operational_failure", "malformed": "operational_failure", "missing": "missing"}[outcome]
    assert report["summary"]["resolution"][state] == 500
    assert report["summary"]["joint_all"]["available"] == 0
    assert report["summary"]["bpm"]["not_attempted"] == 500
    assert report["summary"]["denominator"] == 500


def test_tampered_freeze_rejected_before_provider_requests(tmp_path):
    from playlist.coverage import CoverageSample
    sample = freeze_coverage([candidate(i) for i in range(500)], tmp_path / "sample.json")
    data = sample.model_dump(mode="json")
    data["recordings"][0]["provenance"][0]["genre"] = "changed"
    with pytest.raises(ValueError, match="hash"):
        CoverageSample.model_validate(data)


def test_many_artist_groups_cannot_exclude_later_genres_or_periods(tmp_path):
    candidates = []
    for i in range(603):
        data = candidate(i).model_dump(mode="json")
        data["genre"] = "ambient" if i < 600 or i == 602 else "rock"
        data["review"]["artist"] = f"Artist {i}"
        data["review"]["edition_date"] = "1990" if i < 600 else "2010" if i != 601 else "2020"
        candidates.append(CoverageCandidate.model_validate(data))
    sample = freeze_coverage(candidates, tmp_path / "sample.json")
    assert {p.genre for r in sample.recordings for p in r.provenance} == {"ambient", "rock"}
    assert {p.review.edition_date for r in sample.recordings for p in r.provenance} == {"1990", "2010", "2020"}


def test_wrong_release_id_is_an_operational_failure(tmp_path):
    sample = freeze_coverage([candidate(i) for i in range(500)], tmp_path / "sample.json")
    def wrong_release(url):
        assert "musicbrainz.org" in url
        document = provider(url)
        document["id"] = str(UUID(int=99999))
        return document
    report = measure_coverage(sample, tmp_path / "run", get_json=wrong_release)
    assert report["summary"]["resolution"]["operational_failure"] == 500
    assert report["complete"] is False
