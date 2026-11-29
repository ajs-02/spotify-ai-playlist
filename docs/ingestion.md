# Reviewed album ingestion

Issue #17 adds catalog preparation through `playlist ingest-review` and
`playlist export-catalog`. Use the PostgreSQL setup in README.md, then run:

```powershell
uv run playlist ingest-review --input examples/random-access-memories.json --output artifacts/catalog
uv run playlist export-catalog --output artifacts/catalog
```

Repeat both commands to verify ingestion and export. Identical provider responses
and inputs produce the same SHA-256 catalog version and export filename. Each
attempt has its own report and PostgreSQL attempt row. Export reads a consistent
database snapshot. The export is an ingestion schema, not the synthetic `Catalog`
contract used by `fixture-preview`; index building is a later ticket.

## Source and edition selection

The supplied sample comes from `mattismegevand/pitchfork`, `reviews.csv`, selecting
artist `Daft Punk`, album `Random Access Memories`, reviewed `May 20, 2013`.
Its manifest includes the dataset and original review URLs, publication date,
an exact short album passage, and a curator's edition decision.

The manifest selects MusicBrainz release
`a8308466-dd18-4912-9192-ccd0eb1878e0`, the original US Columbia CD with 13 tracks.
The review does not identify a physical pressing. This is an explicit selection
of the original track program, not a claim that the reviewer owned that CD.
The 2023 anniversary edition and editions with bonus tracks are excluded.

For another review, prepare a manifest with the same fields. Verify its publication
date against the dataset and review source. Select one MusicBrainz edition, record
why it matches, and copy its complete ordered track titles, country, and date.
Do not submit unresolved candidates. The workflow validates the chosen identity,
artist, title, edition date, country, and complete track list against MusicBrainz.
It rejects differing versions before requesting features. Edition selection and
passage attribution are curated inputs; there is no automatic fuzzy matching or
automatic extraction of song references in this ticket.

Album passages apply to the verified overlap. A `recording` passage must list
explicit `track_titles` belonging to that edition. A reference to another artist
does not establish membership. Song-only evidence cannot make other album tracks
eligible. An album is retained with at least one AcousticBrainz recording, but a
recording needs evidence and valid BPM, key, scale, and duration to be eligible.

## Provider access and persistence

Recording UUIDs are normalized and deduplicated before provider requests.
Each unique recording receives one request per feature level using `?n=0`.
No submission counts, other offsets, or dumps are scanned. MusicBrainz is queried
once per ingestion. Run ingestions sequentially to respect its request limits.
The API contract is documented at https://acousticbrainz.readthedocs.io/api.html.

PostgreSQL stores one recording per ID, release metadata and its MusicBrainz
response, review passages, and release/recording relationships. It retains
low-level BPM, key, scale and danceability, high-level predictions, and feature
provenance. Compressed responses are content-addressed under `sources/` next to
reports. Reuse the same artifact directory and preserve it with database backups.
Responses are retained for auditing; ingestion rechecks live endpoints on retries.

HTTP 404 means missing data at that feature level. Transport errors, other HTTP
failures, malformed responses, and conflicting provider identities are failures,
reported separately. A provider failure prevents that ingestion from changing the
catalog; the attempt report is still persisted and the CLI exits with status 1.
Missing optional high-level data does not prevent eligibility. Missing required
features makes a recording ineligible. A completed attempt with no overlap retains
no review and reports `retained: false`.

A clean refresh reconciles the overlap: a review with no remaining matches is
removed, along with releases and recordings no other retained review needs.
Reviews with shared recordings keep their own evidence and relationships. A
rejected edition produces a persisted `rejected` reason and a nonzero CLI exit;
it does not replace an existing catalog entry.

## Tests

With a dedicated disposable PostgreSQL database in `TEST_DATABASE_URL`:

```powershell
uv run pytest tests/test_ingestion.py
uv run mypy src
uv run pytest
```

Tests inject controlled provider responses at the network boundary and observe
reports and exported catalogs. Live ingestion above is a separate check and does
not run in the test suite. The single sample is not the 500-recording coverage study.
