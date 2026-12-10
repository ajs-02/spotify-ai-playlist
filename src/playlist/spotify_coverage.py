"""Join downstream Spotify observations to the original frozen coverage study."""
import copy
import asyncio
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from mcp import ClientSession
from pydantic import TypeAdapter

from .coverage import CoverageSample, SampleRecording, _digest, _period
from .ingestion import Json, GetJson, ProviderFailure, _cache, _resolve, _retryable, fetch_json
from .spotify import Market, MatchRecording, MatchResult


SPOTIFY_STATES = ('confirmed', 'ambiguous', 'unavailable', 'market_dependent', 'operational_failure')
COMBINED_STATES = ('available', 'operational_failure', 'ambiguous', 'invalid', 'missing',
                   'not_attempted', 'unavailable', 'market_dependent')


def _summary(rows: list[Json]) -> Json:
    summary: Json = {'denominator': len(rows), 'original_denominator': 500}
    for metric, states, success in (
        ('spotify', SPOTIFY_STATES, 'confirmed'),
        ('joint_required_spotify', COMBINED_STATES, 'available'),
        ('joint_all_spotify', COMBINED_STATES, 'available'),
    ):
        counts = Counter(row['states'][metric] for row in rows)
        summary[metric] = {state: counts[state] for state in states}
        summary[metric].update(fraction=counts[success] / len(rows),
                               fraction_of_original=counts[success] / 500)
    return summary


def combine_coverage(sample: CoverageSample, audio: Json,
                     results: list[MatchResult], market: str) -> Json:
    """Add market-specific metrics without replacing audio observations or resampling."""
    sample = CoverageSample.model_validate_json(sample.model_dump_json())
    TypeAdapter(Market).validate_python(market)
    expected = {str(r.recording_id) for r in sample.recordings}
    audio_ids = [row['recording_id'] for row in audio['recordings']]
    result_ids = [str(result.recording_id) for result in results]
    if (audio['sample_id'] != sample.sample_id or len(audio_ids) != 500
            or set(audio_ids) != expected or len(result_ids) != 500
            or set(result_ids) != expected or any(r.market != market for r in results)):
        raise ValueError('Coverage inputs must contain the same frozen 500 IDs and one market')
    report = copy.deepcopy(audio)
    matches = {str(result.recording_id): result for result in results}
    for row in report['recordings']:
        result = matches[row['recording_id']]
        row['spotify'] = result.model_dump(mode='json')
        row['states']['spotify'] = result.status
        for metric in ('joint_required', 'joint_all'):
            states = [row['states'][metric], 'available' if result.status == 'confirmed' else result.status]
            row['states'][metric + '_spotify'] = next(
                (state for state in COMBINED_STATES[1:] if state in states), 'available')
    report['market'] = market
    report['spotify_measured_at'] = datetime.now(timezone.utc).isoformat()
    report['summary'].update(_summary(report['recordings']))
    report['complete'] = audio['complete'] and all(r.status != 'operational_failure' for r in results)
    for name, label in (('genre', lambda c: c.genre), ('period', _period),
                        ('artist', lambda c: c.review.artist)):
        groups: dict[str, list[Json]] = defaultdict(list)
        by_id = {row['recording_id']: row for row in report['recordings']}
        for recording in sample.recordings:
            for value in {label(c) for c in recording.provenance}:
                groups[value].append(by_id[str(recording.recording_id)])
        for key, rows in groups.items():
            report[f'by_{name}'][key].update(_summary(rows))
    return report


