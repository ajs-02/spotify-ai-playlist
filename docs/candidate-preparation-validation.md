# Issue #38 validation

Final artifact verification on 2026-12-05. Preparation used the real
`mattismegevand/pitchfork` dataset and MusicBrainz release API. No AcousticBrainz,
Spotify, or model requests were made.

## Real preparation

The pinned CSV contains 25,709 rows. Before any edition requests, the preparation
command selected 120 contemporary reviews using the method documented in
[candidate-preparation.md](candidate-preparation.md). This study excludes the
previously feature-checked development album.

MusicBrainz initially returned many HTTP 503 responses. Successful responses were
cached; subsequent attempts retried the same reviews at a slower rate. The final
discovery contains 84 proposals, 20 ambiguous searches, 16 missing searches, and
zero outstanding operational failures. These are preparation outcomes, not
AcousticBrainz availability measurements.

Edition review approved 73 proposals and deferred 11. Deferrals include unsupported
bonus/demo programs, an edition missing the bonus disc discussed by its review,
mixed live/studio recordings needing per-recording classification, and insufficient
review evidence. The final ledger retains 31 ambiguous and 16 missing reviews.
No failed review was replaced to increase the recording count.

The exported pool contains 806 unique real IDs and 806 review/recording relationships.
The existing sampler froze 500 unique IDs covering all 73 approved artists and
19 verbatim genre labels, one of which is `N/A` for 12 recordings. Edition decades:

| Edition decade | Frozen recordings |
| --- | ---: |
| 1990s | 89 |
| 2000s | 183 |
| 2010s | 124 |
| 2020s | 104 |

The study is conditional on the explicitly approved editions. It is not a
population-weighted estimate of all Pitchfork reviews or all MusicBrainz recordings.
The 47 unresolved upstream reviews remain visible separately; future feature
misses or ambiguities within the frozen 500 must remain in its denominator.

Dataset SHA-256:
`589b4b9666290fc05c831acb4e16a03a08129572d5c48317a95fda42d8098eb4`

Selection ID:
`8ce8d267643622f22994760f5efa1a178b9d913c210ca2324dc908dbf61e7004`

Frozen sample ID:
`28934f846c5fbf865be2fce92e6bae784cfdcb475e58ed50b8e37c9f8774cc3f`

The committed `data/coverage/t4a/` bundle contains the real manifest, frozen sample,
curation decisions, ledgers, and 204 cached MusicBrainz responses. The full source
CSV and preparation attempts remain under ignored `artifacts/t4a/`. Commands to
reproduce the selection, discovery, export and freeze are in the usage document.

## Checks

- Focused preparation tests: 9 passed, covering cutoff and selection pinning,
  cache reuse, transport/malformed-response recovery, empty selections, verbatim
  evidence, live-version evidence, duplicate IDs with shared review relationships,
  unresolved outcomes, and the CLI selection command.
- Strict mypy checking passed for eight source files.
- Full suite: 69 passed in 13.65 seconds against a disposable PostgreSQL 18
  container on loopback port 54331.
- `python scripts/verify_coverage_pool.py --dataset artifacts/t4a/reviews.csv`
  passed. It replayed selection, discovery and export offline and reproduced the
  exact pool and preparation report. Both original and reordered/duplicated
  candidates produced the same frozen sample.

Initial review found malformed-response cache poisoning, malformed proposal
classification, and an empty-selection crash. Regression tests reproduced and
verified fixes. The live response check also caught the search API's `count` field
being confused with a browse-response field; tests now use the observed search shape.
