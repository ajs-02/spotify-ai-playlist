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

Docker is not installed in the execution environment. Dockerfile and Compose startup
were reviewed but not executed. Run the documented Docker commands on a Docker host
before treating container startup as verified. No live provider checks were performed;
this ticket deliberately uses controlled synthetic inputs.
