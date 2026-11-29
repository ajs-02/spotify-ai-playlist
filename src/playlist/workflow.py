import hashlib
from pathlib import Path
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4
import psycopg
from .contracts import Catalog, Candidate, Intent, Preview, Ranking, Run
from .fixtures import fixture_catalog


def load_catalog(dsn: str, catalog: Catalog) -> Catalog:
    """Insert an immutable fixture snapshot and read it back in one transaction."""
    payload = catalog.model_dump_json()
    digest = hashlib.sha256(payload.encode()).hexdigest()
    with psycopg.connect(dsn, connect_timeout=5) as connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS fixture_catalogs (
            version text PRIMARY KEY, digest text NOT NULL, payload jsonb NOT NULL
        )""")
        connection.execute(
            "INSERT INTO fixture_catalogs VALUES (%s, %s, %s::jsonb) ON CONFLICT DO NOTHING",
            (catalog.catalog_version, digest, payload),
        )
        row = connection.execute(
            "SELECT digest, payload FROM fixture_catalogs WHERE version = %s",
            (catalog.catalog_version,),
        ).fetchone()
        if row is None or row[0] != digest:
            raise ValueError("Catalog version already contains different data")
        return Catalog.model_validate(row[1])


def run_fixture(dsn: str, output: Path) -> Run:
    started = perf_counter()
    catalog = load_catalog(dsn, fixture_catalog())
    intent = Intent(prompt="A steady 30-minute instrumental fixture session",
        interpretation="Play six synthetic recordings at a steady tempo for 30 minutes.",
        constraints=[], preferences=["steady instrumental"],
        supporting_wording=["steady", "30-minute"], target_seconds=1800)
    candidates = [Candidate(recording_id=r.recording_id, evidence_ids=["fixture-review"])
                  for r in catalog.recordings]
    rankings = [Ranking(recording_id=c.recording_id, evidence_ids=c.evidence_ids,
                        score=1, reason="Controlled fixture ranking") for c in candidates]
    ids = [r.recording_id for r in sorted(rankings, key=lambda r: (-r.score, str(r.recording_id)))]
    run = Run(run_id=uuid4(), created_at=datetime.now(timezone.utc).isoformat(),
        app_version="0.1.0", model_version="fixture-ranker-v1",
        catalog_version=catalog.catalog_version, index_version=catalog.index_version,
        elapsed_seconds=perf_counter()-started, catalog=catalog, intent=intent,
        candidates=candidates, rankings=rankings,
        preview=Preview(recording_ids=ids, duration_seconds=sum(r.duration_seconds for r in catalog.recordings),
                        duration_status="within_target", interpretation=intent.interpretation,
                        notice="Synthetic fixture only; these recordings cannot be saved to Spotify."))
    output.mkdir(parents=True, exist_ok=True)
    with (output / f"{run.run_id}.json").open("x", encoding="utf-8") as artifact:
        artifact.write(run.model_dump_json(indent=2))
    return run
