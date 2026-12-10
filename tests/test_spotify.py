import asyncio

import httpx
import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from playlist.spotify import SpotifyClient, create_server


RECORDING = {
    "recording_id": "00000000-0000-4000-8000-000000000001",
    "title": "Test Song", "artists": ["Test Artist"], "duration_ms": 240000,
    "isrcs": ["USAAA1200001"],
    "identity_source": "https://musicbrainz.org/recording/00000000-0000-4000-8000-000000000001",
}
TRACK = {
    "id": "A" * 22, "name": "Test Song", "artists": [{"name": "Test Artist"}],
    "duration_ms": 240000, "external_ids": {"isrc": "USAAA1200001"},
    "is_playable": True, "available_markets": ["US"],
}


def call_match(items, recording=None, provider=None, market="US"):
    async def run():
        def handler(request):
            if provider:
                return provider(request)
            if request.url.host == "accounts.spotify.com":
                assert request.method == "POST"
                return httpx.Response(200, json={"access_token": "secret-token", "expires_in": 3600})
            assert request.headers["Authorization"] == "Bearer secret-token"
            assert request.url.params["market"] == "US"
            return httpx.Response(200, json={"tracks": {"items": items, "next": None}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            server = create_server(SpotifyClient("client", "secret", http))
            async with create_connected_server_and_client_session(server) as session:
                listed = await session.list_tools()
                assert "match_recording" in {t.name for t in listed.tools}
                result = await session.call_tool("match_recording", {
                    "recording": recording or RECORDING, "market": market,
                })
                assert not result.isError
                return result.structuredContent
    return asyncio.run(run())


def test_mcp_confirms_exact_independent_recording_and_retains_provenance():
    result = call_match([TRACK])
    assert result["status"] == "confirmed"
    assert result["recording_id"] == RECORDING["recording_id"]
    assert result["spotify_uri"] == "spotify:track:" + "A" * 22
    assert result["market"] == "US"
    assert result["identity_source"] == RECORDING["identity_source"]
    assert result["observations"][0]["isrc"] == "USAAA1200001"
    assert result["queries"] == ["isrc:USAAA1200001"]
    assert "secret" not in str(result)


@pytest.mark.parametrize("items,recording,status", [
    ([], RECORDING, "unavailable"),
    ([{**TRACK, "name": "Test Song - Live"}], RECORDING, "ambiguous"),
    ([{**TRACK, "name": "Test Song - Remix"}], RECORDING, "ambiguous"),
    ([{**TRACK, "duration_ms": 280000}], RECORDING, "ambiguous"),
    ([{**TRACK, "artists": [{"name": "Cover Artist"}]}], RECORDING, "ambiguous"),
    ([{**TRACK, "external_ids": {"isrc": "USAAA1200002"}}], RECORDING, "ambiguous"),
    ([TRACK], {**RECORDING, "isrcs": []}, "ambiguous"),
    ([TRACK], {**RECORDING, "duration_ms": None}, "ambiguous"),
    ([{**TRACK, "is_playable": False}], RECORDING, "market_dependent"),
    ([{**TRACK, "is_playable": None, "available_markets": []}], RECORDING, "market_dependent"),
    ([{**TRACK, "linked_from": {"id": "B" * 22}}], RECORDING, "ambiguous"),
    ([TRACK, {**TRACK, "id": "B" * 22}], RECORDING, "ambiguous"),
])
def test_mcp_preserves_uncertain_versions_and_market_outcomes(items, recording, status):
    result = call_match(items, recording)
    assert result["status"] == status
    assert result["spotify_uri"] is None


def test_duplicate_search_hits_count_as_one_spotify_identity():
    result = call_match([TRACK, TRACK])
    assert result["status"] == "confirmed"
    assert len(result["observations"]) == 1


def test_spotify_lowercase_isrc_is_compared_in_canonical_form():
    result = call_match([{**TRACK, 'external_ids': {'isrc': 'usaaa1200001'}}])
    assert result['status'] == 'confirmed'
    assert result['observations'][0]['isrc'] == 'USAAA1200001'


@pytest.mark.parametrize("payload", [
    {"tracks": {"items": [None], "next": None}},
    {"tracks": {"items": [{**TRACK, "duration_ms": "secret-token"}], "next": None}},
    {"tracks": {"items": [{**TRACK, "id": "bad-id"}], "next": None}},
    {"tracks": {"items": [], "next": 7}},
    {"tracks": {}},
])
def test_malformed_provider_data_is_operational_failure(payload, caplog):
    def provider(request):
        if request.url.host == "accounts.spotify.com":
            return httpx.Response(200, json={"access_token": "secret-token", "expires_in": 3600})
        return httpx.Response(200, json=payload)
    result = call_match([], provider=provider)
    assert result["status"] == "operational_failure"
    assert result["spotify_uri"] is None
    assert "secret-token" not in str(result) + caplog.text


def test_paginated_search_does_not_confirm_before_all_candidates_are_checked():
    def provider(request):
        if request.url.host == "accounts.spotify.com":
            return httpx.Response(200, json={"access_token": "secret-token", "expires_in": 3600})
        if request.url.params.get("offset", "0") == "0":
            return httpx.Response(200, json={"tracks": {"items": [TRACK],
                "next": "https://api.spotify.com/v1/search?offset=10"}})
        return httpx.Response(200, json={"tracks": {"items": [{**TRACK, "id": "B" * 22}], "next": None}})
    result = call_match([], provider=provider)
    assert result["status"] == "ambiguous"
    assert len(result["observations"]) == 2


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_search_outages_are_safe_operational_failures(status, caplog):
    def provider(request):
        if request.url.host == "accounts.spotify.com":
            return httpx.Response(200, json={"access_token": "secret-token", "expires_in": 3600})
        return httpx.Response(status, text="secret-token secret-client")
    result = call_match([], provider=provider)
    assert result["status"] == "operational_failure"
    assert "secret-token" not in str(result) + caplog.text
    assert "secret-client" not in str(result) + caplog.text


def test_authentication_tool_never_exposes_credentials(caplog):
    async def run():
        def handler(request):
            return httpx.Response(401, text="secret-client secret-token")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            server = create_server(SpotifyClient("client", "secret-client", http))
            async with create_connected_server_and_client_session(server) as session:
                result = await session.call_tool("check_authentication", {})
                assert not result.isError
                assert result.structuredContent["status"] == "operational_failure"
                assert "secret-client" not in result.model_dump_json() + caplog.text
                assert "secret-token" not in result.model_dump_json() + caplog.text
    asyncio.run(run())


def test_expired_token_refreshes_once_and_matching_recovers():
    attempts = 0
    def provider(request):
        nonlocal attempts
        if request.url.host == "accounts.spotify.com":
            return httpx.Response(200, json={"access_token": "secret-token", "expires_in": 3600})
        attempts += 1
        if attempts == 1:
            return httpx.Response(401)
        return httpx.Response(200, json={"tracks": {"items": [TRACK], "next": None}})
    assert call_match([], provider=provider)["status"] == "confirmed"


@pytest.mark.parametrize("arguments", [
    {"recording": {**RECORDING, "recording_id": "not-a-uuid"}, "market": "US"},
    {"recording": RECORDING, "market": "usa"},
    {"recording": {**RECORDING, "isrcs": ["bogus"]}, "market": "US"},
    {"recording": {**RECORDING, "spotify_uri": "spotify:track:" + "A" * 22}, "market": "US"},
])
def test_mcp_rejects_invalid_independent_inputs_without_provider_access(arguments):
    async def run():
        def handler(request):
            pytest.fail("Invalid inputs must not reach the provider")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            async with create_connected_server_and_client_session(
                create_server(SpotifyClient("client", "secret", http))
            ) as session:
                assert (await session.call_tool("match_recording", arguments)).isError
    asyncio.run(run())
