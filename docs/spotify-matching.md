# Read-only Spotify matching

Issue #29 adds a local stdio MCP server. It accepts independently selected
MusicBrainz recording identities and returns Spotify matching observations.
It does not change the catalog, provide ranking evidence, or create playlists.

## Start the server

Set `SPOTIFY_CLIENT_ID` and `SPOTIFY_CLIENT_SECRET` in the server process's
environment, then run:

```powershell
uv sync --frozen
uv run playlist-spotify-mcp
```

For an MCP client configuration, use command `uv` and arguments
`run`, `--directory`, the absolute repository path, `playlist-spotify-mcp`.
Supply credentials through that client's secret environment mechanism.
For a local ignored `.env.local`, `uv run --env-file .env.local playlist-spotify-mcp`
also works. Credentials are never MCP tool arguments or tool outputs.
Only stdio is exposed; the server is not a public HTTP service.

The server uses Spotify's
[client credentials flow](https://developer.spotify.com/documentation/web-api/tutorials/client-credentials-flow).
This flow reads public catalog metadata and does not authorize user-library or
playlist writes. The redirect URI is unused here. A future save workflow needs
its own user authorization.

## Tools

`check_authentication` accepts no arguments and returns `authenticated` or
`operational_failure` with a fixed reason code. It checks token acquisition;
`match_recording` additionally checks access to search.

`match_recording` accepts `recording` and an explicit two-letter uppercase
`market`, such as `US`. Recording fields are:

- `recording_id`: normalized MusicBrainz UUID.
- `title`, `artists`: the exact independently sourced title and artist credits.
- `duration_ms`: positive independently sourced duration, or explicit `null` if unknown.
- `isrcs`: independently sourced ISRCs, or an empty list if unavailable.
- `identity_source`: provenance identifying the independent evidence.
- `schema_version`: optional, defaults to 1.

Unknown recording fields are rejected, including preselected Spotify identities.
The caller must obtain these inputs independently; schema validation cannot prove
the truth of a caller's evidence. Do not copy Spotify search results into these
fields to manufacture an exact match.

## Version policy

Policy `isrc-title-artists-duration-v1` confirms only one unique Spotify ID with
an independently supplied ISRC, equal normalized title and complete artist set,
duration within 2,000 milliseconds, and explicit playability in the requested
market. Normalization applies Unicode NFKC, case folding, and whitespace only.
Spotify ISRC strings are converted to uppercase before format validation and comparison.
It never removes live, remix, remaster, or edition qualifiers. The duration
tolerance allows encoding differences; it is not a fuzzy version fallback.

Multiple exact Spotify IDs remain ambiguous, even when they share an ISRC.
Spotify relinking also remains ambiguous. The server does not automatically
approve the substitute described by
[Spotify track relinking](https://developer.spotify.com/documentation/web-api/concepts/track-relinking).
These conservative rules can undercount matches when providers disagree about
artist credits or release duplicates. Such cases need explicit identity review.

An unknown duration prevents exact confirmation while still permitting search.
Without an ISRC, title/artist search supplies observations for review, but cannot
confirm a recording. All search pages are read, up to Spotify's 1,000-result
search window. A remaining page at that limit is an operational failure, not a
complete match. Pagination requests stay on the fixed Spotify endpoint and keep
the original query and market. See the
[search API](https://developer.spotify.com/documentation/web-api/reference/search).

## Results and failures

Every result retains recording ID, independent source, market, timestamp, policy,
search endpoint, attempted queries, and normalized candidate observations,
including ISRC, duration, artist credits, restrictions, markets, and relinking.
Only `confirmed` returns a selected `spotify_uri`.

- `confirmed`: one exact identity, playable in the requested market.
- `ambiguous`: candidates exist but identity or playability is uncertain.
- `unavailable`: no candidates returned for this query and market. This does not
  establish worldwide absence.
- `market_dependent`: one exact identity is explicitly unplayable in the requested
  market. Restrictions are preserved; this does not prove availability elsewhere.
- `operational_failure`: missing credentials, auth rejection, transport failure,
  malformed responses, HTTP errors, or exhausted search window.

Tokens stay in memory and refresh before expiry. A search HTTP 401 triggers one
token refresh and retry. HTTP 429 returns `rate_limited`; callers must back off
before retrying. There is no unbounded automatic retry. Provider errors expose
fixed reason codes, never response bodies, tokens, or authorization headers.
Provider response fields outside the documented observation fields are discarded.

## Repeat the live check

Prepare a recording input JSON from independent evidence, then explicitly run:

```powershell
uv run --env-file .env.local python scripts/check_spotify_matching.py --input path/to/recording.json --market US --output artifacts/spotify/check.json
```

The script starts the real stdio server, authenticates and searches through MCP,
validates the response, and saves the input and result. It refuses to overwrite
an existing report. Exit 1 means operational failure; ambiguity and absence are
valid completed observations, not proof of a playable exact match.

Controlled checks use `python -m pytest tests/test_spotify.py -q` and strict types
use `python -m mypy src`. Run these outside a Windows sandbox that blocks the
loopback socket needed by asyncio. Live checks are separate from pytest.
See [validation results](spotify-matching-validation.md).
