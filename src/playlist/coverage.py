"""Freeze an independent reviewed-edition sample before measuring coverage."""
import hashlib
import json
import time
from collections import Counter, defaultdict, deque
from collections.abc import Iterator
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from .contracts import Contract, Text
from .ingestion import (GetJson, Json, ProviderFailure, ReviewInput, _cache,
                        _finite_number, _resolve, fetch_json)


class CoverageCandidate(Contract):
    recording_id: UUID
    track_title: Text
    genre: Text
    review: ReviewInput
    version: Literal["studio", "live", "remix"] = "studio"
    version_evidence: str | None = None

    @model_validator(mode="after")
    def evidence(self) -> "CoverageCandidate":
        if self.track_title not in self.review.track_titles:
            raise ValueError("Recording must belong to the reviewed track list")
        if not self.review.dataset_source:
            raise ValueError("Sampling requires dataset provenance")
        if not any(p.scope == "album" or self.track_title in p.track_titles
                   for p in self.review.passages):
            raise ValueError("Recording requires review evidence")
        if self.version != "studio" and not (self.version_evidence or "").strip():
            raise ValueError("Live/remix recordings require edition or version evidence")
        if not self.review.edition_date[:4].isdigit():
            raise ValueError("Edition date must start with a release year")
        return self


class CoverageInput(Contract):
    candidates: list[CoverageCandidate] = Field(min_length=1)


class SampleRecording(Contract):
    recording_id: UUID
    provenance: list[CoverageCandidate] = Field(min_length=1)


class CoverageSample(Contract):
    sample_id: Text
    pool_id: Text
    unique_candidates: int = Field(ge=500)
    method: Literal["genre-period-artist-round-robin-v1"] = "genre-period-artist-round-robin-v1"
    recordings: list[SampleRecording] = Field(min_length=500, max_length=500)

    @model_validator(mode="after")
    def identities(self) -> "CoverageSample":
        if len({r.recording_id for r in self.recordings}) != 500:
            raise ValueError("Sample requires 500 unique recording IDs")
        if any(p.recording_id != r.recording_id for r in self.recordings for p in r.provenance):
            raise ValueError("Sampling provenance identity mismatch")
        payload = self.model_dump(mode="json", exclude={"sample_id"})
        if self.sample_id != _digest(payload):
            raise ValueError("Frozen sample hash mismatch")
        return self


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _period(candidate: CoverageCandidate) -> str:
    return f"{int(candidate.review.edition_date[:4]) // 10 * 10}s"


def _round_robin(groups: list[Iterator[UUID]]) -> Iterator[UUID]:
    pending = deque(groups)
    while pending:
        group = pending.popleft()
        try:
            yield next(group)
            pending.append(group)
        except StopIteration:
            pass


def freeze_coverage(candidates: list[CoverageCandidate], path: Path) -> CoverageSample:
    """Select without provider access; an existing freeze is immutable."""
    inputs = sorted({_canonical(c.model_dump(mode="json")) for c in candidates})
    pool_id = _digest(inputs)
    if path.exists():
        sample = CoverageSample.model_validate_json(path.read_text(encoding="utf-8"))
        if sample.pool_id != pool_id:
            raise ValueError("Existing sample belongs to a different candidate pool")
        return sample
    grouped: dict[UUID, list[CoverageCandidate]] = defaultdict(list)
    for entry in inputs:
        c = CoverageCandidate.model_validate_json(entry)
        grouped[c.recording_id].append(c)
    if len(grouped) < 500:
        raise ValueError(f"Need 500 unique recording IDs before availability checks; found {len(grouped)}")
    strata: dict[tuple[str, str, str], deque[UUID]] = defaultdict(deque)
    for rid in sorted(grouped, key=lambda rid: _digest(str(rid))):
        c = grouped[rid][0]
        strata[(c.genre, _period(c), c.review.artist)].append(rid)
    artists_by_period: dict[tuple[str, str], list[Iterator[UUID]]] = defaultdict(list)
    for (genre, period, artist), ids in sorted(strata.items()):
        artists_by_period[(genre, period)].append(iter(ids))
    periods_by_genre: dict[str, list[Iterator[UUID]]] = defaultdict(list)
    for (genre, period), artists in sorted(artists_by_period.items()):
        periods_by_genre[genre].append(_round_robin(artists))
    selection = _round_robin([_round_robin(periods) for _, periods in sorted(periods_by_genre.items())])
    selected = [SampleRecording(recording_id=rid, provenance=grouped[rid]) for rid in islice(selection, 500)]
    payload = {"schema_version": 1, "pool_id": pool_id, "unique_candidates": len(grouped),
               "method": "genre-period-artist-round-robin-v1",
               "recordings": [r.model_dump(mode="json") for r in selected]}
    sample = CoverageSample.model_validate({**payload, "sample_id": _digest(payload)})
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as output:
        output.write(sample.model_dump_json(indent=2))
    return sample


