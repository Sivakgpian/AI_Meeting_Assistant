"""Plain data handed to the export renderers. Built from the database by `export.loader`;
renderers are pure functions of an `ExportDocument`."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(slots=True)
class ExportWord:
    start_s: float
    end_s: float
    text: str
    confidence: float | None = None


@dataclass(slots=True)
class ExportSegment:
    idx: int
    start_s: float
    end_s: float
    text: str
    speaker: str | None = None
    speaker_id: str | None = None
    has_overlap: bool = False
    words: list[ExportWord] = field(default_factory=list)


@dataclass(slots=True)
class ExportSpeaker:
    id: str
    name: str
    user_name: str | None = None
    talk_time_s: float = 0.0
    word_count: int = 0


@dataclass(slots=True)
class ExportActionItem:
    text: str
    owner: str | None = None
    due: str | None = None
    status: str = "open"


@dataclass(slots=True)
class ExportQuestion:
    question: str
    answer: str | None = None
    asked_by: str | None = None


@dataclass(slots=True)
class ExportNotes:
    overview: str = ""
    key_points: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    action_items: list[ExportActionItem] = field(default_factory=list)
    questions: list[ExportQuestion] = field(default_factory=list)
    provider: str | None = None
    model: str | None = None

    @property
    def is_empty(self) -> bool:
        return not (
            self.overview
            or self.key_points
            or self.decisions
            or self.action_items
            or self.questions
        )


@dataclass(slots=True)
class ExportDocument:
    meeting_id: str
    title: str
    starts_at: datetime
    duration_s: float | None
    platform: str
    team_name: str | None
    participants: list[str]
    speakers: list[ExportSpeaker]
    segments: list[ExportSegment]
    version_id: str | None = None
    version_kind: str | None = None
    language: str = "en"
    notes: ExportNotes | None = None
    notes_payload: dict[str, Any] | None = None  # full stored payload, for JSON
    generated_at: datetime | None = None


def format_clock(seconds: float) -> str:
    """`mm:ss`, or `h:mm:ss` from one hour on."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    total = max(0, round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours} h {minutes:02d} min"
    if minutes:
        return f"{minutes} min {secs:02d} s"
    return f"{secs} s"


def format_date(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M %Z").strip()


def action_item_line(item: ExportActionItem) -> str:
    extras = []
    if item.owner:
        extras.append(f"owner: {item.owner}")
    if item.due:
        extras.append(f"due: {item.due}")
    if item.status and item.status != "open":
        extras.append(item.status)
    return f"{item.text} ({'; '.join(extras)})" if extras else item.text


def export_filename(doc: ExportDocument, extension: str) -> str:
    """ASCII-safe `title-YYYY-MM-DD.ext`."""
    ascii_title = unicodedata.normalize("NFKD", doc.title).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_title).strip("-").lower()[:80] or "meeting"
    return f"{slug}-{doc.starts_at.strftime('%Y-%m-%d')}.{extension}"
