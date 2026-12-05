# Prepare the coverage candidate pool

Issue #38 supplies the real, independent input for #19. The committed handoff is
in `data/coverage/t4a/`: 794 unique recording IDs from 72 reviewed editions, plus
the frozen 500-recording sample. No AcousticBrainz or Spotify calls were made.

## Use the handoff

Verify the bundle without network or database access:

```powershell
uv run python scripts/verify_coverage_pool.py
```

When performing #19, measure this existing freeze:

```powershell
uv run playlist measure-coverage --input data/coverage/t4a/sample.json --output artifacts/coverage
```

Do not replace missing or ambiguous recordings after measurement. The 48 upstream
reviews without approved editions remain in the preparation ledger; they are not
part of the 500-recording denominator. Audio coverage has not yet been measured.

## Repeat preparation

Download `reviews.csv` from the dataset URL in `data/coverage/t4a/manifest.json`.
Keep it under ignored `artifacts/t4a/reviews.csv`. The pinned SHA-256 is:

`589b4b9666290fc05c831acb4e16a03a08129572d5c48317a95fda42d8098eb4`

The URL points at a mutable branch. Verify the hash; a changed dataset is a new
selection, not a replacement for this study. Full review texts remain in the local
source CSV and selection file; the committed handoff includes short evidence
excerpts and source-row identifiers.

```powershell
uv run python -m playlist.preparation select --input artifacts/t4a/reviews.csv --output artifacts/t4a --limit 120
uv run python -m playlist.preparation discover --input artifacts/t4a/selection.json --output artifacts/t4a/discovery
uv run python -m playlist.preparation export --input artifacts/t4a/selection.json --discovery artifacts/t4a/discovery/discovery.json --decisions data/coverage/t4a/decisions.json --output artifacts/t4a/pool
uv run playlist freeze-coverage --input artifacts/t4a/pool/candidates.json --output artifacts/t4a/frozen
```

`select` makes no provider calls. It pins 120 reviews using these rules:

- Review publication through 2022, with usable artist, album, genre and summary fields.
- Dataset release year equals the review year or the preceding year. This defines
  a contemporary-review study, not a sample of the whole historical review catalog.
- Exclude the already feature-checked Daft Punk development album.
- Cycle through first-listed genre and release-decade groups; order source rows
  within groups by content hash. Select at most one review per artist name.
- Stop at the fixed review count before edition discovery. Do not replace failed
  reviews with later matches. No feature availability or difficult-match quota is used.

The original genre string remains in exported candidates, including multi-genre
labels and the dataset's `N/A` value. `N/A` is an unknown label, not an inferred genre.
Dataset release year and selected edition date may describe a regional issue or
compilation rather than the recording's original year. Coverage periods are edition
decades, as in the existing sampler.

`discover` searches MusicBrainz releases and proposes an official, same-year
edition with matching normalized artist and title. It excludes edition descriptions
containing bonus/deluxe/expanded/remaster/anniversary markers. Proposal ordering
prefers US, then GB, then CD, date, and ID. This ordering is reproducible and does
not establish correctness. Search results are limited to 100 and truncation is
recorded. Every proposal remains `needs_review` until a curator records a decision.

Inspect the review and complete proposed track list before approving. A decision
contains the selected row ID, release ID, edition rationale, a verbatim review
passage, and version classification. Live/remix decisions also require a verbatim
version-evidence passage. A `deferred` map records reasons for unresolved proposals.
The exporter checks source membership, edition identity, artist/title/year, review
evidence, and duplicate identities. It cannot establish the truth of a curator's
interpretation; the decisions file preserves that judgement for review. Mixed
live/studio programs need further per-recording curation and are deferred in this run.

Requests are restricted to the MusicBrainz release API. Live calls are sequential
and spaced three seconds apart. Valid responses and HTTP 404 results are cached
by URL with content hashes. Transport failures and malformed responses remain
operational failures and can be retried without selecting new reviews. Malformed
bodies are retained separately for diagnosis. Each invocation writes its own
discovery ledger and updates the latest `discovery.json`, including partial progress.
An interrupted run resumes from cached responses on the next invocation.

`export` writes `candidates.json` and `preparation.json`; it does not require 500
IDs, so incomplete preparation remains inspectable. `freeze-coverage` enforces
the 500-ID minimum. Keep the frozen file immutable and use a separate directory
for any revised study.

## Audit and replay

The committed bundle contains:

- `candidates.json` and `sample.json`, accepted by the existing coverage commands.
- `decisions.json`, with 72 approvals and 12 explicit deferrals.
- `preparation.json`, accounting for all 120 selected reviews.
- `selection-rows.json`, with source row numbers, row hashes, publication dates,
  artist/album metadata, selection settings, and dataset exclusion counts. This is
  a compact inventory, not the full `selection.json` consumed by discovery.
- `discovery.json`, with final request URLs and outcomes.
- `musicbrainz-responses.json.gz`, containing the 204 cached search/edition responses
  with their URLs and hashes, including evidence for unresolved cases.
- `manifest.json`, pinning file hashes, dataset hash, selection ID and sample ID.

The verification script checks file hashes, all candidate memberships against
cached editions, unique-ID counts, and unchanged sampling after reorder/duplication.
To also replay dataset selection, discovery and export entirely offline:

```powershell
uv run python scripts/verify_coverage_pool.py --dataset artifacts/t4a/reviews.csv
```

This replay verifies the recorded review excerpts against the source CSV. It fails
if a required response is absent rather than accessing the network. Preserve the
source CSV locally with the bundle for full reproducibility. See
[candidate-preparation-validation.md](candidate-preparation-validation.md) for results.
