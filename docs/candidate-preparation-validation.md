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

Edition review approved 72 proposals and deferred 12. Deferrals include unsupported
bonus/demo programs, an edition missing the bonus disc discussed by its review,
mixed live/studio recordings needing per-recording classification, and insufficient
review evidence. The final ledger retains 32 ambiguous and 16 missing reviews.
No failed review was replaced to increase the recording count.

The exported pool contains 794 unique real IDs and 794 review/recording relationships.
The existing sampler froze 500 unique IDs covering all 72 approved artists and
18 verbatim genre labels, one of which is `N/A` for 12 recordings. Edition decades:

| Edition decade | Frozen recordings |
| --- | ---: |
| 1990s | 91 |
| 2000s | 171 |
| 2010s | 130 |
| 2020s | 108 |

The study is conditional on the explicitly approved editions. It is not a
population-weighted estimate of all Pitchfork reviews or all MusicBrainz recordings.
The 48 unresolved upstream reviews remain visible separately; future feature
misses or ambiguities within the frozen 500 must remain in its denominator.

Dataset SHA-256:
`589b4b9666290fc05c831acb4e16a03a08129572d5c48317a95fda42d8098eb4`

Selection ID:
`8ce8d267643622f22994760f5efa1a178b9d913c210ca2324dc908dbf61e7004`

Frozen sample ID:
`3ba5f917cb65ab7dbceb35f6690d63fe0e7669872fd42cea4bdeaafd6f0439f5`

The committed `data/coverage/t4a/` bundle contains the real manifest, frozen sample,
curation decisions, ledgers, and 204 cached MusicBrainz responses. The full source
CSV and preparation attempts remain under ignored `artifacts/t4a/`. Commands to
reproduce the selection, discovery, export and freeze are in the usage document.

## Checks

- Focused preparation tests: 10 passed, covering cutoff and selection pinning,
  cache reuse, transport/malformed-response recovery, empty selections, verbatim
  evidence, live-version evidence, duplicate IDs with shared review relationships,
  unresolved outcomes, and the CLI selection command.
- Strict mypy checking passed for eight source files.
- Full suite after review fixes: 70 passed in 13.46 seconds against a disposable PostgreSQL 18
  container on loopback port 54331.
- `python scripts/verify_coverage_pool.py --dataset artifacts/t4a/reviews.csv`
  passed. It replayed selection, discovery and export offline and reproduced the
  exact pool and preparation report. Both original and reordered/duplicated
  candidates produced the same frozen sample.

Initial review found malformed-response cache poisoning, malformed proposal
classification, and an empty-selection crash. Regression tests reproduced and
verified fixes. The live response check also caught the search API's `count` field
being confused with a browse-response field; tests now use the observed search shape.

## Standards review

The post-commit standards reviewer found one remaining recovery defect: nullable or
malformed optional search fields could pass cache validation and then fail during
proposal filtering. The boundary now validates consumed optional fields and handles
supported null values. A regression reproduced the persistent failure, then verified
recovery without reselecting reviews. The reviewer confirmed the fix; no unresolved
standards findings remain.

## Specification review

The post-commit specification reviewer found that the source review describes
Cartography as assembled from live and studio sessions. Its blanket studio
classification was unsupported. The entire edition is now explicitly deferred,
pending per-recording version evidence, and contributes no candidates.

This correction changed the provisional pool from 806 to 794 IDs before any
AcousticBrainz or Spotify request. The corrected freeze was created in a separate
local directory, then saved in the committed handoff. The provisional artifacts
remain available in commit `d9b893d`; they must not be used for the study. This was
a source-curation correction, not replacement based on feature availability.

The specification reviewer verified the deferral and replayed the corrected bundle.
No unresolved specification findings or scope creep remain. Both review axes used
starting commit `2e18b128d3b76e20c876a2f819aefa10854b37b0` and excluded unrelated
existing working-tree changes.
