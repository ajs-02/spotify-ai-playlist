# Issue #36 validation

## Real US-market study, December 8, 2026

All 500 recordings from the original frozen sample were queried through the
read-only Spotify MCP server. No recording was replaced or removed. The final
report is complete, with no unresolved operational failures.

| Metric | Count / 500 | Coverage |
| --- | ---: | ---: |
| Confirmed exact playable Spotify version | 171 | 34.2% |
| Ambiguous Spotify match | 299 | 59.8% |
| No Spotify candidates in US market | 30 | 6.0% |
| Exact version unplayable in US market | 0 | 0% |
| Operational failure | 0 | 0% |
| Required audio features and confirmed Spotify match | 142 | 28.4% |
| All measured audio features and confirmed Spotify match | 142 | 28.4% |

The prior AcousticBrainz measurement remains unchanged: 379 recordings had all
measured audio features. Twenty-nine confirmed Spotify recordings lack required
audio features. The combined denominator is 500, not 379 or 171.

| Edition decade | Sample size | Spotify confirmed | Combined required |
| --- | ---: | ---: | ---: |
| 1990s | 91 | 20 | 20 |
| 2000s | 171 | 60 | 59 |
| 2010s | 130 | 45 | 34 |
| 2020s | 108 | 46 | 29 |

The machine-readable report also retains genre and artist breakdowns, individual
audio-feature states, independent matching inputs, source hashes, search queries,
candidate observations, timestamps, and market context.

These are strict matching-policy results, not a claim that only 34.2% of the songs
exist on Spotify. The independent evidence supplied ISRCs for 322 recordings;
178 lacked them. Seven recordings had unknown durations. Missing ISRCs or duration
prevent exact confirmation, and multiple matching Spotify IDs remain ambiguous.
No automatic substitutions or relaxed matching thresholds were used.

## Measurement and recovery

The sample ID is
`3ba5f917cb65ab7dbceb35f6690d63fe0e7669872fd42cea4bdeaafd6f0439f5`.
The original sample is in `data/coverage/t4a/sample.json`; the unchanged audio
report is in `data/coverage/t4-results/report.json.gz`.

The initial command was:

```powershell
.venv/Scripts/python.exe scripts/measure_spotify_coverage.py --sample data/coverage/t4a/sample.json --audio data/coverage/t4-results/report.json.gz --market US --output artifacts/coverage/t5-us
```

During independent-source collection, seven missing MusicBrainz durations exposed
an input-contract limitation. An explicit null duration now permits searching but
cannot confirm an exact match. The run restarted before any Spotify matching,
reusing 57 hash-verified edition responses and fetching the remaining 15. The
request audit distinguishes cached reads from network observations and retains
the original cached timestamps. All 72 source responses are preserved.

The 500-call MCP run finished at `2026-12-09T05:40:32Z`, December 8 in Los Angeles.
Two responses failed because Spotify returned lowercase ISRCs. Saved public
responses reproduced the parser failure. Canonical uppercase conversion fixed it
without weakening format validation or exact-match requirements.

```powershell
.venv/Scripts/python.exe scripts/measure_spotify_coverage.py --sample data/coverage/t4a/sample.json --audio data/coverage/t4-results/report.json.gz --market US --retry-report artifacts/coverage/t5-us-final/report.json --output artifacts/coverage/t5-us-retry
```

This retried only the two failed recordings, both of which became ambiguous.
The other 498 observations remained unchanged. The final report completed at
`2026-12-09T05:40:57Z`. It combines the earlier audio study, the initial Spotify
measurement, and this targeted retry; it is not a simultaneous provider refresh.

## Verification

- Full suite: 117 passed in 43.14 seconds against disposable PostgreSQL 18.
- Strict typechecking: passed for all 10 source files.
- Controlled tests cover joins, original denominators, market outcomes, duplicate
  or mismatched IDs, provider failures, missing durations, lowercase ISRCs, and
  retries that preserve completed observations.
- Artifact audit: all 500 IDs unchanged; all joins and breakdowns reproduced;
  all 72 source-response hashes verified; every independent input traced to its
  source; all 498 reused observations unchanged.

Reproduce the offline artifact audit without credentials:

```powershell
.venv/Scripts/python.exe scripts/verify_spotify_coverage.py --sample data/coverage/t4a/sample.json --audio data/coverage/t4-results/report.json.gz --report data/coverage/t5-results/report.json.gz --sources data/coverage/t5-results/sources.tar --initial-report data/coverage/t5-results/initial-report.json.gz
```

The [durable result bundle](../data/coverage/t5-results/README.md) includes both
reports, source responses, request/retry records, parser diagnostics, and artifact
hashes. No credentials are included.

## Standards

Review against user-approved base `87c6495` found no documented-standard
violations. One maintainability suggestion identified duplicated MCP invocation
and validation in measurement and retry. Both now use a shared boundary helper;
follow-up review confirmed the finding resolved. JSONL evidence uses explicit LF
line endings so artifact hashes match Git blobs across platforms.
After the cleanup, all 47 focused MCP/coverage tests, strict typechecking, and
the offline report audit passed again. Credential scanning passed for code,
documentation, and decompressed evidence artifacts.

## Spec

The separate specification review found no missing requirements, incorrect
behavior, or material scope creep. It independently ran the offline artifact audit.
The final review has zero remaining standards findings and zero spec findings.
