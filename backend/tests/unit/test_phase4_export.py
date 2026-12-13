"""Phase 4 pure functions: export renderers, cue building, notes document, snippet parsing."""

from __future__ import annotations

import io
import json
import re
from datetime import UTC, datetime

import pytest

from meetmind.export import FORMAT_INFO, render
from meetmind.export.cues import (
    MAX_CUE_CHARS,
    MAX_CUE_S,
    build_cues,
    render_srt,
    render_vtt,
    srt_timestamp,
    vtt_timestamp,
    wrap_cue_text,
)
from meetmind.export.model import (
    ExportActionItem,
    ExportDocument,
    ExportNotes,
    ExportQuestion,
    ExportSegment,
    ExportSpeaker,
    ExportWord,
    export_filename,
    format_clock,
)
from meetmind.export.pdf import pdf_fonts, sanitize_for_font
from meetmind.export.text import render_json, render_txt
from meetmind.search.documents import build_notes_text
from meetmind.search.query import HL_START, HL_STOP, parse_bound, split_snippet


def _segment(idx: int, start: float, speaker: str | None, text: str, step: float = 0.4):
    words = [
        ExportWord(round(start + i * step, 3), round(start + (i + 1) * step - 0.05, 3), tok)
        for i, tok in enumerate(text.split())
    ]
    return ExportSegment(
        idx=idx,
        start_s=start,
        end_s=words[-1].end_s,
        text=text,
        speaker=speaker,
        speaker_id=f"sp-{speaker}",
        words=words,
    )


def _doc(notes: bool = True, title: str = "Weekly sync: Q4 roadmap") -> ExportDocument:
    segments = [
        _segment(0, 0.0, "Alice", "Welcome everyone, let's start with the roadmap."),
        _segment(1, 4.2, "Bob", "I will send the budget proposal by Friday."),
        _segment(
            2,
            65.0,
            "Alice",
            " ".join(f"word{i}" for i in range(60)),  # long turn: must be split into cues
        ),
    ]
    return ExportDocument(
        meeting_id="m1",
        title=title,
        starts_at=datetime(2026, 12, 10, 14, 30, tzinfo=UTC),
        duration_s=3725.0,
        platform="meet",
        team_name="Product",
        participants=["Alice", "Bob (Robert Smith)"],
        speakers=[
            ExportSpeaker("sp-Alice", "Alice"),
            ExportSpeaker("sp-Bob", "Bob", "Robert Smith"),
        ],
        segments=segments,
        version_id="v1",
        version_kind="asr_raw",
        notes=(
            ExportNotes(
                overview="The team reviewed the Q4 roadmap.",
                key_points=["Roadmap agreed", "Budget pending"],
                decisions=["Use the blue design"],
                action_items=[
                    ExportActionItem("Send the budget proposal", owner="Bob", due="Friday"),
                    ExportActionItem("Book the room", status="done"),
                ],
                questions=[ExportQuestion("Who owns QA?", answer="Carol", asked_by="Alice")],
            )
            if notes
            else None
        ),
        notes_payload={"overview": "The team reviewed the Q4 roadmap."} if notes else None,
        generated_at=datetime(2026, 12, 13, tzinfo=UTC),
    )


def test_timestamps_formats() -> None:
    assert srt_timestamp(0) == "00:00:00,000"
    assert srt_timestamp(3725.4567) == "01:02:05,457"
    assert vtt_timestamp(61.5) == "00:01:01.500"
    assert format_clock(65.9) == "01:05"
    assert format_clock(3725) == "1:02:05"


def test_cues_respect_limits_and_speakers() -> None:
    doc = _doc()
    cues = build_cues(doc.segments)
    assert cues, "cues expected"
    for cue in cues:
        assert cue.end_s > cue.start_s
        assert cue.end_s - cue.start_s <= MAX_CUE_S + 1e-6
        assert len(cue.text) <= MAX_CUE_CHARS
        assert cue.text.startswith(("Alice: ", "Bob: "))
    # The 60-word turn (24 s of speech) is split into several cues, all Alice.
    long_cues = [c for c in cues if c.start_s >= 65.0]
    assert len(long_cues) >= 4
    assert all(c.text.startswith("Alice: ") for c in long_cues)
    # Cues stay in time order and never merge the two speakers.
    assert [c.start_s for c in cues] == sorted(c.start_s for c in cues)
    assert not any("Alice" in c.text and "Bob:" in c.text for c in cues)


