# Spotify and combined coverage

Issue #36 extends the frozen 500-recording AcousticBrainz study with read-only
Spotify matching. It uses the custom MCP server from #29 and keeps the original
sample, audio observations, and denominator. No database or playlist is changed.

## Run the study

Set `SPOTIFY_CLIENT_ID` and `SPOTIFY_CLIENT_SECRET` in the environment, then run:

```powershell
.venv/Scripts/python.exe scripts/measure_spotify_coverage.py --sample data/coverage/t4a/sample.json --audio data/coverage/t4-results/report.json.gz --market US --output artifacts/coverage/t5-us
```

Use a new output directory for each measurement. The script validates that the
audio report and sample contain exactly the same 500 unique recording IDs before
making provider requests. The market is required and must be two uppercase letters.
Missing, duplicate, extra, or cross-market results cannot be joined into a report.

The workflow fetches each distinct reviewed MusicBrainz edition with recordings,
artist credits, and ISRCs. Release lookups support those includes in the
[MusicBrainz API](https://musicbrainz.org/doc/MusicBrainz_API).
Requests are spaced at least three seconds apart. Transient errors receive up to
three attempts with increasing delays. Source responses are compressed and hashed.
The edition must still match the approved review and track list. Conflicting
independent identities remain ambiguous; malformed responses are operational
failures. Neither outcome removes a recording from the sample.

Recording titles, artist credits, durations, and ISRCs come from MusicBrainz.
Each valid independent identity is passed to `match_recording` over a real MCP
stdio session. Spotify requests use the matching policy documented in
[spotify-matching.md](spotify-matching.md). Missing ISRCs permit metadata search
but cannot establish a confirmed exact version. An explicitly unknown duration
also permits searching but prevents exact confirmation. A recording with insufficient
independent evidence retains an explicit outcome without sending invalid MCP input.

## Read the report

`report.json` preserves the original audio columns and adds:

- `spotify`: confirmed, ambiguous, unavailable, market-dependent, or operational failure.
- `joint_required_spotify`: reviewed-edition resolution, BPM, key/scale, and a confirmed playable Spotify match.
- `joint_all_spotify`: all measured audio features and a confirmed playable Spotify match.

Each column reports counts and fractions of the original 500. Genre, edition
decade, and artist breakdowns also report fractions within each group. Shared
recordings count once per group and once overall. Groups can overlap.

Combined-state precedence is operational failure, ambiguous, invalid, missing,
not attempted, unavailable, then market-dependent. All requirements must pass for
`available`. Individual audio states and the full Spotify result remain visible,
even when a different failure takes precedence in a combined column.

`unavailable` means the search returned no candidates in the requested market,
not that the recording is absent worldwide. `market_dependent` means one exact
version was found but could not play in that market. Ambiguity includes competing
versions, metadata mismatches, missing ISRC evidence, relinking, and unknown
playability. See each result's reason and observations. Coverage measures the
strict matching policy as well as provider data availability.

Each row includes the independent MCP input, MusicBrainz source URLs and hashes,
Spotify queries, candidate observations, matching policy, market, and timestamp.
`matches.jsonl` saves each completed result as the run proceeds. Only `report.json`
is a completed measurement. An interrupted run directory is not a completed report;
rerun with the same frozen sample in a new directory. Exit status 1 and
`complete: false` indicate operational failures, never measured absence.

For a completed report with operational MCP failures, add
`--retry-report path/to/report.json` and use a new output directory. This retries
only failed results with a valid saved independent input. Completed observations
are reused unchanged. No MusicBrainz or AcousticBrainz requests occur in this
retry mode. Failed independent inputs require a new full measurement. Keep the
previous report and its source files; the retry report records their report hash,
the retried recording IDs, and the number of reused observations.

The audio and Spotify observation timestamps differ. This is a join of two
measurements on the same sample, not a simultaneous refresh of both providers.
Credentials remain in the server environment and are excluded from artifacts.

## Validation

```powershell
.venv/Scripts/python.exe -m pytest tests/test_spotify_coverage.py -q
.venv/Scripts/python.exe -m mypy src
```

The controlled suite exercises joins, fixed denominators, all outcome classes,
market validation, the actual MCP server, independent-source failures, and
provenance retention. Live results are recorded separately in
[spotify-coverage-validation.md](spotify-coverage-validation.md).
