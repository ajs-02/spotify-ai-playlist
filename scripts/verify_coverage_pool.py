"""Verify the committed T4a handoff offline, optionally replaying its source CSV."""
import argparse
import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from playlist.coverage import CoverageInput, CoverageSample, freeze_coverage
from playlist.ingestion import _resolve
from playlist.preparation import _hash, discover_editions, export_candidates, select_reviews


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=Path("data/coverage/t4a"))
    parser.add_argument("--dataset", type=Path)
    args = parser.parse_args()
    root = args.bundle
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    for name, expected in manifest["files"].items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == expected, name
    pool = CoverageInput.model_validate_json((root / "candidates.json").read_text(encoding="utf-8"))
    sample = CoverageSample.model_validate_json((root / "sample.json").read_text(encoding="utf-8"))
    assert sample.sample_id == manifest["sample_id"]
    responses = json.loads(gzip.decompress((root / "musicbrainz-responses.json.gz").read_bytes()))
    by_url = {}
    for entry in responses:
        assert entry["url"].startswith("https://musicbrainz.org/ws/2/release/")
        assert entry["sha256"] == _hash(entry["response"])
        assert entry["url"] not in by_url
        by_url[entry["url"]] = entry["response"]
    for candidate in pool.candidates:
        url = f"https://musicbrainz.org/ws/2/release/{candidate.review.edition_id}?inc=recordings+artist-credits&fmt=json"
        tracks = _resolve(candidate.review, by_url[url])
        assert tracks[str(candidate.recording_id)]["track_title"] == candidate.track_title
    report = json.loads((root / "preparation.json").read_text(encoding="utf-8"))
    assert report["unique_recordings"] == len({c.recording_id for c in pool.candidates}) >= 500
    assert report["candidate_pool_sha256"] == _hash(pool.model_dump(mode="json"))
    with TemporaryDirectory() as temporary:
        output = Path(temporary)
        assert freeze_coverage(pool.candidates, output / "sample.json") == sample
        assert freeze_coverage(list(reversed(pool.candidates)) + pool.candidates,
                               output / "reordered.json") == sample
        if args.dataset:
            assert hashlib.sha256(args.dataset.read_bytes()).hexdigest() == manifest["dataset_sha256"]
            selection = select_reviews(args.dataset, output / "selection.json", limit=120)
            assert selection["selection_id"] == manifest["selection_id"]
            def offline(url):
                assert url in by_url, f"Unrecorded request: {url}"
                return by_url[url]
            discovery = discover_editions(selection, output / "discovery", get_json=offline)
            decisions = json.loads((root / "decisions.json").read_text(encoding="utf-8"))
            replay = export_candidates(selection, discovery, decisions, output / "pool")
            assert replay == report
            replay_pool = CoverageInput.model_validate_json((output / "pool/candidates.json").read_text(encoding="utf-8"))
            assert replay_pool == pool
    print(json.dumps({"unique_candidates": report["unique_recordings"], "sample_size": len(sample.recordings),
                      "sample_id": sample.sample_id, "source_replay": args.dataset is not None,
                      "sample_artists": len({p.review.artist for r in sample.recordings for p in r.provenance}),
                      "sample_genres": dict(Counter(r.provenance[0].genre for r in sample.recordings)),
                      "sample_decades": dict(Counter(str(int(r.provenance[0].review.edition_date[:4]) // 10 * 10)
                                                    for r in sample.recordings))}, indent=2))


if __name__ == "__main__":
    main()
