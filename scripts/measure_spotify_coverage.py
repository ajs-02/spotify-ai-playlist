"""Live read-only Spotify coverage for an existing frozen study."""
import argparse
import asyncio
import gzip
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from playlist.coverage import CoverageSample
from playlist.spotify_coverage import measure_spotify_coverage, retry_spotify_coverage


async def run(args):
    sample = CoverageSample.model_validate_json(args.sample.read_text(encoding='utf-8'))
    opener = gzip.open if args.audio.suffix == '.gz' else open
    with opener(args.audio, 'rt', encoding='utf-8') as stream:
        audio = json.load(stream)
    parameters = StdioServerParameters(command=sys.executable, args=['-m', 'playlist.spotify'],
        env={key: os.environ[key] for key in ('SPOTIFY_CLIENT_ID', 'SPOTIFY_CLIENT_SECRET') if key in os.environ})
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            if args.retry_report:
                previous = json.loads(args.retry_report.read_text(encoding='utf-8'))
                if previous['market'] != args.market:
                    raise ValueError('Retry market must match the previous report')
                report = await retry_spotify_coverage(sample, audio, previous, args.output, session)
            else:
                report = await measure_spotify_coverage(sample, audio, args.output, session, args.market)
    print(json.dumps(report['summary'], indent=2))
    print(f"Coverage report: {args.output / 'report.json'}")
    return 0 if report['complete'] else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sample', type=Path, required=True)
    parser.add_argument('--audio', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--market', required=True)
    parser.add_argument('--retry-report', type=Path, help='Retry only failed MCP results in this report')
    args = parser.parse_args()
    try:
        raise SystemExit(asyncio.run(run(args)))
    except Exception:
        parser.exit(1, 'Coverage failed. Check inputs, credentials, transport, and output path.\n')