FEATURES = ("resolution", "bpm", "key", "scale", "key_scale", "danceability", "mood", "genre")


def _feature_states(level: str, document: Json) -> dict[str, str]:
    if level == "high-level":
        high = document.get("highlevel")
        if not isinstance(high, dict):
            raise ProviderFailure("invalid_response")
        states = {}
        for family in ("mood", "genre"):
            predictions = [v for k, v in high.items() if k.startswith(family + "_")]
            valid = any(isinstance(v, dict) and isinstance(v.get("value"), str)
                        and bool(v["value"].strip())
                        and (p := _finite_number(v.get("probability"))) is not None
                        and 0 <= p <= 1 for v in predictions)
            states[family] = "available" if valid else "invalid" if predictions else "missing"
        return states
    rhythm, tonal = document.get("rhythm"), document.get("tonal", {})
    if not isinstance(rhythm, dict) or not isinstance(tonal, dict):
        raise ProviderFailure("invalid_response")
    states = {}
    for feature in ("bpm", "danceability"):
        number = _finite_number(rhythm.get(feature))
        valid = number is not None and (number > 0 if feature == "bpm" else number >= 0)
        states[feature] = "available" if valid else "missing" if feature not in rhythm else "invalid"
    for feature, field, choices in (
        ("key", "key_key", {"C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"}),
        ("scale", "key_scale", {"major", "minor"}),
    ):
        value = tonal.get(field)
        states[feature] = ("available" if isinstance(value, str) and value in choices
                           else "missing" if field not in tonal else "invalid")
    states["key_scale"] = _joint([states["key"], states["scale"]])
    return states


def _joint(states: list[str]) -> str:
    for state in ("operational_failure", "ambiguous", "invalid", "missing", "not_attempted"):
        if state in states:
            return state
    return "available"


def _summarize(rows: list[Json]) -> Json:
    summary: Json = {"denominator": len(rows), "original_denominator": 500}
    for feature in (*FEATURES, "joint_required", "joint_all"):
        counts = Counter(r["states"][feature] for r in rows)
        summary[feature] = {state: counts[state] for state in
                           ("available", "missing", "invalid", "ambiguous", "operational_failure", "not_attempted")}
        summary[feature]["fraction"] = counts["available"] / len(rows)
        summary[feature]["fraction_of_original"] = counts["available"] / 500
    return summary


