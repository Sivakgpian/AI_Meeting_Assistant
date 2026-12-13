"""HTTP client for a self-hosted Attendee server (github.com/attendee-labs/attendee, pinned
v1.113.0). Endpoints and payloads follow docs.attendee.dev/api-reference and the server source:

    POST   /api/v1/bots                         create (201, Bot)
    GET    /api/v1/bots/{id}                    Bot {id, meeting_url, state, events, ...}
    DELETE /api/v1/bots/{id}                    delete a scheduled bot
    POST   /api/v1/bots/{id}/leave              ask the bot to leave (200, Bot)
    GET    /api/v1/bots/{id}/recording          {url (short-lived), start_timestamp_ms}; 404 none
    GET    /api/v1/bots/{id}/participants       cursor-paginated {next, results: [...]}
    GET    /api/v1/bots/{id}/participant_events cursor-paginated {next, results: [...]}
    POST   /api/v1/bots/{id}/delete_data        remove recordings/transcripts at Attendee

Authentication is `Authorization: Token <api key>`. The API key is never logged and never sent
to the recording URL (a presigned storage URL that needs no credentials).

Tests inject an `httpx.MockTransport` through `set_transport_factory`; the product always uses
the real network transport.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from types import TracebackType
from typing import Any
from urllib.parse import parse_qs, urlsplit, urlunsplit

import httpx

from meetmind.core.errors import MeetMindError, ValidationError
from meetmind.core.logging import get_logger
from meetmind.core.settings import Settings, get_settings

log = get_logger(__name__)

MAX_PAGES = 200

TransportFactory = Callable[[], httpx.AsyncBaseTransport | None]
_transport_factory: TransportFactory = lambda: None  # noqa: E731


def set_transport_factory(factory: TransportFactory | None) -> None:
    """Route every Attendee request (API and recording download) through another transport.
    Used by tests to stand in for the Attendee server; None restores the network transport."""
    global _transport_factory
    _transport_factory = factory or (lambda: None)


class AttendeeError(MeetMindError):
    """The Attendee server rejected a request or could not be reached."""

    status_code = 502
    code = "attendee_error"


class AttendeeUnavailableError(AttendeeError):
    code = "attendee_unavailable"


class AttendeeRejectedError(AttendeeError):
    """4xx from Attendee: the request itself is wrong (bad URL, invalid state)."""

    status_code = 422
    code = "attendee_rejected"


def configuration_problem(settings: Settings | None = None) -> str | None:
    """Why bot capture cannot be used, or None when it is configured."""
    s = settings or get_settings()
    if not s.attendee_url:
        return "MM_ATTENDEE_URL is not set: run Attendee (infra/attendee) and point MeetMind at it"
    if not s.attendee_url.startswith(("http://", "https://")):
        return "MM_ATTENDEE_URL must start with http:// or https://"
    if not s.attendee_api_key:
        return "MM_ATTENDEE_API_KEY is not set: create an API key in the Attendee dashboard"
    return None


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:300] or f"HTTP {response.status_code}"
    if isinstance(body, dict):
        if isinstance(body.get("error"), str):
            return body["error"]
        if isinstance(body.get("detail"), str):
            return body["detail"]
        parts: list[str] = []
        for key, value in body.items():
            if isinstance(value, list):
                parts.append(f"{key}: {'; '.join(str(v) for v in value)}")
            else:
                parts.append(f"{key}: {value}")
        if parts:
            return " | ".join(parts)[:500]
    return str(body)[:300]


class AttendeeClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout_s: float = 30.0,
        download_base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.download_base_url = download_base_url.rstrip("/") if download_base_url else None
        self._timeout = timeout_s
        self._transport = transport
        self._api = httpx.AsyncClient(
            base_url=f"{self.base_url}/api/v1",
            headers={
                "Authorization": f"Token {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "MeetMind/attendee-client",
            },
            timeout=timeout_s,
            transport=transport,
        )

    async def __aenter__(self) -> AttendeeClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._api.aclose()

    async def _request(
        self, method: str, path: str, *, json: Any = None, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        try:
            response = await self._api.request(method, path, json=json, params=params)
        except httpx.TimeoutException as exc:
            raise AttendeeUnavailableError(
                f"Attendee did not answer within {self._timeout:.0f}s ({method} {path})"
            ) from exc
        except httpx.TransportError as exc:
            raise AttendeeUnavailableError(
                f"Attendee is unreachable at {self.base_url}: {type(exc).__name__}"
            ) from exc
        if response.status_code == 401 or response.status_code == 403:
            raise AttendeeError("Attendee rejected the API key (check MM_ATTENDEE_API_KEY)")
        if response.status_code >= 500:
            raise AttendeeUnavailableError(
                f"Attendee error {response.status_code} on {method} {path}: "
                f"{_error_message(response)}"
            )
        return response

    def _json(self, response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            raise AttendeeError("Attendee returned a non-JSON response") from exc
        if not isinstance(data, dict):
            raise AttendeeError("Attendee returned an unexpected response shape")
        return data

    async def create_bot(
        self,
        *,
        meeting_url: str,
        bot_name: str,
        join_at: datetime | None = None,
        metadata: dict[str, str] | None = None,
        deduplication_key: str | None = None,
        webhook_url: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "meeting_url": meeting_url,
            "bot_name": bot_name,
            # Audio only; MeetMind transcribes locally, so Attendee's transcription is off.
            # Speech start/stop events feed speaker naming hints.
            "recording_settings": {
                "format": "mp3",
                "record_participant_speech_start_stop_events": True,
            },
            "transcription_settings": {"enabled": False},
        }
        if join_at is not None:
            body["join_at"] = join_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
        if metadata:
            body["metadata"] = metadata  # Attendee requires string values
        if deduplication_key:
            body["deduplication_key"] = deduplication_key
        if webhook_url:
            body["webhooks"] = [
                {
                    "url": webhook_url,
                    "triggers": [
                        "bot.state_change",
                        "participant_events.join_leave",
                        "participant_events.speech_start_stop",
                    ],
                }
            ]
        response = await self._request("POST", "/bots", json=body)
        if response.status_code >= 400:
            raise AttendeeRejectedError(f"Attendee refused the bot: {_error_message(response)}")
        return self._json(response)

    async def get_bot(self, bot_id: str) -> dict[str, Any]:
        response = await self._request("GET", f"/bots/{bot_id}")
        if response.status_code == 404:
            raise AttendeeRejectedError(f"Attendee has no bot {bot_id}")
        if response.status_code >= 400:
            raise AttendeeRejectedError(_error_message(response))
        return self._json(response)

    async def leave(self, bot_id: str) -> dict[str, Any]:
        response = await self._request("POST", f"/bots/{bot_id}/leave")
        if response.status_code >= 400:
            raise AttendeeRejectedError(
                f"Attendee could not make the bot leave: {_error_message(response)}"
            )
        return self._json(response)

    async def delete_bot(self, bot_id: str) -> None:
        """Delete a bot that has not launched yet (scheduled)."""
        response = await self._request("DELETE", f"/bots/{bot_id}")
        if response.status_code >= 400 and response.status_code != 404:
            raise AttendeeRejectedError(
                f"Attendee could not delete the bot: {_error_message(response)}"
            )

    async def delete_data(self, bot_id: str) -> dict[str, Any]:
        response = await self._request("POST", f"/bots/{bot_id}/delete_data")
        if response.status_code >= 400:
            raise AttendeeRejectedError(
                f"Attendee could not delete the bot data: {_error_message(response)}"
            )
        return self._json(response)

    async def get_recording(self, bot_id: str) -> dict[str, Any] | None:
        """{url, start_timestamp_ms} once the recording file exists; None while there is none."""
        response = await self._request("GET", f"/bots/{bot_id}/recording")
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise AttendeeRejectedError(_error_message(response))
        data = self._json(response)
        return data if data.get("url") else None

    async def _paginate(self, path: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        params: dict[str, Any] | None = None
        for _ in range(MAX_PAGES):
            response = await self._request("GET", path, params=params)
            if response.status_code >= 400:
                raise AttendeeRejectedError(_error_message(response))
            try:
                data = response.json()
            except ValueError as exc:
                raise AttendeeError("Attendee returned a non-JSON response") from exc
            if isinstance(data, list):  # unpaginated deployments
                results.extend(item for item in data if isinstance(item, dict))
                return results
            page = data.get("results") if isinstance(data, dict) else None
            if isinstance(page, list):
                results.extend(item for item in page if isinstance(item, dict))
            nxt = data.get("next") if isinstance(data, dict) else None
            if not nxt:
                return results
            # Follow the cursor against our own base URL (Attendee builds `next` from the
            # Host header it saw, which may not be reachable from here).
            cursor = parse_qs(urlsplit(str(nxt)).query).get("cursor", [None])[0]
            if not cursor:
                return results
            params = {"cursor": cursor}
        log.warning("attendee.pagination_truncated", path=path, pages=MAX_PAGES)
        return results

    async def list_participants(self, bot_id: str) -> list[dict[str, Any]]:
        return await self._paginate(f"/bots/{bot_id}/participants")

    async def list_participant_events(self, bot_id: str) -> list[dict[str, Any]]:
        return await self._paginate(f"/bots/{bot_id}/participant_events")

    def _download_target(self, url: str) -> tuple[str, dict[str, str]]:
        """Optionally reach the storage host through another base URL while keeping the Host
        header the URL was signed for (S3 SigV4 signs the Host header, not the socket)."""
        if not self.download_base_url:
            return url, {}
        original = urlsplit(url)
        base = urlsplit(self.download_base_url)
        rewritten = urlunsplit(
            (base.scheme, base.netloc, original.path, original.query, original.fragment)
        )
        return rewritten, {"Host": original.netloc}

    async def stream_recording(self, url: str, *, max_bytes: int) -> AsyncIterator[bytes]:
        """Yield the recording bytes (no API key is sent to the storage URL)."""
        target, headers = self._download_target(url)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout, read=300.0),
            transport=self._transport,
            follow_redirects=True,
        ) as client:
            try:
                async with client.stream("GET", target, headers=headers) as response:
                    if response.status_code >= 400:
                        raise AttendeeError(
                            f"Recording download failed with HTTP {response.status_code}"
                        )
                    total = 0
                    async for chunk in response.aiter_bytes(1 << 20):
                        total += len(chunk)
                        if total > max_bytes:
                            raise ValidationError("Recording exceeds the upload size limit")
                        yield chunk
            except httpx.TransportError as exc:
                raise AttendeeUnavailableError(
                    f"Recording download failed: {type(exc).__name__}"
                ) from exc


def get_attendee_client(settings: Settings | None = None) -> AttendeeClient:
    """Client from settings; raises ValidationError with the reason when not configured."""
    s = settings or get_settings()
    problem = configuration_problem(s)
    if problem:
        raise ValidationError(f"Bot capture is not configured: {problem}")
    assert s.attendee_url is not None and s.attendee_api_key is not None
    return AttendeeClient(
        s.attendee_url,
        s.attendee_api_key,
        timeout_s=s.attendee_timeout_s,
        download_base_url=s.attendee_download_base_url,
        transport=_transport_factory(),
    )
