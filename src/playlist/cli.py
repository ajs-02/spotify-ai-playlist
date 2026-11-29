import argparse
import os
from pathlib import Path
import psycopg
from .workflow import run_fixture


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the synthetic PostgreSQL playlist fixture")
    parser.add_argument("command", choices=["fixture-preview"])
    parser.add_argument("--output", type=Path, default=Path("artifacts"))
    args = parser.parse_args()
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        parser.exit(2, "DATABASE_URL is required. See README.md.\n")
    try:
        run = run_fixture(dsn, args.output)
    except (psycopg.Error, ValueError, OSError):
        parser.exit(1, "Fixture workflow failed. Check database access, catalog version, and output permissions.\n")
    print(run.preview.model_dump_json(indent=2))
    print(f"Run artifact: {args.output / str(run.run_id)}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