def measure_coverage(sample: CoverageSample, output: Path, *,
                     get_json: GetJson | None = None) -> Json:
    """Measure the frozen denominator without changing catalog eligibility."""
    # Revalidate even when a caller used Pydantic's unchecked model_copy.
    sample = CoverageSample.model_validate_json(sample.model_dump_json())
    output.mkdir(parents=True, exist_ok=False)
    (output / "sample.json").write_text(sample.model_dump_json(indent=2), encoding="utf-8")
    responses: dict[str, tuple[Json | None, str | None, Json | None]] = {}
    next_request = 0.0

    def request(url: str) -> tuple[Json | None, str | None, Json | None]:
        nonlocal next_request
        if url not in responses:
            try:
                if get_json is None:
                    time.sleep(max(0, next_request - time.monotonic()))
                    next_request = time.monotonic() + 1.1
                document = (get_json or fetch_json)(url)
                if document is not None and not isinstance(document, dict):
                    raise ProviderFailure("invalid_response")
                provenance = _cache(output / "sources", url, document) if document is not None else None
                if provenance is not None and "musicbrainz.org" in url:
                    provenance.pop("submission_offset", None)
                responses[url] = (document, None, provenance)
            except ProviderFailure as exc:
                responses[url] = (None, str(exc), None)
        return responses[url]

    rows: list[Json] = []
    for recording in sample.recordings:
        rid = str(recording.recording_id)
        resolutions: list[Json] = []
        for candidate in recording.provenance:
            review = candidate.review
            url = f"https://musicbrainz.org/ws/2/release/{review.edition_id}?inc=recordings+artist-credits&fmt=json"
            document, failure, provenance = request(url)
            state, reason = "available", None
            if failure:
                state, reason = "operational_failure", failure
            elif document is None:
                state = "missing"
            else:
                try:
                    if (not all(isinstance(document.get(k), str) for k in ("id", "title", "date", "country"))
                            or not isinstance(document.get("artist-credit"), list)
                            or not isinstance(document.get("media"), list)):
                        raise ProviderFailure("invalid_response")
                    if document["id"] != str(review.edition_id):
                        raise ProviderFailure("release_identity_mismatch")
                    tracks = _resolve(review, document)
                    if rid not in tracks or tracks[rid]["track_title"] != candidate.track_title:
                        state = "ambiguous"
                except ValueError as exc:
                    state, reason = "ambiguous", str(exc)
                except (ProviderFailure, KeyError, TypeError, AttributeError) as exc:
                    state = "operational_failure"
                    reason = str(exc) if isinstance(exc, ProviderFailure) else "invalid_response"
            resolutions.append({"source": review.source, "edition_id": str(review.edition_id),
                                "state": state, "reason": reason, "url": url, "response": provenance})
        resolution_states = [r["state"] for r in resolutions]
        resolution = "available" if "available" in resolution_states else _joint(resolution_states)
        states = {feature: "not_attempted" for feature in FEATURES}
        states["resolution"] = resolution
        levels = []
        if resolution == "available":
            for level, features in (("low-level", ("bpm", "key", "scale", "key_scale", "danceability")),
                                    ("high-level", ("mood", "genre"))):
                url = f"https://acousticbrainz.org/api/v1/{rid}/{level}?n=0"
                document, failure, provenance = request(url)
                level_state = "available"
                if failure:
                    level_state = "operational_failure"
                elif document is None:
                    level_state = "missing"
                else:
                    try:
                        ids = document.get("metadata", {}).get("tags", {}).get("musicbrainz_recordingid", [])
                        if ids and {str(UUID(value)) for value in ids} != {rid}:
                            raise ProviderFailure("recording_identity_mismatch")
                        states.update(_feature_states(level, document))
                    except (ProviderFailure, TypeError, AttributeError, ValueError) as exc:
                        level_state = "operational_failure"
                        failure = str(exc) if isinstance(exc, ProviderFailure) else "invalid_response"
                if level_state != "available":
                    states.update({feature: level_state for feature in features})
                levels.append({"level": level, "state": level_state, "reason": failure,
                               "url": url, "submission_offset": 0, "response": provenance})
        states["joint_required"] = _joint([states[f] for f in ("resolution", "bpm", "key_scale")])
        states["joint_all"] = _joint([states[f] for f in FEATURES])
        rows.append({"recording_id": rid, "states": states, "resolutions": resolutions,
                     "levels": levels, "provenance": [p.model_dump(mode="json") for p in recording.provenance]})
    report: Json = {"schema_version": 1, "sample_id": sample.sample_id,
                    "measured_at": datetime.now(timezone.utc).isoformat(),
                    "recordings": rows, "summary": _summarize(rows),
                    "complete": not any(r["state"] == "operational_failure"
                                        for row in rows for r in row["resolutions"] + row["levels"])}
    for name, label in (("genre", lambda c: c.genre), ("period", _period),
                        ("artist", lambda c: c.review.artist)):
        groups: dict[str, list[Json]] = defaultdict(list)
        for row, recording in zip(rows, sample.recordings):
            for value in {label(c) for c in recording.provenance}:
                groups[value].append(row)
        report[f"by_{name}"] = {key: _summarize(values) for key, values in sorted(groups.items())}
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
