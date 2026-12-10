"""Audit the joined study against its original denominator and saved source bytes."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import tarfile

from playlist.coverage import CoverageSample, _digest
from playlist.spotify import MatchRecording, MatchResult
from playlist.spotify_coverage import combine_coverage


def read_json(path):
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rt', encoding='utf-8') as stream:
        return json.load(stream)


def verify(args):
    sample = CoverageSample.model_validate(read_json(args.sample))
    audio, report = read_json(args.audio), read_json(args.report)
    matches = [MatchResult.model_validate(row['spotify']) for row in report['recordings']]
    rebuilt = combine_coverage(sample, audio, matches, report['market'])
    for key in ('sample_id', 'summary', 'by_genre', 'by_period', 'by_artist', 'complete'):
        assert report[key] == rebuilt[key], f'Mismatched report field: {key}'
    originals = {row['recording_id']: row for row in rebuilt['recordings']}
    sources = {}
    with tarfile.open(args.sources) as archive:
        for member in archive.getmembers():
            if member.isfile():
                stream = archive.extractfile(member)
                payload = gzip.decompress(stream.read())
                digest = hashlib.sha256(payload).hexdigest()
                assert Path(member.name).name == digest + '.json.gz', 'Source hash mismatch'
                sources[digest] = json.loads(payload)
    for row in report['recordings']:
        for key, value in originals[row['recording_id']].items():
            assert row[key] == value, f'Changed original row field: {key}'
        for source in row['spotify_identity_provenance']:
            if source['state'] == 'available':
                assert source['sha256'] in sources, 'Missing source response'
        if row['spotify_input'] is None:
            assert row['spotify']['status'] in ('ambiguous', 'operational_failure')
            continue
        identity = MatchRecording.model_validate(row['spotify_input'])
        assert str(identity.recording_id) == row['recording_id']
        digest = identity.identity_source.split('#sha256=')[1]
        document = sources[digest]
        candidates = [track['recording'] for medium in document['media'] for track in medium['tracks']
                      if track['recording']['id'] == row['recording_id']]
        assert any(identity.title == track['title'] and identity.duration_ms == track['length']
                   and identity.artists == [artist['name'] for artist in track['artist-credit']]
                   and identity.isrcs == track.get('isrcs', []) for track in candidates), 'Identity evidence mismatch'
        if row['spotify']['reason'] != 'independent_provider_failure':
            assert row['spotify']['identity_source'] == identity.identity_source
    if 'spotify_retry_provenance' in report:
        assert args.initial_report is not None, 'Initial report is required to audit retries'
        initial = read_json(args.initial_report)
        provenance = report['spotify_retry_provenance']
        assert _digest(initial) == provenance['previous_report_sha256'], 'Initial report hash mismatch'
        retried = set(provenance['retried_ids'])
        assert provenance['reused_count'] == 500 - len(retried)
        prior = {row['recording_id']: row for row in initial['recordings']}
        for row in report['recordings']:
            if row['recording_id'] not in retried:
                assert row == prior[row['recording_id']], 'A completed observation changed'
            else:
                old = prior[row['recording_id']]
                assert old['spotify']['status'] == 'operational_failure'
                assert row['spotify_input'] == old['spotify_input'], 'Retry input changed'
    print(f"Verified 500 unchanged IDs, all joins and breakdowns, and {len(sources)} source hashes.")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sample', type=Path, required=True)
    parser.add_argument('--audio', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--sources', type=Path, required=True)
    parser.add_argument('--initial-report', type=Path)
    verify(parser.parse_args())
