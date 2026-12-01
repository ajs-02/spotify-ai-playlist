"""Prepare the reviewed-edition/AcousticBrainz overlap before playlist requests."""
import gzip
import hashlib
import json
import math
from datetime import date
from pathlib import Path
from typing import Any, Callable, Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID

import psycopg
from pydantic import Field, ValidationError, model_validator

from .contracts import Contract, Recording, Text

Json = dict[str, Any]
GetJson = Callable[[str], Json | None]


class ProviderFailure(Exception):
    """A provider request failed; this is not a missing recording."""


def fetch_json(url: str) -> Json | None:
    request = Request(url, headers={"User-Agent":
        "spotify-ai-playlist/0.1 (https://github.com/ajs-02/spotify-ai-playlist)",
        "Accept": "application/json"})
    try:
        with urlopen(request, timeout=30) as response:
            data = json.load(response)
        if not isinstance(data, dict):
            raise ProviderFailure("invalid_response")
        return data
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise ProviderFailure(f"http_{exc.code}") from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise ProviderFailure("transport_or_json_error") from None


class PassageInput(Contract):
    text: Text
    scope: Literal["album", "recording"]
    track_titles: list[str] = Field(default_factory=list)


class ReviewInput(Contract):
    source: Text
    dataset_source: str | None = None
    artist: Text
    album: Text
    published: date
    edition_id: UUID
    edition_date: Text
    country: Text
    track_titles: list[str] = Field(min_length=1)
    resolution_note: Text
    passages: list[PassageInput] = Field(min_length=1)

    @model_validator(mode="after")
    def check_evidence(self) -> "ReviewInput":
        if self.published.year > 2022:
            raise ValueError("Review publication must be through 2022")
        for passage in self.passages:
            if passage.scope == "recording" and not passage.track_titles:
                raise ValueError("Song-specific evidence requires explicit track references")
            if passage.scope == "album" and passage.track_titles:
                raise ValueError("Album evidence cannot claim song-specific references")
            if not set(passage.track_titles) <= set(self.track_titles):
                raise ValueError("Evidence references tracks outside the reviewed edition")
        return self


class BatchInput(Contract):
    reviews: list[ReviewInput] = Field(min_length=1)


DDL = """
CREATE TABLE IF NOT EXISTS curated_recordings (
    recording_id uuid PRIMARY KEY, payload jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS curated_releases (
    release_id uuid PRIMARY KEY, payload jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS curated_reviews (
    source text PRIMARY KEY, release_id uuid NOT NULL REFERENCES curated_releases,
    payload jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS curated_memberships (
    release_id uuid REFERENCES curated_releases,
    recording_id uuid REFERENCES curated_recordings,
    PRIMARY KEY (release_id, recording_id)
);
CREATE TABLE IF NOT EXISTS ingestion_attempts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    attempted_at timestamptz NOT NULL DEFAULT now(), payload jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_checkpoints (
    source text PRIMARY KEY, input_version text NOT NULL, report jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_responses (
    url text PRIMARY KEY, response bytea NOT NULL
);
"""


