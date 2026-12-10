# Spotify coverage result bundle

The unchanged 500-recording sample produced 171 confirmed playable Spotify
matches in the US market, 299 ambiguous results, and 30 searches with no candidates.
Combined audio-feature and Spotify coverage is 142/500, or 28.4%. No operational
failures remain. See [validation and limitations](../../../docs/spotify-coverage-validation.md).

- `report.json.gz`: final report, including exact matching and combined coverage.
- `initial-report.json.gz`: completed first Spotify run, including two parser failures.
- `retry-matches.jsonl`: the two corrected MCP observations; 498 other results were reused.
- `sources.tar`: 72 compressed, content-addressed MusicBrainz edition responses.
- `identity-requests.jsonl`: records 57 cached source reads and 15 fresh network reads.
- `lowercase-isrc-responses.json.gz`: two public Spotify responses used to diagnose ISRC casing.
- `manifest.json`: sample identity, market, aggregate results, original audio-report hash,
  and SHA-256 hashes of the evidence artifacts.

The original sample and audio study remain in `../t4a/` and `../t4-results/`.
The final report preserves the original audio observation time and adds Spotify
measurement and retry provenance. `checked_at` on a cached MusicBrainz source is
the time it was read for this run; the request audit retains its earlier cache time.

Use Python's `gzip.open(path, 'rt', encoding='utf-8')` to read compressed JSON.
The source-response hashes identify decompressed canonical JSON; manifest hashes
identify stored artifact bytes. The audit command in the validation document reads
the tar archive directly without extracting files or accessing live providers.