def test_cue_breaks_on_pause_and_without_words() -> None:
    seg = ExportSegment(
        idx=0,
        start_s=0.0,
        end_s=10.0,
        text="one two three four",
        speaker=None,
        words=[
            ExportWord(0.0, 0.4, "one"),
            ExportWord(0.5, 0.9, "two"),
            ExportWord(5.0, 5.4, "three"),  # 4 s pause
            ExportWord(5.5, 5.9, "four"),
        ],
    )
    cues = build_cues([seg])
    assert [c.text for c in cues] == ["one two", "three four"]
    bare = ExportSegment(idx=1, start_s=0.0, end_s=2.0, text="no word timings here", speaker="X")
    cues = build_cues([bare])
    assert cues[0].text == "X: no word timings here" and cues[0].end_s == pytest.approx(2.0)


def test_wrap_cue_text_two_lines() -> None:
    text = "Alice: this is a fairly long subtitle line that needs wrapping"
    wrapped = wrap_cue_text(text)
    assert wrapped.count("\n") == 1
    assert wrapped.replace("\n", " ") == text
    assert wrap_cue_text("short") == "short"


def test_srt_and_vtt_layout() -> None:
    doc = _doc()
    srt = render_srt(doc)
    blocks = srt.strip().split("\n\n")
    assert blocks[0].splitlines()[0] == "1"
    assert re.fullmatch(r"\d\d:\d\d:\d\d,\d{3} --> \d\d:\d\d:\d\d,\d{3}", blocks[0].splitlines()[1])
    assert blocks[0].splitlines()[2].startswith("Alice: Welcome")
    vtt = render_vtt(_doc(title="A <b> & c"))
    assert vtt.startswith("WEBVTT - A <b> & c\n\n")
    first = vtt.split("\n\n")[1].splitlines()
    assert first[0] == "1"
    assert re.fullmatch(r"\d\d:\d\d:\d\d\.\d{3} --> \d\d:\d\d:\d\d\.\d{3}", first[1])
    escaped = render_vtt(
        ExportDocument(
            meeting_id="m",
            title="t",
            starts_at=datetime(2026, 1, 1, tzinfo=UTC),
            duration_s=1,
            platform="upload",
            team_name=None,
            participants=[],
            speakers=[],
            segments=[_segment(0, 0, "Q&A", "a <tag> here")],
        )
    )
    assert "Q&amp;A: a &lt;tag&gt; here" in escaped


def test_txt_layout_with_and_without_notes() -> None:
    txt = render_txt(_doc())
    lines = txt.splitlines()
    assert lines[0] == "Weekly sync: Q4 roadmap"
    assert "Date: 2026-12-10 14:30 UTC" in lines
    assert "Duration: 1 h 02 min" in lines
    assert "Participants: Alice, Bob (Robert Smith)" in lines
    assert txt.index("MEETING NOTES") < txt.index("TRANSCRIPT")
    assert "- [ ] Send the budget proposal (owner: Bob; due: Friday)" in lines
    assert "- [x] Book the room (done)" in lines
    assert "- Q: Who owns QA? (asked by Alice)" in lines
    assert "[00:04] Bob: I will send the budget proposal by Friday." in lines
    assert "[01:05] Alice: word0 word1" in txt
    plain = render_txt(_doc(), include_notes=False)
    assert "MEETING NOTES" not in plain and "TRANSCRIPT" in plain
    assert "MEETING NOTES" not in render_txt(_doc(notes=False))


