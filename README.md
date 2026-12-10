# Fixture playlist prototype

For real reviewed-album preparation, see [Reviewed album ingestion](docs/ingestion.md).
For the independent 500-recording study, see [AcousticBrainz coverage](docs/coverage.md).
The real input pool and frozen sample are ready: see [Candidate preparation](docs/candidate-preparation.md).
For read-only Spotify identity matching, see [Spotify MCP matching](docs/spotify-matching.md).
For Spotify and combined coverage on that frozen sample, see [Spotify coverage](docs/spotify-coverage.md).

Issue #16 establishes the executable fixture boundary. It does not call MusicBrainz,
AcousticBrainz, a model, or Spotify. All recordings and review passages are synthetic.

## Run with Docker Compose

Install Docker with Compose. In PowerShell, set a local development password using
letters and digits so it is also safe in the database URL:

```powershell
$env:POSTGRES_PASSWORD = [guid]::NewGuid().ToString('N')
docker compose up -d --wait db
docker compose run --rm app
```

The command prints a validated six-recording, 30-minute preview and writes a uniquely
named JSON run into `artifacts/`. Repeated runs reuse the same immutable catalog
snapshot. PostgreSQL data persists in the `postgres_data` volume across container
restarts. `docker compose down` retains it. Keep the same password when restarting
an existing volume. Do not use `down -v` unless you intend to delete local data.

## Local development and behavioral tests

Python 3.12 or later and uv are required. Python keeps the future catalog, evaluation,
and training workflows in one language. Pydantic validates versioned JSON boundaries;
psycopg uses PostgreSQL transactions; pytest tests public workflows; mypy checks types.
`uv.lock` pins dependencies. No paid model API or provider credentials are required.

```powershell
uv sync --frozen
$env:DATABASE_URL = "postgresql://fixture:$env:POSTGRES_PASSWORD@127.0.0.1:54329/playlist"
uv run playlist fixture-preview
uv run mypy src
```

Create a dedicated disposable test database, then run the full suite:

```powershell
docker compose exec db createdb -U fixture playlist_test
$env:TEST_DATABASE_URL = "postgresql://fixture:$env:POSTGRES_PASSWORD@127.0.0.1:54329/playlist_test"
uv run pytest
```

Tests require real PostgreSQL and fail if its URL is absent. They use only the fixture
snapshot table and can be rerun. Use `uv run pytest tests/test_workflow.py` during edits.
External provider checks are separate future workflows, never part of this suite.

## Contracts and storage

`src/playlist/contracts.py` defines schema version 1 for Recording, Evidence, Intent,
Candidate, Ranking, Preview, Run, Catalog, and SaveOperation. Unknown fields and schema
versions are rejected. Catalog validation checks reviewed-release membership and
required BPM/key/scale. Run validation checks candidate and evidence references,
unique ranked preview identities, duration, and catalog/index provenance.

The fixture table stores an immutable JSONB catalog snapshot keyed by catalog version,
with a content hash preventing silent replacement. This is a fixture storage boundary,
not the production normalized ingestion schema. Multiple release relationships are
retained on each unique recording. The run embeds the complete snapshot, intent,
candidates, controlled rankings, preview, timing, and app/model/catalog/index versions.
The fixture index version identifies the supplied evidence set; no search index exists yet.

SaveOperation establishes the wire contract only; it does not perform or persist Spotify
saves. General prompt interpretation, phases, constraint enforcement, retrieval, ranking,
and transition-aware sequencing are delivered by later tickets. This CLI accepts only
the fixed fixture scenario and does not claim to handle arbitrary listener prompts.

## Credentials

Pass connection settings through environment variables. Run artifacts are constructed
from explicit fields and never copy environment variables or database URLs. CLI failures
omit raw connection exceptions. Docker uses an allowlist build context that includes
only source and dependency files. Local secrets, database files, caches, and artifacts
are excluded from new Git additions. The previously tracked `.env.local` is removed from the Git index while preserving
the local file. Do not put real credentials in fixtures.
