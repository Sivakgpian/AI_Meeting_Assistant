"""Word (.docx) export with python-docx."""

from __future__ import annotations

import io
import re

from docx import Document
from docx.shared import Pt, RGBColor

from meetmind.export.model import ExportDocument, action_item_line, format_clock
from meetmind.export.text import header_lines

# XML 1.0 forbids most C0 control characters; python-docx raises on them.
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


def _clean(text: str | None) -> str:
    return _XML_INVALID.sub("", text or "")


def render_docx(doc: ExportDocument, *, include_notes: bool = True) -> bytes:
    document = Document()
    styles = document.styles
    styles["Normal"].font.name = "Calibri"
    styles["Normal"].font.size = Pt(10.5)
    document.core_properties.title = _clean(doc.title)[:255]
    document.core_properties.subject = "Meeting transcript"

    document.add_heading(_clean(doc.title), level=0)
    for label, value in header_lines(doc):
        para = document.add_paragraph()
        para.paragraph_format.space_after = Pt(0)
        para.add_run(f"{label}: ").bold = True
        para.add_run(_clean(value))

    notes = doc.notes if include_notes else None
    if notes is not None and not notes.is_empty:
        document.add_heading("Meeting notes", level=1)
        if notes.overview:
            document.add_heading("Overview", level=2)
            document.add_paragraph(_clean(notes.overview))
        if notes.key_points:
            document.add_heading("Key points", level=2)
            for point in notes.key_points:
                document.add_paragraph(_clean(point), style="List Bullet")
        if notes.decisions:
            document.add_heading("Decisions", level=2)
            for decision in notes.decisions:
                document.add_paragraph(_clean(decision), style="List Bullet")
        if notes.action_items:
            document.add_heading("Action items", level=2)
            for item in notes.action_items:
                mark = "☑ " if item.status == "done" else "☐ "
                document.add_paragraph(mark + _clean(action_item_line(item)), style="List Bullet")
        if notes.questions:
            document.add_heading("Questions", level=2)
            for q in notes.questions:
                para = document.add_paragraph(style="List Bullet")
                para.add_run(_clean(q.question)).bold = True
                if q.asked_by:
                    para.add_run(f" (asked by {_clean(q.asked_by)})")
                if q.answer:
                    para.add_run("\n" + _clean(q.answer))

    document.add_heading("Transcript", level=1)
    if not doc.segments:
        document.add_paragraph("(no transcript)")
    grey = RGBColor(0x6B, 0x72, 0x80)
    for seg in doc.segments:
        if not seg.text.strip():
            continue
        para = document.add_paragraph()
        para.paragraph_format.space_after = Pt(4)
        stamp = para.add_run(f"[{format_clock(seg.start_s)}] ")
        stamp.font.color.rgb = grey
        if seg.speaker:
            para.add_run(f"{_clean(seg.speaker)}: ").bold = True
        para.add_run(_clean(seg.text.strip()))

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
