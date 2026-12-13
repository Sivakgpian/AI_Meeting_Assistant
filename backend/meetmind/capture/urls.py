"""Find and normalise Google Meet / Microsoft Teams / Zoom join links in arbitrary text.

Contract (shared with Phase 7 calendar auto-join):
    detect_meeting_url(text) -> (platform, normalized_url) | None

`platform` is one of "meet", "teams", "zoom". `normalized_url` is a canonical join link that is
still usable for joining (Zoom passcodes and the Teams tenant context are kept) and is identical
for the same meeting however it was copied: scheme/host case, tracking parameters, vanity Zoom
subdomains, percent-encoding variants, Outlook Safe Links and Google redirect wrappers.
"""

from __future__ import annotations

import html
import json
import re
from urllib.parse import SplitResult, parse_qs, quote, unquote, urlsplit

MEETING_HOST_RE = (
    r"(?:[\w-]+\.)*(?:zoom\.us|zoomgov\.com|meet\.google\.com|teams\.microsoft\.com|"
    r"teams\.live\.com|safelinks\.protection\.outlook\.com)"
)
# Explicit URLs, plus bare host/path mentions such as "meet.google.com/abc-defg-hij".
_CANDIDATE_RE = re.compile(
    rf"https?://[^\s<>\"'`]+|(?<![\w./@-]){MEETING_HOST_RE}/[^\s<>\"'`]+",
    re.IGNORECASE,
)
_TRAILING = ".,;:!?)]}>*|"
_MEET_CODE_RE = re.compile(r"^[a-z]{3}-[a-z]{4}-[a-z]{3}$")
_MEET_CODE_COMPACT_RE = re.compile(r"^[a-z]{10}$")
_ZOOM_ID_RE = re.compile(r"^\d{9,12}$")
_MAX_UNWRAP = 3


def detect_meeting_url(text: str) -> tuple[str, str] | None:
    """Return (platform, normalized_url) for the first supported join link in `text`."""
    if not text:
        return None
    for match in _CANDIDATE_RE.finditer(text):
        found = normalize_meeting_url(match.group(0))
        if found is not None:
            return found
    return None


def normalize_meeting_url(candidate: str) -> tuple[str, str] | None:
    """Normalise one URL-like string; None when it is not a supported meeting join link."""
    url = html.unescape(candidate.strip()).rstrip(_TRAILING)
    for _ in range(_MAX_UNWRAP + 1):
        if not re.match(r"^https?://", url, re.IGNORECASE):
            url = "https://" + url
        try:
            parts = urlsplit(url)
        except ValueError:
            return None
        host = (parts.hostname or "").lower()
        wrapped = _unwrap_redirect(host, parts.path, parts.query)
        if wrapped is None:
            break
        url = wrapped.strip().rstrip(_TRAILING)
    else:
        return None

    if host == "meet.google.com":
        return _meet(parts.path)
    if host == "teams.microsoft.com" or host.endswith(".teams.microsoft.com"):
        return _teams("teams.microsoft.com", parts.path, parts.query, parts.fragment)
    if host == "teams.live.com":
        return _teams("teams.live.com", parts.path, parts.query, parts.fragment)
    if host in ("zoom.us", "zoomgov.com") or host.endswith((".zoom.us", ".zoomgov.com")):
        return _zoom("zoomgov.com" if host.endswith("zoomgov.com") else "zoom.us", parts)
    return None


def _unwrap_redirect(host: str, path: str, query: str) -> str | None:
    """Outlook Safe Links (?url=) and Google redirects (/url?q=) wrap the real link."""
    params = parse_qs(query)
    if host.endswith("safelinks.protection.outlook.com"):
        values = params.get("url")
        return values[0] if values else None
    if host in ("www.google.com", "google.com") and path == "/url":
        values = params.get("q") or params.get("url")
        return values[0] if values else None
    return None


def _meet(path: str) -> tuple[str, str] | None:
    segments = [s for s in path.split("/") if s]
    if not segments:
        return None
    first = segments[0].lower()
    if _MEET_CODE_RE.match(first):
        return "meet", f"https://meet.google.com/{first}"
    if _MEET_CODE_COMPACT_RE.match(first):
        return "meet", f"https://meet.google.com/{first[:3]}-{first[3:7]}-{first[7:]}"
    if first == "lookup" and len(segments) > 1 and re.match(r"^[\w-]+$", segments[1]):
        return "meet", f"https://meet.google.com/lookup/{segments[1].lower()}"
    return None


def _teams(host: str, path: str, query: str, fragment: str) -> tuple[str, str] | None:
    # The new web client puts the deep link in the fragment: /v2/?meetingjoin=true#/l/meetup-join/
    if not path.lower().startswith(("/l/meetup-join/", "/meet/")) and fragment.startswith("/l/"):
        path, _, query = fragment.partition("?")
    lower = path.lower()
    params = parse_qs(query)
    if lower.startswith("/l/meetup-join/"):
        rest = unquote(path[len("/l/meetup-join/") :]).strip("/")
        if not rest.startswith("19:"):
            return None
        canonical = quote(rest, safe="/")
        url = f"https://{host}/l/meetup-join/{canonical}"
        context = _teams_context(params.get("context", [None])[0])
        if context:
            url += f"?context={quote(context, safe='')}"
        return "teams", url
    if lower.startswith("/meet/"):
        meeting_id = path[len("/meet/") :].strip("/")
        if not re.match(r"^\d{6,20}$", meeting_id):
            return None
        passcode = params.get("p", [None])[0]
        url = f"https://{host}/meet/{meeting_id}"
        if passcode:
            url += f"?p={quote(passcode, safe='')}"
        return "teams", url
    return None


def _teams_context(raw: str | None) -> str | None:
    """Canonical JSON for the Teams `context` (tenant/organizer ids); raw text if not JSON."""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(data, dict):
        return raw
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _zoom(base_host: str, parts: SplitResult) -> tuple[str, str] | None:
    segments = [s for s in parts.path.split("/") if s]
    params = parse_qs(parts.query)
    meeting_id: str | None = None
    if (
        len(segments) >= 2
        and segments[0].lower() in ("j", "s", "w")
        and _ZOOM_ID_RE.match(segments[1])
    ):
        meeting_id = segments[1]
    elif len(segments) >= 3 and segments[0].lower() == "wc":
        if segments[1].lower() == "join" and _ZOOM_ID_RE.match(segments[2]):
            meeting_id = segments[2]
        elif _ZOOM_ID_RE.match(segments[1]):
            meeting_id = segments[1]
    elif len(segments) >= 2 and segments[0].lower() == "my" and re.match(r"^[\w.-]+$", segments[1]):
        return "zoom", f"https://{base_host}/my/{segments[1].lower()}"
    if meeting_id is None:
        return None
    url = f"https://{base_host}/j/{meeting_id}"
    pwd = params.get("pwd", [None])[0]
    if pwd:
        url += f"?pwd={quote(pwd, safe='.')}"
    return "zoom", url
