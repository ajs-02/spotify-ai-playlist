import argparse
import os
import json
from pathlib import Path
import psycopg
from .workflow import run_fixture
from .ingestion import ReviewInput, ingest_review, export_catalog


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare a reviewed catalog or run the playlist fixture")
    parser.add_argument("command", choices=["fixture-preview", "ingest-review", "export-catalog"])
    parser.add_argument("--output", type=Path, default=Path("artifacts"))
    parser.add_argument("--input", type=Path, help="Curator-reviewed edition manifest for ingest-review")
    args = parser.parse_args()
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        parser.exit(2, "DATABASE_URL is required. See README.md.\n")
    if args.command == "ingest-review" and not args.input:
        parser.error("ingest-review requires --input")
    try:
        if args.command == "ingest-review":
            review = ReviewInput.model_validate_json(args.input.read_text(encoding="utf-8"))
            report = ingest_review(dsn, review, args.output / "sources")
            args.output.mkdir(parents=True, exist_ok=True)
            from uuid import uuid4
            artifact = args.output / f"ingestion-{uuid4()}.json"
            artifact.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(json.dumps(report, indent=2))
            print(f"Ingestion report: {artifact}")
            return 1 if report["failures"] or report["rejected"] else 0
        if args.command == "export-catalog":
            catalog = export_catalog(dsn)
            args.output.mkdir(parents=True, exist_ok=True)
            artifact = args.output / f"catalog-{catalog['catalog_version']}.json"
            artifact.write_text(json.dumps(catalog, indent=2, sort_keys=True), encoding="utf-8")
            print(f"Catalog export: {artifact}")
            return 0
        run = run_fixture(dsn, args.output)
    except (psycopg.Error, ValueError, OSError):
        parser.exit(1, "Workflow failed. Check database access, input/edition validity, and output permissions.\n")
    print(run.preview.model_dump_json(indent=2))
    print(f"Run artifact: {args.output / str(run.run_id)}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
