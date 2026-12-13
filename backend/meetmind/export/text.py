"""Plain-text and JSON exports."""

from __future__ import annotations

import json
from typing import Any

from meetmind.export.model import (
    ExportDocument,
    action_item_line,
    format_clock,
    format_date,
    format_duration,
)


def header_lines(doc: ExportDocument) -> list[tuple[str, str]]:
    rows = [
        ("Date", format_date(doc.starts_at)),
        ("Duration", format_duration(doc.duration_s)),
    ]
    if doc.team_name:
        rows.append(("Team", doc.team_name))
    rows.append(("Participants", ", ".join(doc.participants) if doc.participants else "unknown"))
    return rows


def transcript_line(speaker: str | None, start_s: float, text: str) -> str:
    who = f"{speaker}: " if speaker else ""
    return f"[{format_clock(start_s)}] {who}{text.strip()}"


def render_txt(doc: ExportDocument, *, include_notes: bool = True) -> str:
    out: list[str] = [doc.title, "=" * min(max(len(doc.title), 3), 80), ""]
    for label, value in header_lines(doc):
        out.append(f"{label}: {value}")
    out.append("")
    notes = doc.notes if include_notes else None
    if notes is not None and not notes.is_empty:
        out += ["MEETING NOTES", "-------------", ""]
        if notes.overview:
            out += ["Overview", notes.overview, ""]
        if notes.key_points:
            out.append("Key points")
            out += [f"- {p}" for p in notes.key_points]
            out.append("")
        if notes.decisions:
            out.append("Decisions")
            out += [f"- {d}" for d in notes.decisions]
            out.append("")
        if notes.action_items:
            out.append("Action items")
            out += [
                f"- [{'x' if a.status == 'done' else ' '}] {action_item_line(a)}"
                for a in notes.action_items
            ]
            out.append("")
        if notes.questions:
            out.append("Questions")
            for q in notes.questions:
                asked = f" (asked by {q.asked_by})" if q.asked_by else ""
                out.append(f"- Q: {q.question}{asked}")
                if q.answer:
                    out.append(f"  A: {q.answer}")
            out.append("")
    out += ["TRANSCRIPT", "----------", ""]
    if not doc.segments:
        out.append("(no transcript)")
    for seg in doc.segments:
        if seg.text.strip():
            out.append(transcript_line(seg.speaker, seg.start_s, seg.text))
    return "\n".join(out).rstrip() + "\n"


def to_json_dict(doc: ExportDocument, *, include_notes: bool = True) -> dict[str, Any]:
    return {
        "format": "meetmind.export.v1",
        "generated_at": doc.generated_at.isoformat() if doc.generated_at else None,
        "meeting": {
            "id": doc.meeting_id,
            "title": doc.title,
            "starts_at": doc.starts_at.isoformat(),
            "duration_s": doc.duration_s,
            "platform": doc.platform,
            "team": doc.team_name,
            "language": doc.language,
            "participants": doc.participants,
        },
        "transcript_version": {"id": doc.version_id, "kind": doc.version_kind},
        "speakers": [
            {
                "id": s.id,
                "name": s.name,
                "user_name": s.user_name,
                "talk_time_s": round(s.talk_time_s, 3),
                "word_count": s.word_count,
            }
            for s in doc.speakers
        ],
        "notes": (doc.notes_payload if include_notes else None),
        "action_items": (
            [
                {"text": a.text, "owner": a.owner, "due": a.due, "status": a.status}
                for a in doc.notes.action_items
            ]
            if include_notes and doc.notes is not None
            else None
        ),
        "segments": [
            {
                "idx": seg.idx,
                "start_s": seg.start_s,
                "end_s": seg.end_s,
                "speaker": seg.speaker,
                "speaker_id": seg.speaker_id,
                "has_overlap": seg.has_overlap,
                "text": seg.text,
                "words": [
                    {"s": w.start_s, "e": w.end_s, "t": w.text, "c": w.confidence}
                    for w in seg.words
                ],
            }
            for seg in doc.segments
        ],
    }


def render_json(doc: ExportDocument, *, include_notes: bool = True) -> str:
    return json.dumps(to_json_dict(doc, include_notes=include_notes), ensure_ascii=False, indent=2)
