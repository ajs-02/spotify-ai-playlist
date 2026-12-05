# Issue #19 validation

Update: issue #38 has supplied the independent candidate pool and frozen sample
in `data/coverage/t4a/`. The input blocker recorded below is historical; see
[candidate-preparation-validation.md](candidate-preparation-validation.md).
The AcousticBrainz measurement itself remains to be run under #19.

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
