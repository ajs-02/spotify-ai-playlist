import argparse
import os
import json
from pathlib import Path
from uuid import uuid4
import psycopg
from .workflow import run_fixture
from .ingestion import BatchInput, ReviewInput, ingest_batch, ingest_review, export_catalog
from .coverage import CoverageInput, CoverageSample, freeze_coverage, measure_coverage


def _export_catalog(dsn: str, output: Path) -> str:
    catalog = export_catalog(dsn)
    output.mkdir(parents=True, exist_ok=True)
    version = str(catalog["catalog_version"])
    artifact = output / f"catalog-{version}.json"
    artifact.write_text(json.dumps(catalog, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Catalog export: {artifact}")
    return version


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare a reviewed catalog or run the playlist fixture")
    parser.add_argument("command", choices=["fixture-preview", "ingest-review", "ingest-batch", "export-catalog",
                                            "freeze-coverage", "measure-coverage"])
    parser.add_argument("--output", type=Path, default=Path("artifacts"))
    parser.add_argument("--input", type=Path, help="Curator-reviewed edition or batch manifest")
    args = parser.parse_args()
    if args.command in {"freeze-coverage", "measure-coverage"}:
        if not args.input:
            parser.error(f"{args.command} requires --input")
        try:
            content = args.input.read_text(encoding="utf-8-sig")
            if args.command == "freeze-coverage":
                pool = CoverageInput.model_validate_json(content)
                sample = freeze_coverage(pool.candidates, args.output / "sample.json")
                print(f"Frozen 500 recordings: {args.output / 'sample.json'} ({sample.sample_id})")
                return 0
            sample = CoverageSample.model_validate_json(content)
            run_output = args.output / f"run-{uuid4()}"
            report = measure_coverage(sample, run_output)
            print(json.dumps(report["summary"], indent=2))
            print(f"Coverage report: {run_output / 'report.json'}")
            return 0 if report["complete"] else 1
        except (ValueError, OSError) as exc:
            parser.exit(1, f"Coverage failed: {exc}\n")
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        parser.exit(2, "DATABASE_URL is required. See README.md.\n")
    if args.command in {"ingest-review", "ingest-batch"} and not args.input:
        parser.error(f"{args.command} requires --input")
    try:
        if args.command == "ingest-batch":
            batch = BatchInput.model_validate_json(args.input.read_text(encoding="utf-8-sig"))
            report = ingest_batch(dsn, batch.reviews, args.output / "sources")
            report["catalog_version"] = _export_catalog(dsn, args.output)
            artifact = args.output / f"batch-{uuid4()}.json"
            artifact.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(json.dumps(report, indent=2))
            print(f"Batch report: {artifact}")
            return 1 if any(r["failures"] or r["rejected"] for r in report["reports"]) else 0
        if args.command == "ingest-review":
            review = ReviewInput.model_validate_json(args.input.read_text(encoding="utf-8-sig"))
            report = ingest_review(dsn, review, args.output / "sources")
            args.output.mkdir(parents=True, exist_ok=True)
            artifact = args.output / f"ingestion-{uuid4()}.json"
            artifact.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(json.dumps(report, indent=2))
            print(f"Ingestion report: {artifact}")
            return 1 if report["failures"] or report["rejected"] else 0
        if args.command == "export-catalog":
            _export_catalog(dsn, args.output)
            return 0
        run = run_fixture(dsn, args.output)
    except (psycopg.Error, ValueError, OSError):
        parser.exit(1, "Workflow failed. Check database access, input/edition validity, and output permissions.\n")
    print(run.preview.model_dump_json(indent=2))
    print(f"Run artifact: {args.output / str(run.run_id)}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
