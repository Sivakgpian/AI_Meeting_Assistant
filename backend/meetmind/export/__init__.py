"""Phase 4 exports: TXT, JSON, SRT, WebVTT, DOCX, PDF. Renderers are pure functions of an
`ExportDocument` (see `model.py`); `loader.py` builds one from the database."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from meetmind.export.cues import render_srt, render_vtt
from meetmind.export.model import ExportDocument, export_filename
from meetmind.export.text import render_json, render_txt

ExportFormat = Literal["txt", "json", "srt", "vtt", "docx", "pdf"]
EXPORT_FORMATS: tuple[ExportFormat, ...] = ("txt", "json", "srt", "vtt", "docx", "pdf")


@dataclass(frozen=True, slots=True)
class FormatInfo:
    media_type: str
    extension: str
    uses_notes: bool


FORMAT_INFO: dict[str, FormatInfo] = {
    "txt": FormatInfo("text/plain; charset=utf-8", "txt", True),
    "json": FormatInfo("application/json", "json", True),
    "srt": FormatInfo("application/x-subrip; charset=utf-8", "srt", False),
    "vtt": FormatInfo("text/vtt; charset=utf-8", "vtt", False),
    "docx": FormatInfo(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx", True
    ),
    "pdf": FormatInfo("application/pdf", "pdf", True),
}


def render(doc: ExportDocument, fmt: str, *, include_notes: bool = True) -> bytes:
    """Render to bytes (CPU-bound for DOCX/PDF: call from a worker thread in async code)."""
    if fmt == "txt":
        return render_txt(doc, include_notes=include_notes).encode("utf-8")
    if fmt == "json":
        return render_json(doc, include_notes=include_notes).encode("utf-8")
    if fmt == "srt":
        return render_srt(doc).encode("utf-8")
    if fmt == "vtt":
        return render_vtt(doc).encode("utf-8")
    if fmt == "docx":
        from meetmind.export.word import render_docx

        return render_docx(doc, include_notes=include_notes)
    if fmt == "pdf":
        from meetmind.export.pdf import render_pdf

        return render_pdf(doc, include_notes=include_notes)
    raise ValueError(f"Unknown export format {fmt!r}")


__all__ = [
    "EXPORT_FORMATS",
    "FORMAT_INFO",
    "ExportDocument",
    "ExportFormat",
    "export_filename",
    "render",
]
