# Issue #17 validation

Validated on 2026-11-29 with Python from the locked uv environment and an isolated
PostgreSQL 18 cluster on loopback port 55434. `playlist_test` held controlled test
data; `playlist_live` held the real sample. No Spotify or model calls were made.

## Deterministic checks

- `uv sync --frozen`: locked dependencies available.
- `.venv/Scripts/python.exe -m pytest tests/test_ingestion.py -q`: 17 passed.
- `.venv/Scripts/python.exe -m pytest -q`: 32 passed after review fixes.
- `.venv/Scripts/python.exe -m mypy src`: all six source files passed strict checking.
- Task-file `git diff --check`: passed. Existing unrelated ADR edits were excluded.

Tests first reproduced absent ingestion, nonfinite feature persistence, provider
identity mismatch, outage overwrites, song-only evidence admitting unmentioned
tracks, malformed MusicBrainz response handling, and stale overlap after a clean
refresh. Each regression passed after its implementation change.

## Live sample

Downloaded the `mattismegevand/pitchfork` CSV and selected the original Daft Punk
review published May 20, 2013. The 2023 anniversary review was excluded. Verified
the supplied short passage against the dataset text, then resolved the original
13-track US CD through MusicBrainz. The manifest documents the edition decision.

Final commands, with `DATABASE_URL` pointing at `playlist_live`:

```powershell
.venv/Scripts/python.exe -m playlist.cli ingest-review --input examples/random-access-memories.json --output artifacts/t2/reviewed
.venv/Scripts/python.exe -m playlist.cli export-catalog --output artifacts/t2/reviewed
.venv/Scripts/python.exe -m playlist.cli ingest-review --input examples/random-access-memories.json --output artifacts/t2/reviewed
.venv/Scripts/python.exe -m playlist.cli export-catalog --output artifacts/t2/reviewed-repeat
```

Both ingestions retained one review with 13 verified and eligible recordings,
13 memberships, and 26 offset-zero feature responses. No missing responses,
invalid required features, rejected editions, or live API failures occurred.
Both exports had the same content version:

`e2d69ea97c5913e6625917fc6c2fb29644662b8aa3f278f1e79bf0d8e2d99799`

The exported bytes were compared, and all 26 compressed source payload hashes
were checked against their stored provenance. Source responses and reports remain
under ignored `artifacts/t2/`. The verification database was stopped after checks.

## Review

Separate standards and specification agents reviewed changes from starting commit
`56ab79f6c56364a1c00fafb49ff07f6b90a54bf8`.

Standards review found malformed response reporting and stale overlap on refresh.
Specification review independently found malformed response reporting. Both were
fixed with regression tests. A follow-up concern about compatibility with the
provisional commit's schema does not apply to a deployed database: this introduces
the first curated schema, and the provisional commit was never pushed or released.
The final commit includes the complete schema. The sole live verification review
was fully reingested after the schema change.

Edition selection and passage attribution remain curated inputs. The workflow
validates them against provider identities; it does not infer a physical pressing
from review prose or measure coverage beyond this one development sample.
