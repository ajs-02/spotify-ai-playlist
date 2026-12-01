# Issue #18 validation

Validated on 2026-11-30 using the locked uv environment and a disposable PostgreSQL
18 Docker container on loopback port 54330. Batch tests create and remove isolated
schemas inside the temporary `playlist_test` database.

## Deterministic checks

- `uv run pytest tests/test_batch_ingestion.py -q`: 12 passed.
- `uv run pytest tests/test_batch_ingestion.py -q -k batch_command`: passed after
  reproducing and fixing the UTF-8 BOM manifest issue found during review.
- `uv run mypy src`: passed strict checking for all six source files.
- `uv run pytest -q`: 44 passed in 10.52 seconds, including all 12 batch tests.
- Scoped `git diff --check`: passed.

Tests use controlled responses at the provider boundary and observe ingestion
reports, catalog exports, and CLI artifacts. They verify:

- Resume after an interruption between albums, with no repeated completed work.
- Shared normalized recording IDs across editions, preserving both reviews and
  memberships while requesting only selected offset-zero responses.
- Durable cache reuse across separate calls and after an album transaction fails.
- Ambiguous, missing, invalid-feature, permanent-failure, and transient-failure
  outcomes; retry only failed transient requests on the next invocation.
- A deferred PostgreSQL trigger that injects failure at COMMIT, proving catalog
  changes and their checkpoint roll back together. Resume then succeeds offline.
- Repeated and duplicate inputs, changed evidence, conflicting manifests, and
  checkpoint invalidation after a single-review refresh.
- CLI report files and stable versioned catalog exports, including a manifest with
  the UTF-8 BOM emitted by Windows PowerShell 5.1.

Red/green cycles reproduced the absent batch interface, absent cache reuse,
incorrect eligible IDs in failed-attempt reports, absent CLI command, and BOM parsing
failure before each corresponding implementation fix.

## Live-service checks

No live MusicBrainz, AcousticBrainz, model, or Spotify calls were made for this ticket.
These tests establish batch persistence and retry behavior, not current provider
availability or broader catalog coverage. Issue #17's separate live sample results
remain in `ingestion-validation.md`.

## Standards

A separate reviewer found no documented-standard violations or substantial code
smells. It found one CLI compatibility issue: the documented PowerShell command can
write a BOM that the original JSON reader rejected. The CLI now reads `utf-8-sig`,
and the command test verifies this input. No unresolved standards findings remain.

## Spec

A separate reviewer found no missing requirements, scope creep, or established
correctness defects against issue #18 and the approved catalog preparation boundary.
Both reviewers compared the task files with starting commit
`20828e242c3995c1d248ba812e4b8c95f5dbde53`; unrelated existing work was excluded.

The cache pins selected provider responses in a catalog database. A new selection
run uses a separate database. Batch reports are historical attempt outcomes; the
export is the current eligible catalog. Preserve PostgreSQL backups and compressed
source artifacts together to retain resume state and provenance.
