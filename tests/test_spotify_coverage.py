import copy
import asyncio
import json

import httpx
from mcp.shared.memory import create_connected_server_and_client_session

import pytest

from playlist.coverage import freeze_coverage, measure_coverage
from playlist.spotify import MatchResult
from playlist.spotify import SpotifyClient, create_server
from playlist.spotify_coverage import combine_coverage
from test_coverage import candidate, provider


def study(tmp_path):
    sample = freeze_coverage([candidate(i) for i in range(500)], tmp_path / 'sample.json')
    audio = measure_coverage(sample, tmp_path / 'audio', get_json=provider)
    results = [MatchResult(recording_id=r.recording_id, market='US', status='confirmed',
                           reason='exact_recording', spotify_uri='spotify:track:' + 'A' * 22,
                           identity_source='test:identity', checked_at='2026-12-08T00:00:00Z')
               for r in sample.recordings]
    return sample, audio, results


def test_report_joins_by_id_preserves_original_counts_and_market_outcomes(tmp_path):
    sample, audio, results = study(tmp_path)
    for index, status in enumerate(['ambiguous', 'unavailable', 'market_dependent', 'operational_failure']):
        results[index] = results[index].model_copy(update={'status': status, 'spotify_uri': None})
    audio['recordings'][4]['states']['joint_required'] = 'missing'
    audio['recordings'][4]['states']['joint_all'] = 'missing'
    original = copy.deepcopy(audio)
    report = combine_coverage(sample, audio, list(reversed(results)), 'US')
    assert audio == original
    assert report['sample_id'] == sample.sample_id
    assert report['summary']['denominator'] == 500
    assert report['summary']['spotify']['confirmed'] == 496
    assert report['summary']['spotify']['market_dependent'] == 1
    assert report['summary']['spotify']['fraction_of_original'] == .992
    assert report['summary']['joint_required_spotify']['available'] == 495
    assert report['summary']['joint_all_spotify']['fraction_of_original'] == .99
    assert report['recordings'][0]['spotify'] == results[0].model_dump(mode='json')
    assert report['recordings'][4]['states']['joint_required_spotify'] == 'missing'
    assert report['by_genre']['electronic']['denominator'] == 250
    assert report['complete'] is False


@pytest.mark.parametrize('damage', ['missing_result', 'duplicate_result', 'wrong_market',
                                  'missing_audio', 'duplicate_audio', 'wrong_sample', 'tampered_sample'])
def test_report_rejects_incompatible_studies(tmp_path, damage):
    sample, audio, results = study(tmp_path)
    if damage == 'missing_result':
        results.pop()
    elif damage == 'duplicate_result':
        results[-1] = results[0]
    elif damage == 'wrong_market':
        results[0] = results[0].model_copy(update={'market': 'GB'})
    elif damage == 'missing_audio':
        audio['recordings'].pop()
    elif damage == 'duplicate_audio':
        audio['recordings'][-1] = audio['recordings'][0]
    elif damage == 'wrong_sample':
        audio['sample_id'] = 'different'
    else:
        sample = sample.model_copy(update={'sample_id': 'different'})
    with pytest.raises(ValueError):
        combine_coverage(sample, audio, results, 'US')


def test_batch_calls_mcp_for_every_frozen_id_and_exports_provenance(tmp_path):
    from playlist.spotify_coverage import measure_spotify_coverage
    sample, audio, _ = study(tmp_path)
    def musicbrainz(url):
        document = provider(url)
        track = document['media'][0]['tracks'][0]
        track['recording'].update(length=200000, isrcs=['USAAA1200001'],
                                  **{'artist-credit': document['artist-credit']})
        if track['recording']['id'] == str(candidate(0).recording_id):
            track['recording']['length'] = None
        return document
    queries = []
    def spotify(request):
        if request.url.host == 'accounts.spotify.com':
            return httpx.Response(200, json={'access_token': 'secret-token', 'expires_in': 3600})
        queries.append(request.url.params['q'])
        return httpx.Response(200, json={'tracks': {'items': [], 'next': None}})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(spotify)) as http:
            async with create_connected_server_and_client_session(create_server(SpotifyClient('id', 'secret', http))) as session:
                return await measure_spotify_coverage(sample, audio, tmp_path / 'spotify', session,
                                                       'US', get_json=musicbrainz, delay=0)
    report = asyncio.run(run())
    assert len(queries) == 500
    assert report['summary']['spotify']['unavailable'] == 500
    assert report['summary']['joint_all_spotify']['available'] == 0
    assert report['complete'] is True
    saved = json.loads((tmp_path / 'spotify' / 'report.json').read_text())
    assert saved == report
    row = saved['recordings'][0]
    assert row['spotify_input']['recording_id'] == row['recording_id']
    assert row['spotify_input']['isrcs'] == ['USAAA1200001']
    assert row['spotify_identity_provenance'][0]['sha256']
    assert next(r for r in saved['recordings'] if r['recording_id'] == str(candidate(0).recording_id))['spotify_input']['duration_ms'] is None
    assert 'secret-token' not in json.dumps(saved)


