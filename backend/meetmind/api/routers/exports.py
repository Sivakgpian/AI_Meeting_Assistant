"""Phase 4: meeting exports (TXT, JSON, SRT, VTT, DOCX, PDF) as audited downloads."""

from __future__ import annotations

from collections.abc import Iterator
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from meetmind.api.request_info import client_ip
from meetmind.audit.service import record_audit
from meetmind.auth.deps import CurrentUser, SessionDep
from meetmind.core.errors import NotFoundError
from meetmind.export import FORMAT_INFO, ExportFormat, export_filename, render
from meetmind.export.loader import load_export_document
from meetmind.meetings.access import get_meeting_for_view

router = APIRouter(tags=["exports"])

CHUNK = 64 * 1024


def content_disposition(filename: str) -> str:
    """RFC 6266: an ASCII fallback plus the UTF-8 `filename*` form."""
    fallback = (
        filename.encode("ascii", "replace").decode("ascii").replace('"', "").replace("?", "_")
    )
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename)}"


def _chunks(data: bytes) -> Iterator[bytes]:
    for start in range(0, len(data), CHUNK):
        yield data[start : start + CHUNK]


@router.get("/meetings/{meeting_id}/export")
async def export_meeting(
    meeting_id: str,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
    format: ExportFormat = Query(description="txt, json, srt, vtt, docx or pdf"),
    version: str | None = Query(default=None, description="Transcript version id; default current"),
    notes: bool = Query(default=True, description="Include the meeting notes (txt/json/docx/pdf)"),
) -> StreamingResponse:
    meeting = await get_meeting_for_view(session, user, meeting_id)
    doc = await load_export_document(session, meeting, version_id=version)
    info = FORMAT_INFO[format]
    if not doc.segments and not (info.uses_notes and notes and doc.notes is not None):
        raise NotFoundError("This meeting has no transcript to export yet")
    content = await run_in_threadpool(render, doc, format, include_notes=notes)
    filename = export_filename(doc, info.extension)
    record_audit(
        session,
        action="meeting.exported",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={
            "format": format,
            "version_id": doc.version_id,
            "notes": bool(notes and info.uses_notes and doc.notes is not None),
            "bytes": len(content),
        },
    )
    await session.commit()
    return StreamingResponse(
        _chunks(content),
        media_type=info.media_type,
        headers={
            "Content-Disposition": content_disposition(filename),
            "Content-Length": str(len(content)),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
