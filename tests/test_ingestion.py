import os
import copy
import pytest
from uuid import uuid4

from playlist.ingestion import ReviewInput, ingest_review, export_catalog
from playlist.ingestion import ProviderFailure


@pytest.fixture
def sample():
    rid, release_id = str(uuid4()), str(uuid4())
    review = ReviewInput.model_validate({
        "source": "test:" + release_id, "artist": "Artist", "album": "Album",
        "published": "2020-01-01", "edition_id": release_id,
        "edition_date": "2019-01-01", "country": "US", "track_titles": ["Song"],
        "resolution_note": "Original edition selected by track list.",
        "passages": [{"text": "Album context", "scope": "album"},
                     {"text": "Song has a quiet opening", "scope": "recording", "track_titles": ["Song"]}],
    })
    release = {"id": release_id, "title": "Album", "date": "2019-01-01", "country": "US",
               "artist-credit": [{"name": "Artist"}], "media": [{"tracks": [
                   {"title": "Song", "length": 200000, "recording": {"id": rid, "title": "Song"}}]}]}
    return review, release, rid


def test_failure_is_not_missing_and_empty_overlap_does_not_retain_review(sample, tmp_path):
    review, release, rid = sample
    def provider(url):
        if "musicbrainz.org" in url:
            return release
        if "low-level" in url:
            raise ProviderFailure("http_503")
        return None
    report = ingest_review(os.environ["TEST_DATABASE_URL"], review, tmp_path, get_json=provider)
    assert not report["retained"]
    assert report["missing"] == [{"recording_id": rid, "level": "high-level"}]
    assert report["failures"] == [{"recording_id": rid, "level": "low-level", "reason": "http_503"}]
    assert review.source not in [r["source"] for r in export_catalog(os.environ["TEST_DATABASE_URL"])["reviews"]]


@pytest.mark.parametrize("change", ["title", "id", "date", "tracks"])
def test_wrong_edition_is_rejected_before_feature_requests(sample, tmp_path, change):
    review, release, _ = sample
    if change == "tracks":
        release["media"][0]["tracks"][0]["title"] = "Song (live)"
    else:
        release[change] = "wrong"
    def provider(url):
        assert "musicbrainz.org" in url
        return release
    report = ingest_review(os.environ["TEST_DATABASE_URL"], review, tmp_path, get_json=provider)
    assert "edition" in report["rejected"]
    assert not report["retained"]


def test_shared_recording_preserves_multiple_review_relationships(sample, tmp_path):
    review, release, rid = sample
    def provider(url):
        if "musicbrainz.org" in url:
            return release
        return ({"rhythm": {"bpm": 100}, "tonal": {"key_key": "A", "key_scale": "minor"}}
                if "low-level" in url else {"highlevel": {}})
    dsn = os.environ["TEST_DATABASE_URL"]
    ingest_review(dsn, review, tmp_path, get_json=provider)
    other = review.model_dump(mode="json")
    other["edition_id"] = str(uuid4())
    other["source"] += "/second"
    release = copy.deepcopy(release)
    release["id"] = other["edition_id"]
    ingest_review(dsn, ReviewInput.model_validate(other), tmp_path, get_json=provider)
    exported = export_catalog(dsn)
    assert len([r for r in exported["recordings"] if r["recording_id"] == rid]) == 1
    assert len([r for r in exported["memberships"] if r["recording_id"] == rid]) == 2
    passages = next(r for r in exported["reviews"] if r["source"] == review.source)["passages"]
    assert [(p["scope"], p["recording_ids"]) for p in passages] == [("album", [rid]), ("recording", [rid])]


def test_nonfinite_features_are_ineligible_not_a_database_error(sample, tmp_path):
    review, release, rid = sample
    def provider(url):
        if "musicbrainz.org" in url:
            return release
        return {"rhythm": {"bpm": float("nan")}} if "low-level" in url else None
    report = ingest_review(os.environ["TEST_DATABASE_URL"], review, tmp_path, get_json=provider)
    assert report["retained"]
    assert report["invalid_features"] == [rid]


def test_wrong_acousticbrainz_identity_is_not_retained(sample, tmp_path):
    review, release, _ = sample
    def provider(url):
        if "musicbrainz.org" in url:
            return release
        if "high-level" in url:
            return None
        return {"rhythm": {"bpm": 100}, "metadata": {"tags": {"musicbrainz_recordingid": [str(uuid4())]}}}
    report = ingest_review(os.environ["TEST_DATABASE_URL"], review, tmp_path, get_json=provider)
    assert not report["retained"]
    assert report["failures"][0]["reason"] == "recording_identity_mismatch"


def test_outage_during_repeat_ingestion_preserves_prior_catalog(sample, tmp_path):
    review, release, _ = sample
    failed = False
    def provider(url):
        if "musicbrainz.org" in url:
            return release
        if "high-level" in url:
            return {"highlevel": {}}
        if failed:
            raise ProviderFailure("http_503")
        return {"rhythm": {"bpm": 120}, "tonal": {"key_key": "C", "key_scale": "major"}}
    dsn = os.environ["TEST_DATABASE_URL"]
    ingest_review(dsn, review, tmp_path, get_json=provider)
    before = export_catalog(dsn)
    failed = True
    report = ingest_review(dsn, review, tmp_path, get_json=provider)
    assert report["failures"]
    assert export_catalog(dsn) == before


