from typing import Annotated, Literal, Self
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator

Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Text = Annotated[str, Field(min_length=1)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1] = 1


class Recording(Contract):
    recording_id: UUID
    title: Text
    artist: Text
    release_ids: list[UUID] = Field(min_length=1)
    duration_seconds: int = Field(gt=0)
    bpm: Positive
    key: Literal["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    scale: Literal["major", "minor"]
    danceability: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None = None
    feature_source: Literal["acousticbrainz"] = "acousticbrainz"
    submission_offset: Literal[0] = 0
    provenance: Text


class Evidence(Contract):
    evidence_id: Text
    release_id: UUID
    recording_ids: list[UUID] = Field(min_length=1)
    scope: Literal["album", "recording"]
    passage: Text
    source: Text
    review_year: int = Field(ge=1900, le=2022)


class Intent(Contract):
    prompt: Text
    interpretation: Text
    constraints: list[str]
    preferences: list[str]
    supporting_wording: list[str]
    bpm_direction: Literal["steady", "up", "down"] = "steady"
    danceability_direction: Literal["steady", "up", "down"] = "steady"
    target_seconds: int = Field(gt=0)


class Candidate(Contract):
    recording_id: UUID
    evidence_ids: list[str] = Field(min_length=1)


class Ranking(Contract):
    recording_id: UUID
    evidence_ids: list[str] = Field(min_length=1)
    score: float = Field(allow_inf_nan=False)
    reason: Text


class Preview(Contract):
    recording_ids: list[UUID] = Field(min_length=1)
    duration_seconds: int = Field(gt=0)
    duration_status: Literal["within_target", "short", "long"]
    interpretation: Text
    notice: str | None = None


class Catalog(Contract):
    catalog_version: Text
    index_version: Text
    fixture: Literal[True] = True
    recordings: list[Recording] = Field(min_length=1)
    evidence: list[Evidence] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_links(self) -> Self:
        recordings = {r.recording_id: r for r in self.recordings}
        if len(recordings) != len(self.recordings):
            raise ValueError("Duplicate recording IDs")
        if len({e.evidence_id for e in self.evidence}) != len(self.evidence):
            raise ValueError("Duplicate evidence IDs")
        covered = set()
        for e in self.evidence:
            for rid in e.recording_ids:
                if rid not in recordings or e.release_id not in recordings[rid].release_ids:
                    raise ValueError("Evidence must refer to a recording on its reviewed release")
                covered.add(rid)
        if covered != set(recordings):
            raise ValueError("Every catalog recording requires review evidence")
        return self


class Run(Contract):
    run_id: UUID
    created_at: Text
    app_version: Text
    model_version: Text
    catalog_version: Text
    index_version: Text
    elapsed_seconds: float = Field(ge=0, allow_inf_nan=False)
    catalog: Catalog
    intent: Intent
    candidates: list[Candidate]
    rankings: list[Ranking]
    preview: Preview

    @model_validator(mode="after")
    def validate_trace(self) -> Self:
        records = {r.recording_id: r for r in self.catalog.recordings}
        evidence = {e.evidence_id: e for e in self.catalog.evidence}
        candidates = {c.recording_id: c for c in self.candidates}
        ranks = {r.recording_id: r for r in self.rankings}
        if len(candidates) != len(self.candidates) or len(ranks) != len(self.rankings):
            raise ValueError("Duplicate candidates or rankings")
        for c in self.candidates:
            if c.recording_id not in records or any(
                eid not in evidence or c.recording_id not in evidence[eid].recording_ids
                for eid in c.evidence_ids
            ):
                raise ValueError("Candidate has unsupported recording or evidence")
        for r in self.rankings:
            if r.recording_id not in candidates or not set(r.evidence_ids) <= set(candidates[r.recording_id].evidence_ids):
                raise ValueError("Ranking has unsupported recording or evidence")
        ids = self.preview.recording_ids
        if len(set(ids)) != len(ids) or not set(ids) <= ranks.keys():
            raise ValueError("Preview must contain unique ranked recording IDs")
        if sum(records[rid].duration_seconds for rid in ids) != self.preview.duration_seconds:
            raise ValueError("Preview duration does not match recordings")
        duration = self.preview.duration_seconds
        status = "short" if duration < 1680 else "long" if duration > 1920 else "within_target"
        if self.preview.duration_status != status:
            raise ValueError("Incorrect duration status")
        if (self.catalog_version, self.index_version) != (self.catalog.catalog_version, self.catalog.index_version):
            raise ValueError("Catalog/index versions do not match snapshot")
        return self


class SaveOperation(Contract):
    operation_id: UUID
    preview_run_id: UUID
    status: Literal["pending", "saving", "complete", "needs_review"]
    recording_ids: list[UUID] = Field(min_length=1)
    spotify_playlist_id: str | None = None
    confirmed_count: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_progress(self) -> Self:
        if self.confirmed_count > len(self.recording_ids):
            raise ValueError("Save progress exceeds sequence")
        if self.status in ("saving", "complete") and not self.spotify_playlist_id:
            raise ValueError("Saving requires a playlist identity")
        if self.status == "complete" and self.confirmed_count != len(self.recording_ids):
            raise ValueError("Complete save requires every recording")
        return self