def test_batch_preserves_identity_failures_without_claiming_spotify_absence(tmp_path):
    from playlist.spotify_coverage import measure_spotify_coverage
    from playlist.ingestion import ProviderFailure
    sample, audio, _ = study(tmp_path)
    calls = []
    def broken(url):
        calls.append(url)
        raise ProviderFailure('http_503')
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: pytest.fail('No Spotify input'))) as http:
            async with create_connected_server_and_client_session(create_server(SpotifyClient('id', 'secret', http))) as session:
                return await measure_spotify_coverage(sample, audio, tmp_path / 'spotify', session,
                                                       'US', get_json=broken, delay=0)
    report = asyncio.run(run())
    assert len(calls) == 1500
    assert report['summary']['spotify']['operational_failure'] == 500
    assert report['summary']['spotify']['unavailable'] == 0
    assert report['complete'] is False
    assert len(report['recordings'][0]['spotify_identity_provenance']) == 1
    assert report['recordings'][0]['spotify_identity_provenance'][0]['reason'] == 'http_503'


def test_batch_rejects_mismatched_audio_before_requests_or_output(tmp_path):
    from playlist.spotify_coverage import measure_spotify_coverage
    sample, audio, _ = study(tmp_path)
    audio['sample_id'] = 'wrong-study'
    async def run():
        await measure_spotify_coverage(sample, audio, tmp_path / 'spotify', None, 'US',
                                       get_json=lambda url: pytest.fail('Preflight must be offline'), delay=0)
    with pytest.raises(ValueError, match='frozen sample'):
        asyncio.run(run())
    assert not (tmp_path / 'spotify').exists()


@pytest.mark.parametrize('kind,status', [('wrong_id', 'operational_failure'),
                                        ('malformed', 'operational_failure'),
                                        ('different_edition', 'ambiguous'), ('missing', 'ambiguous')])
def test_batch_retains_unusable_independent_evidence(tmp_path, kind, status):
    from playlist.spotify_coverage import measure_spotify_coverage
    sample, audio, _ = study(tmp_path)
    def source(url):
        document = provider(url)
        if kind == 'missing':
            return None
        if kind == 'wrong_id':
            document['id'] = '00000000-0000-0000-0000-000000000000'
        elif kind == 'malformed':
            document['media'] = None
        else:
            document['title'] += ' Live'
        return document
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: pytest.fail('Invalid input reached Spotify'))) as http:
            async with create_connected_server_and_client_session(create_server(SpotifyClient('id', 'secret', http))) as session:
                return await measure_spotify_coverage(sample, audio, tmp_path / 'spotify', session,
                                                       'US', get_json=source, delay=0)
    report = asyncio.run(run())
    assert report['summary']['spotify'][status] == 500
    assert report['summary']['spotify']['unavailable'] == 0
    assert report['complete'] is (status != 'operational_failure')
    assert len(report['recordings'][0]['spotify_identity_provenance']) == 1


def test_retry_only_failed_mcp_results_preserves_completed_observations(tmp_path):
    from playlist.spotify_coverage import retry_spotify_coverage
    from test_spotify import RECORDING
    sample, audio, results = study(tmp_path)
    results[0] = results[0].model_copy(update={'status': 'operational_failure', 'spotify_uri': None})
    previous = combine_coverage(sample, audio, results, 'US')
    previous['recordings'][0]['spotify_input'] = {**RECORDING, 'recording_id': str(results[0].recording_id)}
    previous['recordings'][0]['spotify_identity_provenance'] = []
    queries = []
    def provider_response(request):
        if request.url.host == 'accounts.spotify.com':
            return httpx.Response(200, json={'access_token': 'token', 'expires_in': 3600})
        queries.append(request.url.params['q'])
        return httpx.Response(200, json={'tracks': {'items': [], 'next': None}})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(provider_response)) as http:
            async with create_connected_server_and_client_session(create_server(SpotifyClient('id', 'secret', http))) as session:
                return await retry_spotify_coverage(sample, audio, previous, tmp_path / 'retry', session, delay=0)
    report = asyncio.run(run())
    assert queries == ['isrc:USAAA1200001']
    assert report['summary']['spotify']['unavailable'] == 1
    assert report['summary']['spotify']['confirmed'] == 499
    assert report['summary']['denominator'] == 500
    assert report['complete'] is True
    assert report['recordings'][1:] == previous['recordings'][1:]
    assert previous['recordings'][0]['spotify']['status'] == 'operational_failure'
    assert report['spotify_retry_provenance']['retried_ids'] == [str(results[0].recording_id)]