@pytest.mark.parametrize("update", [{"published": "2023-01-01"},
    {"edition_id": None}, {"passages": [{"text": "Comparison", "scope": "recording", "track_titles": ["Other artist's song"]}]}])
def test_unsupported_review_inputs_are_rejected(sample, update):
    data = sample[0].model_dump(mode="json")
    data.update(update)
    with pytest.raises(ValueError):
        ReviewInput.model_validate(data)


def test_song_evidence_does_not_admit_other_album_tracks(sample, tmp_path):
    review, release, rid = sample
    data = review.model_dump(mode="json")
    data["passages"] = [data["passages"][1]]
    data["track_titles"].append("Unmentioned")
    other = str(uuid4())
    release["media"][0]["tracks"].append({"title": "Unmentioned", "length": 200000,
                                          "recording": {"id": other, "title": "Unmentioned"}})
    def provider(url):
        if "musicbrainz.org" in url:
            return release
        return {"rhythm": {"bpm": 120}, "tonal": {"key_key": "C", "key_scale": "major"}} if "low-level" in url else None
    dsn = os.environ["TEST_DATABASE_URL"]
    report = ingest_review(dsn, ReviewInput.model_validate(data), tmp_path, get_json=provider)
    assert report["eligible"] == [rid]
    rows = {r["recording_id"]: r for r in export_catalog(dsn)["recordings"]}
    assert rows[rid]["eligible"]
    assert not rows[other]["eligible"]


def test_clean_missing_refresh_removes_review_but_preserves_shared_recording(sample, tmp_path):
    review, release, rid = sample
    missing = False
    def provider(url):
        if "musicbrainz.org" in url:
            return release
        if missing or "high-level" in url:
            return None
        return {"rhythm": {"bpm": 120}, "tonal": {"key_key": "C", "key_scale": "major"}}
    dsn = os.environ["TEST_DATABASE_URL"]
    ingest_review(dsn, review, tmp_path, get_json=provider)
    second_data = review.model_dump(mode="json")
    second_data["source"] += "/other-review"
    second = ReviewInput.model_validate(second_data)
    ingest_review(dsn, second, tmp_path, get_json=provider)
    missing = True
    assert not ingest_review(dsn, review, tmp_path, get_json=provider)["retained"]
    exported = export_catalog(dsn)
    assert review.source not in [r["source"] for r in exported["reviews"]]
    assert next(r for r in exported["recordings"] if r["recording_id"] == rid)["eligible"]
    ingest_review(dsn, second, tmp_path, get_json=provider)
    assert rid not in [r["recording_id"] for r in export_catalog(dsn)["recordings"]]


@pytest.mark.parametrize("malformation", ["media", "recording_id"])
def test_malformed_musicbrainz_is_reported_as_failure(sample, tmp_path, malformation):
    review, release, _ = sample
    if malformation == "media":
        release["media"] = None
    else:
        del release["media"][0]["tracks"][0]["recording"]["id"]
    report = ingest_review(os.environ["TEST_DATABASE_URL"], review, tmp_path, get_json=lambda _: release)
    assert not report["retained"]
    assert report["failures"] == [{"provider": "musicbrainz", "reason": "invalid_response"}]


def test_review_overlap_is_repeatable_and_only_valid_tracks_are_eligible(tmp_path):
    release_id, first, second = (str(uuid4()) for _ in range(3))
    review = ReviewInput.model_validate({
        "source": "https://pitchfork.com/reviews/albums/test-" + release_id,
        "artist": "Test artist", "album": "Test album", "published": "2013-05-20",
        "passages": [{"text": "An album about travel.", "scope": "album"}],
        "edition_id": release_id, "edition_date": "2013-05-17", "country": "US",
        "track_titles": ["One", "Two", "One"],
        "resolution_note": "Controlled original edition, not the later remix.",
    })
    release = {"id": release_id, "title": "Test album", "date": "2013-05-17", "country": "US",
               "artist-credit": [{"name": "Test artist"}], "media": [{"tracks": [
                   {"title": title, "length": 180000, "recording": {"id": rid, "title": title}}
                   for title, rid in [("One", first.upper()), ("Two", second), ("One", first)]
               ]}]}
    requests = []

    def get_json(url):
        requests.append(url)
        if "musicbrainz.org" in url:
            return release
        if second in url and "low-level" in url:
            return {"rhythm": {"bpm": 0}}
        if "low-level" in url:
            return {"rhythm": {"bpm": 120}, "tonal": {"key_key": "C", "key_scale": "major"}}
        return {"highlevel": {"mood_happy": {"value": "happy", "probability": .8}}}

    dsn = os.environ["TEST_DATABASE_URL"]
    report = ingest_review(dsn, review, tmp_path, get_json=get_json)
    assert report["retained"] is True
    assert report["eligible"] == [first]
    assert len([u for u in requests if "acousticbrainz" in u]) == 4
    assert all(u.endswith("?n=0") for u in requests if "acousticbrainz" in u)
    before = export_catalog(dsn)
    ingest_review(dsn, review, tmp_path, get_json=get_json)
    assert export_catalog(dsn) == before
    records = {r["recording_id"]: r for r in before["recordings"]}
    assert records[first]["features"]["bpm"] == 120
    assert records[second]["eligible"] is False
    assert len(list(tmp_path.glob("*.json.gz"))) == 3
