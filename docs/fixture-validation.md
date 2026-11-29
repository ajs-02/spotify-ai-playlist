# Issue #16 validation

Implemented T1: Run a fixture playlist preview.

Validation on 2026-11-28:

- Initial workflow test failed because the application did not exist.
- Local PostgreSQL 18.6 disposable cluster, bound to loopback port 55433.
- `python -m pytest -q`: 15 passed, including PostgreSQL round trips, immutable
  version rejection, invalid catalog and trace rejection, CLI output and secret omission.
- `python -m mypy src`: passed for all five source files.
- `python -m playlist.cli fixture-preview`: emitted six unique synthetic recording
  IDs, 1800 seconds, within-target status, and a versioned JSON artifact.
- Temporary PostgreSQL instance stopped after verification.
- Standards review: no actionable findings.
- Specification review: tracked `.env.local` finding resolved by removing it from
  the Git index while retaining the local file.

Docker follow-up verified on 2026-11-29:

- Docker Desktop 4.100.1, Engine 29.9.3, Linux containers through WSL2.
- `docker compose -p playlist-t1-check up -d --wait db`: PostgreSQL became healthy.
- `docker compose -p playlist-t1-check run --build --rm app`: image built with
  frozen dependencies and emitted the expected 1800-second synthetic preview.
- `docker compose -p playlist-t1-check down`, followed by database startup:
  the fixture snapshot remained in the persistent volume, with one catalog row.
- A second container preview matched the first and wrote a distinct run artifact.
  Both host-mounted JSON files passed Run contract validation.
- Created a separate `playlist_test` database in the PostgreSQL container.
  `python -m pytest -q`: all 15 tests passed against that database.
- Verification containers and network were removed with `docker compose down`.
  The isolated verification volume and built image remain; the default development
  Compose project was not used.

No live provider checks were performed; this ticket uses controlled synthetic inputs.
