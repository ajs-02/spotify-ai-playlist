# Issue #29 validation

Validated December 7, 2026, America/Los_Angeles.

## Controlled checks

- `.venv/Scripts/python.exe -m pytest tests/test_spotify.py -q`: 29 passed.
- `.venv/Scripts/python.exe -m mypy src`: passed for all nine source files.
- Full suite with `TEST_DATABASE_URL` pointing to a disposable PostgreSQL 18
  container on loopback port 54331: 99 passed in 15.41 seconds.

Tests connect an MCP client to the real server over in-memory transport and
control only HTTP provider responses. Red/green cycles covered exact confirmation,
live/remix and artist/duration/ISRC mismatches, missing independent ISRCs, market
restrictions, relinking, duplicate IDs, multiple candidates, pagination, malformed
responses, auth failures, token refresh, HTTP 429/outages, and invalid MCP inputs.
Checks assert that provider error bodies and credentials are absent from outputs
and captured logs. The matching workflow requires no database writes; existing
persistence tests used real PostgreSQL.

The Windows sandbox blocked asyncio's local event-loop socket before the first
MCP request. Running the tests outside that sandbox resolved the hang. No test
or runtime workaround was added to bypass MCP transport.

## Live read-only check

The existing reviewed Random Access Memories edition independently supplied
MusicBrainz recording `0c871a4a-efdf-47f8-98c2-cc277f806d2f`, Give Life Back to Music.
A MusicBrainz recording lookup supplied ISRC `USQX91300101`, artist credits and
duration. Its raw response and the input are preserved in
[`data/spotify/t15/`](../data/spotify/t15/).

```powershell
uv run --env-file .env.local python scripts/check_spotify_matching.py --input data/spotify/t15/input.json --market US --output artifacts/spotify/new-check.json
```

The final check at `2026-12-08T05:18:52Z`, December 7 locally, started the real
stdio MCP server, acquired a Spotify token with HTTP 200, searched with HTTP 200,
and returned `ambiguous`. Spotify returned three IDs sharing the ISRC and credited
Daft Punk alone; MusicBrainz credited Daft Punk and Nile Rodgers. The policy
preserved the discrepancy, returned no selected URI, and made no playlist writes.
The completed result is in [`live-us.json`](../data/spotify/t15/live-us.json).

This proves authentication, stdio transport, live search, parsing and ambiguity
reporting. It does not claim a live confirmed match or 500-recording coverage.
Confirmed matching is exercised by controlled responses. Conservative artist and
duplicate-ID handling can undercount exact matches and is documented in the
[matching policy](spotify-matching.md). Issue #36 owns the frozen-sample coverage
and combined report.

## Review scope

Review starts at user-confirmed commit `a8a86e29d02ed6d2124fa7e4c5d3f18a3b1a6db8`.
Pre-existing ADR, agent instruction, planning, and research changes are excluded
from this implementation and its commits.