def _encode(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _finite_number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _retryable(reason: str) -> bool:
    return (reason in {"transport_or_json_error", "http_408", "http_429"}
            or reason.startswith("http_5") and len(reason) == 8 and reason[5:].isdigit())


def _cache(directory: Path, url: str, data: Json) -> Json:
    payload = _encode(data).encode()
    digest = hashlib.sha256(payload).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{digest}.json.gz"
    if not path.exists():
        path.write_bytes(gzip.compress(payload, mtime=0))
    return {"url": url, "sha256": digest, "artifact": path.name, "submission_offset": 0}


def _resolve(review: ReviewInput, release: Json | None) -> dict[str, Json]:
    if release is None:
        raise ValueError("Reviewed edition not found")
    artist = "".join(c.get("name", "") + c.get("joinphrase", "")
                     for c in release.get("artist-credit", []))
    if (str(review.edition_id), review.album.casefold(), review.artist.casefold(),
        review.edition_date, review.country) != (
        release.get("id"), str(release.get("title", "")).casefold(), artist.casefold(),
        release.get("date"), release.get("country")):
        raise ValueError("Wrong or ambiguous reviewed edition")
    tracks = [t for medium in release.get("media", []) for t in medium.get("tracks", [])]
    if [t.get("title") for t in tracks] != review.track_titles:
        raise ValueError("Reviewed edition track list differs from the approved selection")
    unique: dict[str, Json] = {}
    for track in tracks:
        try:
            rid = str(UUID(track["recording"]["id"]))
        except ValueError:
            raise ProviderFailure("invalid_response") from None
        length = _finite_number(track.get("length"))
        value = {"title": track["recording"]["title"], "track_title": track["title"],
                 "duration_seconds": round(length / 1000) if length is not None else 0}
        if rid in unique and unique[rid] != value:
            raise ValueError("Conflicting versions for one recording ID")
        unique[rid] = value
    return unique


def ingest_review(dsn: str, review: ReviewInput, artifacts: Path, *,
                  get_json: GetJson = fetch_json) -> Json:
    """Verify an explicitly selected edition and atomically retain its overlap.

    A curator must supply a documented edition decision. Search ranking alone is
    never accepted as proof that an edition matches the review.
    """
    return _ingest_review(dsn, review, artifacts, get_json, checkpoint=None)


def _ingest_review(dsn: str, review: ReviewInput, artifacts: Path,
                   get_json: GetJson, checkpoint: str | None) -> Json:
    release_url = f"https://musicbrainz.org/ws/2/release/{review.edition_id}?inc=recordings+artist-credits&fmt=json"
    report: Json = {"source": review.source, "retained": False, "eligible": [],
                    "missing": [], "invalid_features": [], "failures": [], "verified": [],
                    "rejected": None}
    try:
        release = get_json(release_url)
        tracks = _resolve(review, release)
    except ProviderFailure as exc:
        report["failures"].append({"provider": "musicbrainz", "reason": str(exc)})
        tracks = {}
        release = None
    except (KeyError, TypeError, AttributeError):
        report["failures"].append({"provider": "musicbrainz", "reason": "invalid_response"})
        tracks, release = {}, None
    except ValueError as exc:
        report["rejected"] = str(exc)
        tracks, release = {}, None
    rows = []
    for rid, track in sorted(tracks.items()):
        documents: dict[str, Json] = {}
        provenance = []
        for level in ("low-level", "high-level"):
            url = f"https://acousticbrainz.org/api/v1/{rid}/{level}?n=0"
            try:
                document = get_json(url)
                if document is None:
                    report["missing"].append({"recording_id": rid, "level": level})
                elif not document or not isinstance(document.get(
                        "rhythm" if level == "low-level" else "highlevel"), dict):
                    raise ProviderFailure("invalid_response")
                else:
                    try:
                        tags = document.get("metadata", {}).get("tags", {})
                        identities = tags.get("musicbrainz_recordingid", [])
                        if identities and {str(UUID(value)) for value in identities} != {rid}:
                            raise ProviderFailure("recording_identity_mismatch")
                        if level == "low-level" and not isinstance(document.get("tonal", {}), dict):
                            raise ProviderFailure("invalid_response")
                    except (AttributeError, TypeError, ValueError):
                        raise ProviderFailure("invalid_response") from None
                    documents[level] = document
                    provenance.append(_cache(artifacts, url, document))
            except ProviderFailure as exc:
                report["failures"].append({"recording_id": rid, "level": level, "reason": str(exc)})
        if not documents:
            continue
        low = documents.get("low-level", {})
        rhythm, tonal = low.get("rhythm", {}), low.get("tonal", {})
        features = {"bpm": _finite_number(rhythm.get("bpm")), "key": tonal.get("key_key"),
                    "scale": tonal.get("key_scale"), "danceability": _finite_number(rhythm.get("danceability"))}
        try:
            Recording(recording_id=UUID(rid), title=track["title"], artist=review.artist,
                      release_ids=[review.edition_id], duration_seconds=track["duration_seconds"],
                      provenance=_encode(provenance), **features)
            features_valid = True
            if any(p.scope == "album" or track["track_title"] in p.track_titles for p in review.passages):
                report["eligible"].append(rid)
        except ValidationError:
            features_valid = False
            report["invalid_features"].append(rid)
        report["verified"].append(rid)
        rows.append({"recording_id": rid, "title": track["title"], "artist": review.artist,
                     "duration_seconds": track["duration_seconds"], "features": features,
                     "highlevel": documents.get("high-level", {}).get("highlevel", {}),
                     "features_valid": features_valid, "provenance": provenance})
    if report["failures"]:
        report["eligible"] = []
    with psycopg.connect(dsn, connect_timeout=5) as connection:
        connection.execute(DDL)
        connection.execute("LOCK TABLE curated_reviews IN SHARE ROW EXCLUSIVE MODE")
        # An outage must not replace previously verified data with partial results.
        if rows and not report["failures"]:
            assert release is not None
            release_payload = {"release_id": str(review.edition_id), "source": release_url,
                               "response": release, "resolution_note": review.resolution_note}
            connection.execute("INSERT INTO curated_releases VALUES (%s, %s::jsonb) ON CONFLICT (release_id) DO UPDATE SET payload=EXCLUDED.payload",
                               (review.edition_id, _encode(release_payload)))
            for row in rows:
                connection.execute("INSERT INTO curated_recordings VALUES (%s, %s::jsonb) ON CONFLICT (recording_id) DO UPDATE SET payload=EXCLUDED.payload",
                                   (row["recording_id"], _encode(row)))
                connection.execute("INSERT INTO curated_memberships VALUES (%s, %s) ON CONFLICT DO NOTHING",
                                   (review.edition_id, row["recording_id"]))
            payload = review.model_dump(mode="json")
            payload["verified_recording_ids"] = report["verified"]
            for passage in payload["passages"]:
                passage["recording_ids"] = [rid for rid in report["verified"] if
                    passage["scope"] == "album" or tracks[rid]["track_title"] in passage["track_titles"]]
            connection.execute("INSERT INTO curated_reviews VALUES (%s, %s, %s::jsonb) ON CONFLICT (source) DO UPDATE SET release_id=EXCLUDED.release_id, payload=EXCLUDED.payload",
                               (review.source, review.edition_id, _encode(payload)))
            report["retained"] = True
        if not report["failures"] and not report["rejected"]:
            if not rows:
                connection.execute("DELETE FROM curated_reviews WHERE source=%s", (review.source,))
            # Rebuild relationships from retained reviews so a refresh removes
            # stale overlap without removing recordings used by another review.
            connection.execute("DELETE FROM curated_memberships")
            connection.execute("""INSERT INTO curated_memberships
                SELECT DISTINCT release_id, value::uuid FROM curated_reviews,
                jsonb_array_elements_text(payload->'verified_recording_ids')
            """)
            connection.execute("DELETE FROM curated_releases WHERE release_id NOT IN (SELECT release_id FROM curated_reviews)")
            connection.execute("DELETE FROM curated_recordings WHERE recording_id NOT IN (SELECT recording_id FROM curated_memberships)")
        connection.execute("INSERT INTO ingestion_attempts (payload) VALUES (%s::jsonb)", (_encode(report),))
        if checkpoint is None:
            connection.execute("DELETE FROM ingestion_checkpoints WHERE source=%s", (review.source,))
        else:
            connection.execute("""INSERT INTO ingestion_checkpoints VALUES (%s, %s, %s::jsonb)
                ON CONFLICT (source) DO UPDATE SET
                input_version=EXCLUDED.input_version, report=EXCLUDED.report""",
                (review.source, checkpoint, _encode(report)))
    return report


def ingest_batch(dsn: str, reviews: list[ReviewInput], artifacts: Path, *,
                 get_json: GetJson = fetch_json) -> Json:
    """Resume identical reviewed inputs using durable per-review checkpoints."""
    inputs: dict[str, tuple[ReviewInput, str]] = {}
    for review in reviews:
        version = hashlib.sha256(_encode(review.model_dump(mode="json")).encode()).hexdigest()
        if review.source in inputs and inputs[review.source][1] != version:
            raise ValueError("A batch cannot contain conflicting inputs for one review source")
        inputs[review.source] = (review, version)
    result: Json = {"schema_version": 1, "reports": [], "resumed": []}
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as connection:
        # Serialize batch runners; the session releases this lock even after a crash.
        connection.execute("SELECT pg_advisory_lock(180018)")
        connection.execute(DDL)
        failures: dict[str, str] = {}

        def selected_response(url: str) -> Json | None:
            if url in failures:
                raise ProviderFailure(failures[url])
            cached = connection.execute(
                "SELECT response FROM ingestion_responses WHERE url=%s", (url,)).fetchone()
            if cached:
                entry = json.loads(gzip.decompress(cached[0]))
            else:
                try:
                    entry = {"document": get_json(url)}
                except ProviderFailure as exc:
                    reason = str(exc)
                    failures[url] = reason
                    if _retryable(reason):
                        raise
                    entry = {"failure": reason}
                connection.execute("INSERT INTO ingestion_responses VALUES (%s, %s)",
                                   (url, gzip.compress(_encode(entry).encode(), mtime=0)))
            if "failure" in entry:
                raise ProviderFailure(entry["failure"])
            document: Json | None = entry["document"]
            return document

        for review, version in inputs.values():
            row = connection.execute(
                "SELECT input_version, report FROM ingestion_checkpoints WHERE source=%s",
                (review.source,)).fetchone()
            if row and row[0] == version and not any(_retryable(f["reason"]) for f in row[1]["failures"]):
                report = row[1]
                result["resumed"].append(review.source)
            else:
                report = _ingest_review(dsn, review, artifacts, selected_response, checkpoint=version)
            result["reports"].append(report)
    return result


def export_catalog(dsn: str) -> Json:
    """Return a content-versioned snapshot, independent of attempt times."""
    with psycopg.connect(dsn, connect_timeout=5) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        connection.execute(DDL)
        payload: Json = {"schema_version": 1, "fixture": False}
        for name, table, key in (("recordings", "curated_recordings", "recording_id"),
                                 ("releases", "curated_releases", "release_id"),
                                 ("reviews", "curated_reviews", "source")):
            from psycopg import sql
            query = sql.SQL("SELECT payload FROM {} ORDER BY {}").format(sql.Identifier(table), sql.Identifier(key))
            payload[name] = [r[0] for r in connection.execute(query)]
        payload["memberships"] = [{"release_id": str(r[0]), "recording_id": str(r[1])} for r in
            connection.execute("SELECT release_id, recording_id FROM curated_memberships ORDER BY release_id, recording_id")]
    covered = {rid for review in payload["reviews"] for passage in review["passages"]
               for rid in passage["recording_ids"]}
    for recording in payload["recordings"]:
        recording["eligible"] = recording.pop("features_valid", False) and recording["recording_id"] in covered
    payload["catalog_version"] = hashlib.sha256(_encode(payload).encode()).hexdigest()
    return payload
