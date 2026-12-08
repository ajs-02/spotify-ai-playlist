# Completed AcousticBrainz coverage study

The frozen 500-recording study found 379 recordings (75.8%) with all measured
features and 121 with missing AcousticBrainz data. All 500 edition identities
resolved. No errors remain unresolved. See
[validation and interpretation](../../../docs/coverage-validation.md).

- `report.json.gz`: final per-recording report with aggregate, genre, period,
  and artist breakdowns, source URLs/hashes, and retry provenance.
- `initial-report.json.gz`: original incomplete run, retained for audit.
- `retry-requests.jsonl`: timestamped network attempts during recovery, including
  four transient 503s and their successful retries.
- `sources.tar`: all 830 content-addressed `.json.gz` provider responses, under
  `sources/`. The final source set also covers the initial report's references.
- `manifest.json`: sample identity, results, retry metadata, and artifact SHA-256s.
- The unchanged sample and preparation evidence are in `../t4a/`.

Read the report with Python's `gzip.open(..., 'rt', encoding='utf-8')` and
`json.load`. Raw response hashes refer to decompressed JSON bytes; manifest hashes
refer to the artifact bytes as stored. `tar -xf sources.tar` restores `sources/`
for inspection. These files contain public provider data and reviewed-edition
provenance, not credentials.

The report retains original local artifact paths as historical provenance.
Within this bundle, `initial-report.json.gz` corresponds to the prior report,
and `retry-requests.jsonl` corresponds to its recorded request-audit path.
The final report combines prior successful/404 observations with a targeted
retry of failed editions and previously blocked feature lookups. No candidates
were replaced, and no Spotify requests were made.
