"""PDF export with reportlab.

Fonts: DejaVu Sans when installed (wide Latin/Greek/Cyrillic coverage; the API image installs
`fonts-dejavu-core`), else the Bitstream Vera fonts bundled with reportlab. Characters the chosen
font cannot draw are transliterated (accents stripped via NFKD) or replaced with "?", so a PDF
never contains invisible or tofu glyphs and rendering never fails on unusual text.
"""

from __future__ import annotations

import io
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape  # noqa: S406  (escaping output, not parsing input)

from meetmind.export.model import ExportDocument, action_item_line, format_clock
from meetmind.export.text import header_lines

_FONT_CANDIDATES: list[tuple[str, str]] = [
    (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ),
    ("/usr/share/fonts/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"),
    ("/Library/Fonts/DejaVuSans.ttf", "/Library/Fonts/DejaVuSans-Bold.ttf"),
]


@dataclass(frozen=True, slots=True)
class PdfFonts:
    regular: str
    bold: str
    source: str
    covered: frozenset[int]


@lru_cache(maxsize=1)
def pdf_fonts() -> PdfFonts:
    import reportlab
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    candidates = list(_FONT_CANDIDATES)
    bundled = Path(reportlab.__file__).parent / "fonts"
    candidates.append((str(bundled / "Vera.ttf"), str(bundled / "VeraBd.ttf")))
    for regular_path, bold_path in candidates:
        if not (Path(regular_path).is_file() and Path(bold_path).is_file()):
            continue
        regular = TTFont("MMSans", regular_path)
        bold = TTFont("MMSans-Bold", bold_path)
        pdfmetrics.registerFont(regular)
        pdfmetrics.registerFont(bold)
        addMapping("MMSans", 0, 0, "MMSans")
        addMapping("MMSans", 1, 0, "MMSans-Bold")
        addMapping("MMSans", 0, 1, "MMSans")
        addMapping("MMSans", 1, 1, "MMSans-Bold")
        covered = frozenset(regular.face.charToGlyph.keys()) & frozenset(
            bold.face.charToGlyph.keys()
        )
        return PdfFonts("MMSans", "MMSans-Bold", regular_path, covered)
    # Unreachable in practice: reportlab always ships Vera. Fall back to the core font.
    return PdfFonts("Helvetica", "Helvetica-Bold", "core", frozenset(range(32, 256)))


def sanitize_for_font(text: str, covered: frozenset[int]) -> str:
    """Keep drawable characters, transliterate the rest where possible, else '?'."""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch in "\n\t" or code in covered:
            out.append(ch)
            continue
        if unicodedata.category(ch).startswith("C") or unicodedata.category(ch) == "Mn":
            continue  # control / format / stray combining characters
        decomposed = "".join(
            c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c)
        )
        if decomposed and all(ord(c) in covered for c in decomposed):
            out.append(decomposed)
        elif ch.isspace():
            out.append(" ")
        else:
            out.append("?")
    return "".join(out)


def render_pdf(doc: ExportDocument, *, include_notes: bool = True) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    fonts = pdf_fonts()

    def t(value: str | None) -> str:
        return escape(sanitize_for_font(value or "", fonts.covered)).replace("\n", "<br/>")

    base = ParagraphStyle("base", fontName=fonts.regular, fontSize=10, leading=13.5)
    title_style = ParagraphStyle(
        "title", parent=base, fontName=fonts.bold, fontSize=18, leading=22, spaceAfter=6
    )
    h1 = ParagraphStyle(
        "h1",
        parent=base,
        fontName=fonts.bold,
        fontSize=13.5,
        leading=17,
        spaceBefore=10,
        spaceAfter=4,
    )
    h2 = ParagraphStyle(
        "h2",
        parent=base,
        fontName=fonts.bold,
        fontSize=11,
        leading=14,
        spaceBefore=6,
        spaceAfter=2,
    )
    meta = ParagraphStyle("meta", parent=base, textColor=colors.HexColor("#374151"))
    bullet = ParagraphStyle("bullet", parent=base, leftIndent=12, bulletIndent=2, spaceAfter=1.5)
    line = ParagraphStyle("line", parent=base, spaceAfter=3)

    story: list[object] = [Paragraph(t(doc.title), title_style)]
    for label, value in header_lines(doc):
        story.append(Paragraph(f"<b>{t(label)}:</b> {t(value)}", meta))
    story.append(Spacer(1, 4 * mm))

    def bullets(items: list[str]) -> None:
        for item in items:
            story.append(Paragraph(item, bullet, bulletText="•"))

    notes = doc.notes if include_notes else None
    if notes is not None and not notes.is_empty:
        story.append(Paragraph("Meeting notes", h1))
        if notes.overview:
            story.append(Paragraph("Overview", h2))
            story.append(Paragraph(t(notes.overview), base))
        if notes.key_points:
            story.append(Paragraph("Key points", h2))
            bullets([t(p) for p in notes.key_points])
        if notes.decisions:
            story.append(Paragraph("Decisions", h2))
            bullets([t(d) for d in notes.decisions])
        if notes.action_items:
            story.append(Paragraph("Action items", h2))
            bullets(
                [
                    f"[{'x' if a.status == 'done' else ' '}] {t(action_item_line(a))}"
                    for a in notes.action_items
                ]
            )
        if notes.questions:
            story.append(Paragraph("Questions", h2))
            items = []
            for q in notes.questions:
                text = f"<b>{t(q.question)}</b>"
                if q.asked_by:
                    text += f" (asked by {t(q.asked_by)})"
                if q.answer:
                    text += f"<br/>{t(q.answer)}"
                items.append(text)
            bullets(items)

    story.append(Paragraph("Transcript", h1))
    if not doc.segments:
        story.append(Paragraph("(no transcript)", base))
    for seg in doc.segments:
        if not seg.text.strip():
            continue
        who = f"<b>{t(seg.speaker)}:</b> " if seg.speaker else ""
        stamp = f'<font color="#6B7280">[{format_clock(seg.start_s)}]</font> '
        story.append(Paragraph(stamp + who + t(seg.text.strip()), line))

    footer_title = sanitize_for_font(doc.title, fonts.covered)[:90]

    def on_page(canvas: Any, template: Any) -> None:
        canvas.saveState()
        canvas.setFont(fonts.regular, 8)
        canvas.setFillColor(colors.HexColor("#6B7280"))
        canvas.drawString(18 * mm, 10 * mm, footer_title)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {canvas.getPageNumber()}")
        canvas.restoreState()

    buffer = io.BytesIO()
    template = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title=sanitize_for_font(doc.title, fonts.covered),
        subject="Meeting transcript",
        creator="MeetMind",
    )
    template.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buffer.getvalue()