async def retry_spotify_coverage(sample: CoverageSample, audio: Json, previous: Json,
                                 output: Path, session: ClientSession, *, delay: float = 1.1) -> Json:
    """Retry only failed MCP calls using their unchanged independent inputs."""
    results = [MatchResult.model_validate(row['spotify']) for row in previous['recordings']]
    combine_coverage(sample, audio, results, previous['market'])
    if previous['sample_id'] != sample.sample_id:
        raise ValueError('Previous report does not match the frozen sample')
    inputs = {row['recording_id']: row for row in previous['recordings']}
    pending = {}
    for result in results:
        row = inputs[str(result.recording_id)]
        if result.status == 'operational_failure' and row.get('spotify_input') is not None:
            identity = MatchRecording.model_validate(row['spotify_input'])
            if identity.recording_id != result.recording_id:
                raise ValueError('Retry input identity mismatch')
            pending[result.recording_id] = identity
    output.mkdir(parents=True, exist_ok=False)
    for index, result in enumerate(results):
        if result.recording_id not in pending:
            continue
        identity = pending[result.recording_id]
        try:
            await asyncio.sleep(delay)
            response = await session.call_tool('match_recording', {
                'recording': identity.model_dump(mode='json'), 'market': result.market})
            if response.isError:
                raise ValueError('MCP tool failed')
            replacement = MatchResult.model_validate(response.structuredContent)
            if replacement.recording_id != result.recording_id or replacement.market != result.market:
                raise ValueError('MCP identity mismatch')
        except Exception:
            replacement = result.model_copy(update={'reason': 'mcp_failure',
                                                     'checked_at': datetime.now(timezone.utc).isoformat()})
        results[index] = replacement
        with (output / 'matches.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(replacement.model_dump_json() + '\n')
    report = combine_coverage(sample, audio, results, previous['market'])
    for row in report['recordings']:
        for key in ('spotify_input', 'spotify_identity_provenance'):
            if key in inputs[row['recording_id']]:
                row[key] = inputs[row['recording_id']][key]
    report['spotify_retry_provenance'] = {
        'previous_report_sha256': _digest(previous),
        'previous_measured_at': previous['spotify_measured_at'],
        'retried_ids': [str(rid) for rid in pending], 'reused_count': 500 - len(pending),
    }
    (output / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


def _identity(recording: SampleRecording, documents: dict[str, Json | None],
              sources: dict[str, Json]) -> tuple[MatchRecording | None, list[Json], str]:
    identities = []
    provenance = []
    for candidate in recording.provenance:
        edition = str(candidate.review.edition_id)
        provenance.append(sources[edition])
        document = documents[edition]
        if document is None:
            continue
        if document.get('id') != edition:
            raise ProviderFailure('release_identity_mismatch')
        try:
            tracks = _resolve(candidate.review, document)
        except ValueError:
            continue
        rid = str(recording.recording_id)
        if rid not in tracks or tracks[rid]['track_title'] != candidate.track_title:
            continue
        raw = [t['recording'] for medium in document['media'] for t in medium['tracks']
               if t['recording']['id'] == rid]
        for track in raw:
            identity = MatchRecording(
                recording_id=recording.recording_id, title=track['title'],
                artists=[a['name'] for a in track['artist-credit']],
                duration_ms=track['length'], isrcs=track.get('isrcs', []),
                identity_source=sources[edition]['url'] + '#sha256=' + sources[edition]['sha256'],
            )
            identities.append(identity)
    if not identities:
        return None, provenance, 'independent_identity_unresolved'
    first = identities[0]
    if any(i.model_dump(exclude={'identity_source'}) != first.model_dump(exclude={'identity_source'})
           for i in identities[1:]):
        return None, provenance, 'independent_identities_conflict'
    return first, provenance, 'resolved'


async def measure_spotify_coverage(sample: CoverageSample, audio: Json, output: Path,
                                   session: ClientSession, market: str, *,
                                   get_json: GetJson | None = None, delay: float = 1.1) -> Json:
    """Measure all frozen IDs through MCP, retaining independent inputs and provider evidence."""
    sample = CoverageSample.model_validate_json(sample.model_dump_json())
    TypeAdapter(Market).validate_python(market)
    expected = {str(r.recording_id) for r in sample.recordings}
    if (audio['sample_id'] != sample.sample_id or len(audio['recordings']) != 500
            or {r['recording_id'] for r in audio['recordings']} != expected):
        raise ValueError('Audio report does not match the frozen sample')
    output.mkdir(parents=True, exist_ok=False)
    (output / 'sample.json').write_text(sample.model_dump_json(indent=2), encoding='utf-8')
    documents: dict[str, Json | None] = {}
    sources: dict[str, Json] = {}
    failures: dict[str, str] = {}
    editions = sorted({str(c.review.edition_id) for r in sample.recordings for c in r.provenance})
    for edition in editions:
        url = f'https://musicbrainz.org/ws/2/release/{edition}?inc=recordings+artist-credits+isrcs&fmt=json'
        for attempt in range(3):
            if get_json is None:
                await asyncio.sleep(max(3.0, delay) * (attempt + 1))
            checked_at = datetime.now(timezone.utc).isoformat()
            try:
                document = (get_json or fetch_json)(url)
                sources[edition] = {'url': url, 'state': 'missing', 'checked_at': checked_at}
                if document is not None:
                    sources[edition].update(_cache(output / 'sources', url, document), state='available')
                    sources[edition].pop('submission_offset', None)
                documents[edition] = document
                break
            except ProviderFailure as exc:
                documents[edition] = None
                reason = str(exc) if _retryable(str(exc)) else 'independent_provider_failure'
                sources[edition] = {'url': url, 'state': 'operational_failure',
                                    'reason': reason, 'checked_at': checked_at, 'attempts': attempt + 1}
                if not _retryable(str(exc)) or attempt == 2:
                    failures[edition] = 'independent_provider_failure'
                    break
    results = []
    inputs: dict[str, Json] = {}
    for recording in sample.recordings:
        rid = str(recording.recording_id)
        identity = None
        provenance = [sources[str(c.review.edition_id)] for c in recording.provenance]
        reason = 'independent_identity_unresolved'
        failure = any(str(c.review.edition_id) in failures for c in recording.provenance)
        try:
            identity, provenance, reason = _identity(recording, documents, sources)
        except ProviderFailure:
            failure, reason = True, 'independent_provider_failure'
        except (ValueError, KeyError, TypeError, AttributeError):
            failure, reason = True, 'invalid_independent_identity'
        if identity is None or failure:
            result = MatchResult(recording_id=recording.recording_id, market=market,
                                 status='operational_failure' if failure else 'ambiguous',
                                 reason='independent_provider_failure' if failure else reason,
                                 identity_source='frozen-sample:' + sample.sample_id,
                                 checked_at=datetime.now(timezone.utc).isoformat())
        else:
            try:
                await asyncio.sleep(delay)
                response = await session.call_tool('match_recording', {
                    'recording': identity.model_dump(mode='json'), 'market': market})
                if response.isError:
                    raise ValueError('MCP tool failed')
                result = MatchResult.model_validate(response.structuredContent)
                if result.recording_id != recording.recording_id or result.market != market:
                    raise ValueError('MCP identity mismatch')
            except Exception:
                # Transport and validation exceptions may contain payloads; persist only a fixed code.
                result = MatchResult(recording_id=recording.recording_id, market=market,
                                     status='operational_failure', reason='mcp_failure',
                                     identity_source=identity.identity_source,
                                     checked_at=datetime.now(timezone.utc).isoformat())
        inputs[rid] = {'spotify_input': identity.model_dump(mode='json') if identity else None,
                       'spotify_identity_provenance': provenance}
        results.append(result)
        with (output / 'matches.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'result': result.model_dump(mode='json'), **inputs[rid]}) + '\n')
    report = combine_coverage(sample, audio, results, market)
    for row in report['recordings']:
        row.update(inputs[row['recording_id']])
    (output / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report
