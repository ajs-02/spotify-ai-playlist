# AcousticBrainz coverage

Issue #19 adds a coverage study separate from the eligible PostgreSQL catalog.
The study writes immutable sample and report files. It does not change catalog
tables or take its candidates from a feature-filtered export.

## Prepare and freeze the candidate pool

Prepare a JSON object with `schema_version: 1` and a `candidates` array. Each entry
has these fields:

- `recording_id`: a candidate MusicBrainz recording UUID, normalized on input.
- `track_title`: the exact title in the reviewed edition's track list.
- `genre`: the review's genre label, recorded consistently across the pool.
- `review`: the full reviewed-edition manifest described in [ingestion.md](ingestion.md),
  including `dataset_source`, publication date, passages, and the edition decision.
- `version`: `studio`, `live`, or `remix`, defaulting to `studio`.
- `version_evidence`: required for live/remix versions. Record why the review covers
  this edition or explicitly discusses this version.

Curate inputs from `mattismegevand/pitchfork` reviews published through 2022 before
checking AcousticBrainz availability. Include multiple genres, artists, and release
periods. Do not start from the retained overlap or replace difficult matches.
Candidate IDs are tentative until measurement verifies their edition membership.
The freeze preserves these candidates even if verification later fails. Do not
invent IDs for tracks that cannot yet be assigned a candidate recording identity;
record that upstream limitation separately.

```powershell
uv run playlist freeze-coverage --input path/to/candidates.json --output artifacts/coverage
uv run playlist measure-coverage --input artifacts/coverage/sample.json --output artifacts/coverage
```

Neither command needs `DATABASE_URL`. The first command makes no provider calls.
It requires at least 500 unique IDs, deduplicates identical provenance entries, and
preserves multiple review/edition relationships for shared recordings. It hashes
the complete canonical input pool and samples 500 IDs by rotating across genres,
then decades within each genre, then artists within each decade. Each level uses
sorted labels and continues cycling over groups with remaining candidates.
Within each artist group, IDs are ordered by SHA-256. A shared
recording uses its first canonical provenance entry for sampling and retains all
its relationships for reporting. The period is the selected edition's release
decade, not the review-publication decade or an inferred original recording year.
This is a reproducible diversity sample, not a population-weighted estimate.
There is no difficult-match quota and no feature-availability weighting.

Reordered or repeated identical inputs reuse the same freeze. A changed pool is
rejected at the existing path. Use a separate output directory for a distinct
study. Keep the original candidate manifest alongside `sample.json`; its pool
hash permits checking the source selection. The frozen sample embeds all selected
review evidence and has its own content hash, checked before measurement.

## Read a measurement

Each measurement creates `run-<uuid>/sample.json`, `report.json`, and compressed,
content-addressed provider responses in `sources/`. Reports include UTC measurement
time, sample ID, per-recording provenance, edition-resolution outcomes, request
URLs, response hashes, and offset-zero AcousticBrainz submission provenance.
Requests are sequential, spaced at least 1.1 seconds apart, and reused within a
run for repeated URLs. Both feature levels use only `?n=0`. A later run checks the
same frozen IDs again; it never selects replacement recordings.

Resolution succeeds when at least one preserved review relationship matches the
MusicBrainz edition, artist, date, country, complete track list, and recording ID.
Every relationship's result is retained. Ambiguities and missing editions remain
in the denominator; their feature requests are `not_attempted`.

Feature columns report BPM, key, scale, key/scale together, low-level danceability,
and high-level mood and genre. BPM must be finite and positive; danceability must
be finite and nonnegative. Key and scale use the catalog's accepted values. Mood
or genre availability means at least one classifier in that family has a nonempty
label and a finite probability between zero and one. It does not measure whether
that prediction is musically accurate. Raw selected responses remain auditable.

`joint_required` combines resolution, BPM, key, and scale. `joint_all` also requires
danceability, mood, and genre. Every metric includes state counts and a fraction
against the original 500. Genre, edition-decade, and artist breakdowns provide both
within-group fractions and fractions of the original 500. A shared recording may
appear in multiple groups but counts once in each group and once overall; group
counts therefore need not sum to 500.

HTTP 404 is missing data. Transport failures, other HTTP errors, malformed provider
responses, and conflicting returned release or recording identities are operational failures, never
absence. Invalid numeric or categorical feature values are reported as `invalid`.
Combined-state precedence is operational failure, ambiguity, invalid, missing,
then not attempted. Individual columns retain the underlying distinctions.

`complete: false` and exit status 1 indicate an operational failure in any requested
edition or feature level, even if another relationship resolved the recording.
Missing and ambiguous matches are completed observations, not command failures.
An interrupted command can leave an unfinished run directory; rerun the measurement
with the same sample for a fresh report. Do not interpret an unfinished directory
as a completed measurement. [Spotify coverage](spotify-coverage.md) adds exact
matching and combined metrics to this same frozen study.

The selected submission endpoint is documented in the
[AcousticBrainz API reference](https://acousticbrainz.readthedocs.io/api.html).

## Validation

Run `.venv/Scripts/python.exe -m pytest tests/test_coverage.py -q` for controlled
coverage checks and `.venv/Scripts/python.exe -m mypy src` for type checking.
The full suite also requires the disposable PostgreSQL setup in README.md.
Real-study readiness and validation results are in [coverage-validation.md](coverage-validation.md).
