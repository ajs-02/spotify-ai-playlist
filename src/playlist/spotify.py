"""Read-only Spotify matching downstream of independent recording selection."""
import os
import time
import unicodedata
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .contracts import Contract, Text

Market = Annotated[str, Field(pattern=r"^[A-Z]{2}$")]
ISRC = Annotated[str, Field(pattern=r"^[A-Z]{2}[A-Z0-9]{3}[0-9]{7}$")]


class MatchRecording(Contract):
    recording_id: UUID
    title: Text
    artists: list[Text] = Field(min_length=1)
    duration_ms: int | None = Field(gt=0)
    isrcs: list[ISRC] = Field(default_factory=list, max_length=20)
    identity_source: Text


class TrackObservation(Contract):
    spotify_id: str
    title: str
    artists: list[str]
    duration_ms: int
    isrc: str | None
    playable: bool | None
    available_markets: list[str] | None
    restrictions: dict[str, str]
    linked_from: str | None
    exact: bool


class MatchResult(Contract):
    recording_id: UUID
    market: Market
    status: Literal["confirmed", "ambiguous", "unavailable", "market_dependent", "operational_failure"]
    reason: str
    spotify_uri: str | None = None
    identity_source: str
    checked_at: str
    policy: Literal["isrc-title-artists-duration-v1"] = "isrc-title-artists-duration-v1"
    endpoint: Literal["https://api.spotify.com/v1/search"] = "https://api.spotify.com/v1/search"
    queries: list[str] = Field(default_factory=list)
    observations: list[TrackObservation] = Field(default_factory=list)


class AuthenticationResult(Contract):
    status: Literal["authenticated", "operational_failure"]
    reason: str


class SpotifyFailure(Exception):
    """Only fixed error codes may cross the provider boundary."""


class ProviderModel(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)


class Artist(ProviderModel):
    name: Text


class TrackIdentity(ProviderModel):
    id: Annotated[str, Field(pattern=r"^[A-Za-z0-9]{22}$")]