def test_json_export_shape() -> None:
    data = json.loads(render_json(_doc()))
    assert data["meeting"]["title"] == "Weekly sync: Q4 roadmap"
    assert data["speakers"][1]["user_name"] == "Robert Smith"
    assert data["notes"]["overview"].startswith("The team")
    assert data["action_items"][0]["owner"] == "Bob"
    assert data["segments"][1]["words"][0] == {"s": 4.2, "e": 4.55, "t": "I", "c": None}
    no_notes = json.loads(render_json(_doc(), include_notes=False))
    assert no_notes["notes"] is None and no_notes["action_items"] is None


def test_docx_opens_with_python_docx() -> None:
    from docx import Document

    data = render(_doc(title="Ünïcode \x07 title"), "docx")
    document = Document(io.BytesIO(data))
    texts = [p.text for p in document.paragraphs]
    assert texts[0] == "Ünïcode  title"  # control character dropped, accents kept
    assert "Meeting notes" in texts and "Transcript" in texts
    assert any(t.startswith("[00:04] Bob: I will send") for t in texts)
    assert any("Send the budget proposal (owner: Bob; due: Friday)" in t for t in texts)


def test_pdf_renders_with_unusual_characters() -> None:
    doc = _doc(title="Réunion 会议 \U0001f600 Ελληνικά")
    data = render(doc, "pdf")
    assert data.startswith(b"%PDF")
    assert len(data) > 1500
    no_notes = render(doc, "pdf", include_notes=False)
    assert no_notes.startswith(b"%PDF") and len(no_notes) < len(data)


def test_sanitize_for_font() -> None:
    covered = frozenset(range(32, 127))
    assert sanitize_for_font("Café", covered) == "Cafe"
    assert sanitize_for_font("会\U0001f600", covered) == "??"
    assert sanitize_for_font("a\u200bb", covered) == "ab"  # zero-width (format) dropped
    fonts = pdf_fonts()
    assert ord("A") in fonts.covered


def test_format_info_and_filename() -> None:
    assert set(FORMAT_INFO) == {"txt", "json", "srt", "vtt", "docx", "pdf"}
    assert export_filename(_doc(), "srt") == "weekly-sync-q4-roadmap-2026-12-10.srt"
    assert export_filename(_doc(title="会议"), "pdf") == "meeting-2026-12-10.pdf"
    with pytest.raises(ValueError):
        render(_doc(), "xls")


def test_build_notes_text() -> None:
    payload = {
        "overview": "Roadmap review",
        "key_points": ["Point A", " "],
        "decisions": [{"text": "Blue design"}],
        "action_items": [{"text": "From payload"}],
        "questions": [{"question": "Who owns QA?"}],
        "topics": [{"title": "Budget"}],
        "keywords": ["roadmap", "budget"],
    }
    text = build_notes_text(payload, ["Send proposal"])
    assert text.splitlines() == [
        "Roadmap review",
        "Point A",
        "Blue design",
        "Send proposal",
        "Who owns QA?",
        "Budget",
        "roadmap, budget",
    ]
    assert "From payload" in build_notes_text(payload)
    assert build_notes_text({}) == ""


def test_split_snippet_and_bounds() -> None:
    parts = split_snippet(f"the {HL_START}budget{HL_STOP} is {HL_START}due{HL_STOP}")
    assert [(p.text, p.hit) for p in parts] == [
        ("the ", False),
        ("budget", True),
        (" is ", False),
        ("due", True),
    ]
    assert split_snippet(None) == []
    assert split_snippet("plain")[0].hit is False
    start = parse_bound("2026-12-01", end=False)
    end = parse_bound("2026-12-01", end=True)
    assert start == datetime(2026, 12, 1, tzinfo=UTC)
    assert end == datetime(2026, 12, 2, tzinfo=UTC)
    assert parse_bound("2026-12-01T10:00:00+01:00", end=False) == datetime(
        2026, 12, 1, 9, tzinfo=UTC
    )
    assert parse_bound(None, end=True) is None
    from meetmind.core.errors import ValidationError

    with pytest.raises(ValidationError):
        parse_bound("yesterday", end=False)
