"""Turn an iCalendar feed into concrete event occurrences inside a time window.

Recurrences (RRULE/RDATE/EXDATE and moved instances with RECURRENCE-ID) are expanded with
recurring-ical-events. All-day events are ignored (nobody joins a call that lasts a day).
Floating times use the calendar's X-WR-TIMEZONE when present, else UTC.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import recurring_ical_events
from icalendar import Calendar

# Properties that carry the join link, most reliable first.
LINK_PROPERTIES = (
    "X-GOOGLE-CONFERENCE",
    "X-MICROSOFT-SKYPETEAMSMEETINGURL",
    "X-MICROSOFT-ONLINEMEETINGCONFLINK",
    "CONFERENCE",
    "LOCATION",
    "URL",
    "DESCRIPTION",
    "X-ALT-DESC",
)


class CalendarParseError(Exception):
    pass


@dataclass(frozen=True)
class Occurrence:
    uid: str
    recurrence_id: str  # "" for one-off events, UTC start for instances of a series
    title: str
    starts_at: datetime
    ends_at: datetime
    cancelled: bool
    link_text: str


def _calendar_tz(cal: Calendar) -> tzinfo:
    name = cal.get("X-WR-TIMEZONE")
    if name:
        try:
            return ZoneInfo(str(name))
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return UTC


def _as_utc(value: Any, default_tz: tzinfo) -> datetime | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=default_tz)
        return value.astimezone(UTC)
    return None  # a plain date: all-day event


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "\n".join(_text(v) for v in value)
    return str(value)


def _recurring_uids(cal: Calendar) -> set[str]:
    uids: set[str] = set()
    for component in cal.walk("VEVENT"):
        if component.get("RRULE") or component.get("RDATE") or component.get("RECURRENCE-ID"):
            uids.add(str(component.get("UID") or ""))
    return uids


def parse_occurrences(data: bytes, start: datetime, end: datetime) -> list[Occurrence]:
    try:
        cal = Calendar.from_ical(data)
    except Exception as exc:  # noqa: BLE001 (icalendar raises ValueError and friends)
        raise CalendarParseError(f"Not a valid iCalendar file: {exc}") from exc
    tz = _calendar_tz(cal)
    recurring = _recurring_uids(cal)
    try:
        components = recurring_ical_events.of(cal).between(start, end)
    except Exception as exc:  # noqa: BLE001
        raise CalendarParseError(f"Could not expand recurring events: {exc}") from exc

    out: list[Occurrence] = []
    for ev in components:
        if ev.name != "VEVENT":
            continue
        dtstart = ev.get("DTSTART")
        if dtstart is None:
            continue
        starts = _as_utc(dtstart.dt, tz)
        if starts is None:
            continue
        dtend = ev.get("DTEND")
        ends = _as_utc(dtend.dt, tz) if dtend is not None else None
        if ends is None:
            duration = ev.get("DURATION")
            delta = duration.dt if duration is not None else None
            ends = starts + (delta if isinstance(delta, timedelta) else timedelta(hours=1))
        if ends <= starts:  # zero-length (no DTEND/DURATION): assume a one-hour meeting
            ends = starts + timedelta(hours=1)
        title = _text(ev.get("SUMMARY")).strip() or "Untitled meeting"
        uid = _text(ev.get("UID")).strip()
        if not uid:  # no UID: derive a stable one from title and start
            uid = hashlib.sha256(f"{title}|{starts.isoformat()}".encode()).hexdigest()[:40]
        recurrence_id = starts.strftime("%Y%m%dT%H%M%SZ") if uid in recurring else ""
        link_text = "\n".join(_text(ev.get(prop)) for prop in LINK_PROPERTIES if ev.get(prop))
        out.append(
            Occurrence(
                uid=uid[:500],
                recurrence_id=recurrence_id,
                title=title[:300],
                starts_at=starts,
                ends_at=ends,
                cancelled=_text(ev.get("STATUS")).upper() == "CANCELLED",
                link_text=link_text,
            )
        )
    out.sort(key=lambda o: o.starts_at)
    return out
