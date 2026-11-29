from uuid import UUID
from .contracts import Catalog, Evidence, Recording


def fixture_catalog() -> Catalog:
    release = UUID("00000000-0000-4000-8000-000000000100")
    recordings = [Recording(
        recording_id=UUID(f"00000000-0000-4000-8000-{i:012d}"),
        title=f"Fixture recording {i}", artist="Synthetic fixture artist",
        release_ids=[release], duration_seconds=300, bpm=100, key="C", scale="major",
        provenance="Synthetic test data; not verified live provider data",
    ) for i in range(1, 7)]
    return Catalog(catalog_version="fixture-v1", index_version="fixture-v1",
        recordings=recordings, evidence=[Evidence(
            evidence_id="fixture-review", release_id=release,
            recording_ids=[r.recording_id for r in recordings], scope="album",
            passage="Synthetic review describes a steady instrumental listening session.",
            source="fixture://review/1", review_year=2022,
        )])