class ExternalIds(ProviderModel):
    isrc: ISRC | None = None

    @field_validator('isrc', mode='before')
    @classmethod
    def canonical_isrc(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value


class ProviderTrack(TrackIdentity):
    name: Text
    artists: list[Artist] = Field(min_length=1)
    duration_ms: int = Field(gt=0)
    external_ids: ExternalIds = Field(default_factory=ExternalIds)
    is_playable: bool | None = None
    available_markets: list[Market] | None = None
    linked_from: TrackIdentity | None = None
    restrictions: dict[str, str] = Field(default_factory=dict)


class SearchPage(ProviderModel):
    items: list[ProviderTrack]
    next: str | None


class SearchResponse(ProviderModel):
    tracks: SearchPage


class SpotifyClient:
    def __init__(self, client_id: str, client_secret: str, http: httpx.AsyncClient):
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = http
        self._token = ""
        self._expires = 0.0

    async def authenticate(self) -> None:
        if self._token and time.monotonic() < self._expires:
            return
        if not self._client_id or not self._client_secret:
            raise SpotifyFailure("credentials_missing")
        try:
            response = await self._http.post(
                "https://accounts.spotify.com/api/token",
                auth=(self._client_id, self._client_secret),
                data={"grant_type": "client_credentials"},
            )
            if response.status_code != 200:
                raise SpotifyFailure("authentication_failed")
            payload = response.json()
            token, expires = payload["access_token"], payload["expires_in"]
            if not isinstance(token, str) or not token or type(expires) is not int or expires <= 0:
                raise SpotifyFailure("invalid_authentication_response")
            self._token = token
            self._expires = time.monotonic() + max(0, expires - 30)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise SpotifyFailure("authentication_failed") from None

    async def search(self, query: str, market: str) -> list[ProviderTrack]:
        await self.authenticate()
        tracks: list[ProviderTrack] = []
        try:
            for offset in range(0, 1000, 10):
                # Rebuild pagination requests to keep credentials on Spotify's origin.
                for attempt in range(2):
                    response = await self._http.get(
                        "https://api.spotify.com/v1/search",
                        params={"q": query, "type": "track", "market": market, "limit": 10, "offset": offset},
                        headers={"Authorization": f"Bearer {self._token}"},
                    )
                    if response.status_code != 401 or attempt:
                        break
                    self._token = ""
                    await self.authenticate()
                if response.status_code != 200:
                    reason = "rate_limited" if response.status_code == 429 else "search_failed"
                    raise SpotifyFailure(reason)
                page = SearchResponse.model_validate(response.json()).tracks
                tracks.extend(page.items)
                if page.next is None:
                    return tracks
            raise SpotifyFailure("search_limit_reached")
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise SpotifyFailure("invalid_search_response") from None


def _normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def create_server(client: SpotifyClient) -> FastMCP:
    server = FastMCP("playlist-spotify")

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
    async def check_authentication() -> AuthenticationResult:
        """Check server-side Spotify credentials without returning or accepting secrets."""
        try:
            await client.authenticate()
            return AuthenticationResult(status="authenticated", reason="client_credentials")
        except SpotifyFailure as exc:
            return AuthenticationResult(status="operational_failure", reason=str(exc))

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
    async def match_recording(recording: MatchRecording, market: Market) -> MatchResult:
        """Resolve an independently sourced recording. Never selects model candidates or saves playlists."""
        result = MatchResult(recording_id=recording.recording_id, market=market,
                             status="unavailable", reason="no_candidates",
                             identity_source=recording.identity_source,
                             checked_at=datetime.now(timezone.utc).isoformat())
        queries = [f"isrc:{isrc}" for isrc in sorted(set(recording.isrcs))]
        if not queries:
            # Metadata-only candidates can be reviewed, but cannot establish an exact version.
            queries = [f'track:"{recording.title}" artist:"{recording.artists[0]}"']
        observations = []
        attempted_queries = []
        try:
            for query in queries:
                attempted_queries.append(query)
                for track in await client.search(query, market):
                    artists = [a.name for a in track.artists]
                    isrc = track.external_ids.isrc
                    exact = (isrc in recording.isrcs
                             and recording.duration_ms is not None
                             and _normalized(track.name) == _normalized(recording.title)
                             and {_normalized(a) for a in artists} == {_normalized(a) for a in recording.artists}
                             and abs(track.duration_ms - recording.duration_ms) <= 2000)
                    playable = track.is_playable
                    if playable is None and track.available_markets is not None:
                        playable = market in track.available_markets
                    if track.restrictions:
                        playable = False
                    observation = TrackObservation(
                        spotify_id=track.id, title=track.name, artists=artists,
                        duration_ms=track.duration_ms, isrc=isrc,
                        playable=playable,
                        available_markets=track.available_markets, restrictions=track.restrictions,
                        linked_from=track.linked_from.id if track.linked_from else None, exact=exact,
                    )
                    if observation not in observations:
                        observations.append(observation)
        except SpotifyFailure as exc:
            return result.model_copy(update={"status": "operational_failure", "reason": str(exc),
                                             "queries": attempted_queries, "observations": observations})
        exact_matches = [o for o in observations if o.exact]
        confirmed = [o for o in exact_matches if o.playable is True and not o.linked_from]
        status: Literal["confirmed", "ambiguous", "unavailable", "market_dependent"]
        if len(exact_matches) == 1 and len(confirmed) == 1:
            status, reason = "confirmed", "exact_recording"
        elif len(exact_matches) == 1 and exact_matches[0].playable is False and not exact_matches[0].linked_from:
            status, reason = "market_dependent", "exact_recording_unplayable_in_market"
        elif observations:
            status, reason = "ambiguous", "version_or_availability_not_unique"
        else:
            status, reason = "unavailable", "no_candidates_in_market"
        return result.model_copy(update={
            "status": status, "reason": reason,
            "spotify_uri": f"spotify:track:{confirmed[0].spotify_id}" if status == "confirmed" else None,
            "queries": queries, "observations": observations,
        })

    return server


def main() -> None:
    with_client = httpx.AsyncClient(timeout=20, follow_redirects=False)
    create_server(SpotifyClient(os.environ.get("SPOTIFY_CLIENT_ID", ""),
                                os.environ.get("SPOTIFY_CLIENT_SECRET", ""), with_client)).run()


if __name__ == "__main__":
    main()
