"""Fetch a secret iCal address safely.

The server fetches a URL a user typed, so the request is guarded against server-side request
forgery: http(s) only, every host (including each redirect hop) must resolve to public addresses
unless MM_CALENDAR_ALLOW_PRIVATE_URLS is set, at most 3 redirects, a 20 s timeout and a size
cap. Known gap: DNS could change between the check and the connection (rebinding); the check
still blocks the common cases (metadata endpoints, localhost, RFC 1918 hosts).
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit

import httpx

from meetmind.core.settings import get_settings

MAX_REDIRECTS = 3
TIMEOUT_S = 20.0

# Tests replace this with httpx.MockTransport; production uses the default network transport.
_transport: httpx.AsyncBaseTransport | None = None


class CalendarFetchError(Exception):
    pass


def normalize_ics_url(raw: str) -> str:
    url = raw.strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://") :]
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise CalendarFetchError("The calendar address must start with https:// or webcal://")
    if not parts.hostname:
        raise CalendarFetchError("The calendar address has no host name")
    if parts.username or parts.password:
        raise CalendarFetchError("Calendar addresses with embedded credentials are not supported")
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


def url_host(url: str) -> str:
    return (urlsplit(url).hostname or "")[:255]


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return list({str(info[4][0]) for info in infos})


async def check_public_host(url: str) -> None:
    if get_settings().calendar_allow_private_urls:
        return
    host = urlsplit(url).hostname or ""
    try:
        addresses = [str(ipaddress.ip_address(host))]
    except ValueError:
        try:
            addresses = await asyncio.to_thread(_resolve, host)
        except OSError as exc:
            raise CalendarFetchError(f"Cannot resolve {host}") from exc
    if not addresses:
        raise CalendarFetchError(f"Cannot resolve {host}")
    for address in addresses:
        if not _is_public(ipaddress.ip_address(address.split("%", 1)[0])):
            raise CalendarFetchError(
                f"{host} points to a private or local address; only public calendar URLs work"
            )


async def fetch_ics(url: str) -> bytes:
    """GET the calendar, following up to 3 validated redirects, capped in size."""
    limit = get_settings().calendar_max_ics_bytes
    current = normalize_ics_url(url)
    async with httpx.AsyncClient(
        timeout=TIMEOUT_S,
        transport=_transport,
        follow_redirects=False,
        headers={"User-Agent": "MeetMind-Calendar/1.0", "Accept": "text/calendar, */*;q=0.5"},
    ) as client:
        for _ in range(MAX_REDIRECTS + 1):
            await check_public_host(current)
            try:
                async with client.stream("GET", current) as res:
                    if res.status_code in (301, 302, 303, 307, 308):
                        location = res.headers.get("location")
                        if not location:
                            raise CalendarFetchError("Calendar server sent a redirect without URL")
                        current = normalize_ics_url(str(res.url.join(location)))
                        continue
                    if res.status_code in (401, 403, 404):
                        raise CalendarFetchError(
                            f"Calendar server answered {res.status_code}: the secret address "
                            "may have been reset or is not public"
                        )
                    if res.status_code >= 400:
                        raise CalendarFetchError(f"Calendar server answered {res.status_code}")
                    declared = res.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > limit:
                        raise CalendarFetchError("Calendar is larger than the configured limit")
                    chunks: list[bytes] = []
                    size = 0
                    async for chunk in res.aiter_bytes():
                        size += len(chunk)
                        if size > limit:
                            raise CalendarFetchError("Calendar is larger than the configured limit")
                        chunks.append(chunk)
                    data = b"".join(chunks)
            except httpx.TimeoutException as exc:
                raise CalendarFetchError("Calendar server did not answer in time") from exc
            except httpx.HTTPError as exc:
                # The message is stored, shown and logged: never let it carry the secret URL.
                detail = str(exc).replace(current, url_host(current)) or type(exc).__name__
                raise CalendarFetchError(f"Could not download the calendar: {detail}") from exc
            if b"BEGIN:VCALENDAR" not in data[:4096].upper():
                raise CalendarFetchError("The address did not return an iCalendar (.ics) file")
            return data
    raise CalendarFetchError("Too many redirects")
