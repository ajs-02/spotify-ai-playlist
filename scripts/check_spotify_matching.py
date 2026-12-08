"""Explicit live, read-only check through the real stdio MCP transport."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from playlist.spotify import MatchRecording, MatchResult


async def check(args):
    recording = MatchRecording.model_validate_json(args.input.read_text(encoding="utf-8-sig"))
    parameters = StdioServerParameters(
        command=sys.executable, args=["-m", "playlist.spotify"],
        env={key: os.environ[key] for key in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET") if key in os.environ},
    )
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            response = await session.call_tool("match_recording", {
                "recording": recording.model_dump(mode="json"), "market": args.market,
            })
            if response.isError:
                raise RuntimeError("MCP matching rejected the request")
            result = MatchResult.model_validate(response.structuredContent)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        output.write(json.dumps({"input": recording.model_dump(mode="json"),
                                 "result": result.model_dump(mode="json")}, indent=2))
    print(f"{result.status}: {result.reason}; report: {args.output}")
    return 1 if result.status == "operational_failure" else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--market", required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    try:
        raise SystemExit(asyncio.run(check(options)))
    except (ValueError, OSError, RuntimeError):
        parser.exit(1, "Read-only check failed. Check input, credentials, transport, and output path.\n")
