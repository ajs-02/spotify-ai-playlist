# Issue #19 validation

## Completed live study — 2026-12-07

Issue #38 supplied the independent pool of 794 recordings from 72 approved
editions and the frozen 500-recording sample in `data/coverage/t4a/`.
The live measurement and targeted retry are complete. The final report has
`complete: true`, with no unresolved operational failures or ambiguous matches.

| Metric | Available / 500 | Coverage | Missing |
| --- | ---: | ---: | ---: |
| Reviewed-edition resolution | 500 | 100% | 0 |
| BPM | 379 | 75.8% | 121 |
| Key and scale | 379 | 75.8% | 121 |
| Low-level danceability | 379 | 75.8% | 121 |
| High-level mood | 379 | 75.8% | 121 |
| High-level genre | 379 | 75.8% | 121 |
| Joint required features | 379 | 75.8% | 121 |
| Joint all measured features | 379 | 75.8% | 121 |

Key and scale are also reported individually in the machine-readable report.
No invalid feature values were observed. Missing observations are HTTP 404s,
not transport errors. Both feature levels use submission offset zero.

| Edition decade | Available | Sample size | Coverage |
| --- | ---: | ---: | ---: |
| 1990s | 82 | 91 | 90.1% |
| 2000s | 150 | 171 | 87.7% |
| 2010s | 91 | 130 | 70.0% |
| 2020s | 56 | 108 | 51.9% |

Per-recording, genre, period, and artist breakdowns are preserved in the full
report. This is a diversity sample conditional on approved reviewed editions,
not a population-weighted estimate. Preparation limitations and the 48 unresolved
upstream reviews remain documented in
[candidate-preparation-validation.md](candidate-preparation-validation.md).

### Measurement and retry

The initial command was:

```powershell
.venv/Scripts/python.exe -m playlist.cli measure-coverage --input data/coverage/t4a/sample.json --output artifacts/coverage
```

The initial run returned 292 available, 92 missing, and 116 blocked recordings.
Eighteen MusicBrainz edition requests returned HTTP 503. A targeted retry reused
the initial successful and 404 observations after verifying response hashes,
retried the 18 failed editions, and made the 232 previously blocked feature
requests. MusicBrainz requests were spaced at least three seconds apart; feature
requests at least 1.1 seconds. Four further 503 attempts succeeded after backoff.
All 18 editions recovered: 87 previously blocked recordings had all features,
and 29 had missing data. No recording was replaced or resampled.

The initial report completed at `2026-12-08T04:38:04Z`; the updated report completed
at `2026-12-08T04:47:24Z` (December 7 in America/Los_Angeles). The final report
combines the initial observations and targeted retry; it is not a second full
refresh of all provider responses. Its retry provenance records that distinction.

Frozen sample ID:
`3ba5f917cb65ab7dbceb35f6690d63fe0e7669872fd42cea4bdeaafd6f0439f5`.

The durable [result bundle](../data/coverage/t4-results/README.md) contains both
reports, the retry request audit, all 830 source responses, and SHA-256 hashes.
The original local runs remain under ignored `artifacts/coverage/`.

### Final verification

- Focused coverage and preparation tests: 26 passed.
- Strict mypy checking: passed for all eight source files.
- Full suite: 70 passed in 14.08 seconds against disposable PostgreSQL 18.
- `scripts/verify_coverage_pool.py --dataset artifacts/t4a/reviews.csv`: passed;
  source replay reproduced the 794-candidate pool and original 500-ID freeze.
- Result audit: all 500 unique IDs match the original sample; each summary
  denominator totals 500; all prior completed states are unchanged; all 830
  compressed source-response hashes match their report references.

Issue #19's AcousticBrainz study is complete. Spotify matching and the combined
Spotify coverage column remain in #36; this study makes no Spotify coverage claim.

## Historical implementation validation

The sections below retain the implementation checks and the original input
blocker. Issue #38 and the completed live study above resolve that blocker.

Validated on 2026-12-01 using the locked Python environment. Coverage tests use
controlled MusicBrainz and AcousticBrainz responses and inspect the saved sample,
report, and CLI outcomes. They do not claim live provider coverage.

## Deterministic checks

- `.venv/Scripts/python.exe -m pytest tests/test_coverage.py -q`: 16 passed.
- `.venv/Scripts/python.exe -m mypy src`: strict checking passed for seven source files.
- `.venv/Scripts/python.exe -m pytest -q`: 60 passed in 13.82 seconds against
  a disposable PostgreSQL 18 container on loopback port 54331. Existing persistence
  tests exercised real isolated PostgreSQL schemas; coverage reports use local files.
- Staged `git diff --check`: passed.

Red/green cycles reproduced the absent sampling and measurement workflows, absent
CLI commands, and malformed MusicBrainz responses being counted as ambiguity.
The tests now verify fixed denominators, duplicate-ID handling, shared review
provenance, unchanged freezes, sample hash validation, publication cutoff and
version evidence, missing versus operational outcomes, per-feature and joint
counts, genre/period breakdowns, and separate report files. The CLI test runs the
actual commands with controlled network responses and no database configuration.

## Real-study preflight

The available reviewed input is `examples/random-access-memories.json`, the original
13-track US edition of Daft Punk's album. Its cached MusicBrainz track list is under
the ignored `artifacts/t2/release.json`. Preparing candidate entries from that
track list and passing them to `freeze_coverage` produced:

```json
{
  "status": "blocked_before_feature_requests",
  "required_unique_recordings": 500,
  "available_unique_recordings": 13,
  "reason": "Need 500 unique recording IDs before availability checks; found 13"
}
```

The local preflight input and result are saved in `artifacts/t4/available-input.json`
and `artifacts/t4/preflight.json`. Reproduce the size check with:

```powershell
uv run playlist freeze-coverage --input artifacts/t4/available-input.json --output artifacts/t4
```

This is a concrete input blocker, not a provider outage. No new live provider calls
were made. The one development album was already feature-checked for issue #17,
so it is not an independent sampling frame. No real 500-recording freeze or coverage
percentage is claimed. The test suite's synthetic recordings are not study data.

To run the study, supply an independently selected pool of at least 500 unique
candidate MusicBrainz recording IDs with reviewed-edition manifests from the
accepted Pitchfork dataset, across genres, artists, and release decades. Preserve
the pre-availability selection and edition/version evidence. Then run the two
commands in [coverage.md](coverage.md). Unknown edition matches remain ambiguous
within the frozen sample; provider misses and outages never trigger replacements.

Spotify matching and its final combined column remain a separate ticket.

## Standards

A separate standards reviewer found that conflicting returned release identities
were reported as ambiguity, contrary to the documented operational-failure rule.
The workflow now checks the requested release ID before resolving the edition.
A regression reproduced the defect and verifies operational failure with no feature
requests. The reviewer also flagged the pending validation document; this file
resolves that missing link. Follow-up review confirmed both findings resolved.

## Spec

A separate specification reviewer found that sorting all genre/period/artist groups
together could select 500 artist groups from one genre before visiting later genres.
Sampling now rotates hierarchically through genres, periods, and artists. A regression
with 603 artist groups verifies that later genres and periods remain represented.
The reviewer also requested the concrete real-study blocker, recorded above.
Follow-up review confirmed both findings resolved; no scope creep was identified.

Both reviewers compared only this ticket's changes against starting commit
`ff8a6cf776f1fae0bde464416e9bc1836938823e`. Existing ADR and planning changes were
excluded. Final review has zero unresolved standards findings and zero unresolved
specification findings. The documented input blocker remains a limitation of the
real study, not evidence of provider absence.
