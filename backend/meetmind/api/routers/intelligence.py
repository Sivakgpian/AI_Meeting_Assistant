"""Meeting intelligence: notes, action items (per meeting and across meetings), Ask."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select

from meetmind.api.request_info import client_ip
from meetmind.api.routers.meetings import PROCESSING_MESSAGE, ensure_no_active_job, job_out
from meetmind.api.schemas.intelligence import (
    ActionItemListOut,
    ActionItemOut,
    ActionItemUpdate,
    AskRequest,
    IntelligenceOut,
)
from meetmind.api.schemas.meetings import JobOut
from meetmind.audit.service import record_audit
from meetmind.auth.deps import CurrentUser, SessionDep
from meetmind.core.errors import NotFoundError, ValidationError
from meetmind.core.settings import get_settings
from meetmind.db.models import ActionItem, JobKind, Meeting, MeetingIntelligence, User
from meetmind.intelligence import ask, service
from meetmind.intelligence.prompts import meeting_header
from meetmind.intelligence.providers import LLMError, create_provider
from meetmind.intelligence.summarize import PROMPT_OVERHEAD_TOKENS
from meetmind.jobs import queue
from meetmind.meetings.access import (
    get_meeting_for_edit,
    get_meeting_for_view,
    visible_meetings_query,
)
from meetmind.pipeline.stages.intelligence import intelligence_configured

router = APIRouter(tags=["intelligence"])

ASK_MAX_OUTPUT_TOKENS = 1024


async def _items_out(
    session: SessionDep, items: list[ActionItem], meetings: dict[str, Meeting] | None = None
) -> list[ActionItemOut]:
    user_ids = {i.owner_user_id for i in items if i.owner_user_id}
    users = (
        {
            u.id: u.name
            for u in (await session.scalars(select(User).where(User.id.in_(user_ids)))).all()
        }
        if user_ids
        else {}
    )
    out = []
    for item in items:
        meeting = meetings.get(item.meeting_id) if meetings else None
        out.append(
            ActionItemOut.model_validate(item).model_copy(
                update={
                    "owner_user_name": users.get(item.owner_user_id or ""),
                    "meeting_title": meeting.title if meeting else None,
                    "meeting_starts_at": meeting.starts_at if meeting else None,
                }
            )
        )
    return out


async def _intelligence_out(session: SessionDep, row: Any) -> IntelligenceOut:
    items = await service.list_action_items(session, row.id)
    return IntelligenceOut.model_validate(row).model_copy(
        update={"action_items": await _items_out(session, items)}
    )


@router.get("/meetings/{meeting_id}/intelligence", response_model=IntelligenceOut)
async def get_intelligence(
    meeting_id: str, session: SessionDep, user: CurrentUser
) -> IntelligenceOut:
    meeting = await get_meeting_for_view(session, user, meeting_id)
    row = await service.get_current(session, meeting.id)
    if row is None:
        raise NotFoundError("No meeting notes yet")
    return await _intelligence_out(session, row)


@router.post(
    "/meetings/{meeting_id}/intelligence/regenerate", response_model=JobOut, status_code=202
)
async def regenerate(
    meeting_id: str, session: SessionDep, user: CurrentUser, request: Request
) -> JobOut:
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    configured, reason = intelligence_configured(get_settings())
    if not configured:
        raise ValidationError(f"Meeting notes are not available: {reason}")
    await ensure_no_active_job(session, meeting.id, PROCESSING_MESSAGE)
    job = await queue.enqueue(
        session,
        meeting=meeting,
        kind=JobKind.reprocess,
        start_stage="intelligence",
        created_by_user_id=user.id,
    )
    record_audit(
        session,
        action="intelligence.regenerate",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"job_id": job.id},
    )
    return job_out(job)


@router.get("/meetings/{meeting_id}/action-items", response_model=list[ActionItemOut])
async def meeting_action_items(
    meeting_id: str, session: SessionDep, user: CurrentUser
) -> list[ActionItemOut]:
    meeting = await get_meeting_for_view(session, user, meeting_id)
    row = await service.get_current(session, meeting.id)
    if row is None:
        return []
    return await _items_out(session, await service.list_action_items(session, row.id))


@router.patch("/meetings/{meeting_id}/action-items/{item_id}", response_model=ActionItemOut)
async def update_action_item(
    meeting_id: str,
    item_id: str,
    body: ActionItemUpdate,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
) -> ActionItemOut:
    """Anyone who can view the meeting may keep the list current (status, owner, due date)."""
    meeting = await get_meeting_for_view(session, user, meeting_id)
    item = await session.get(ActionItem, item_id)
    if item is None or item.meeting_id != meeting.id:
        raise NotFoundError("Action item not found")
    changes = body.model_dump(exclude_unset=True)
    if body.status is not None:
        item.status = body.status.value
    if body.text is not None:
        item.text = body.text
        await session.flush()
        from meetmind.search.documents import refresh_meeting_search  # Phase 4 search document

        await refresh_meeting_search(session, meeting.id)
    if body.clear_owner:
        item.owner_user_id = None
    elif body.owner_user_id is not None:
        owner = await session.get(User, body.owner_user_id)
        if owner is None or owner.org_id != user.org_id:
            raise ValidationError("Unknown user")
        item.owner_user_id = owner.id
    if body.clear_due:
        item.due_date = None
    elif body.due_date is not None:
        item.due_date = body.due_date
    record_audit(
        session,
        action="action_item.updated",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"item_id": item.id, "changes": {k: str(v) for k, v in changes.items()}},
    )
    await session.flush()
    return (await _items_out(session, [item]))[0]


@router.get("/action-items", response_model=ActionItemListOut)
async def list_action_items(
    session: SessionDep,
    user: CurrentUser,
    status: str | None = Query(default="open"),
    mine: bool = False,
    team_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ActionItemListOut:
    """Action items across every meeting the user may see (current notes only)."""
    visible = visible_meetings_query(user)
    if team_id:
        visible = visible.where(Meeting.team_id == team_id)
    visible_ids = visible.with_only_columns(Meeting.id)
    stmt = (
        select(ActionItem)
        .join(Meeting, Meeting.id == ActionItem.meeting_id)
        .where(ActionItem.meeting_id.in_(visible_ids))
        .where(
            ActionItem.intelligence_id.in_(
                select(MeetingIntelligence.id).where(MeetingIntelligence.is_current.is_(True))
            )
        )
    )
    if status and status != "all":
        stmt = stmt.where(ActionItem.status == status)
    if mine:
        stmt = stmt.where(ActionItem.owner_user_id == user.id)
    total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = list(
        (
            await session.scalars(
                stmt.order_by(Meeting.starts_at.desc(), ActionItem.idx).offset(offset).limit(limit)
            )
        ).all()
    )
    meeting_ids = {r.meeting_id for r in rows}
    meetings = (
        {
            m.id: m
            for m in (
                await session.scalars(select(Meeting).where(Meeting.id.in_(meeting_ids)))
            ).all()
        }
        if meeting_ids
        else {}
    )
    return ActionItemListOut(items=await _items_out(session, rows, meetings), total=int(total or 0))


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/meetings/{meeting_id}/ask")
async def ask_meeting(
    meeting_id: str, body: AskRequest, session: SessionDep, user: CurrentUser, request: Request
) -> StreamingResponse:
    """Server-sent events: `token` chunks, then `done` with the citations, or `error`."""
    meeting = await get_meeting_for_view(session, user, meeting_id)
    settings = get_settings()
    configured, reason = intelligence_configured(settings)
    if not configured:
        raise ValidationError(f"Ask is not available: {reason}")
    loaded = await service.load_lines(session, meeting)
    if not loaded.lines:
        raise NotFoundError("This meeting has no transcript to ask about")
    current = await service.get_current(session, meeting.id)
    overview = (current.payload or {}).get("overview") if current else None
    header = meeting_header(
        meeting.title,
        meeting.starts_at.isoformat(timespec="minutes"),
        meeting.duration_s,
        loaded.speaker_names,
    )
    record_audit(
        session,
        action="meeting.asked",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"chars": len(body.question)},
    )
    await session.commit()
    provider = create_provider(settings)
    budget = max(1000, settings.llm_num_ctx - ASK_MAX_OUTPUT_TOKENS - PROMPT_OVERHEAD_TOKENS)
    duration = meeting.duration_s

    async def events() -> AsyncIterator[str]:
        answer: list[str] = []
        try:
            ok, why = await provider.check()
            if not ok:
                yield _sse("error", {"message": why})
                return
            async for piece in ask.stream_answer(
                provider,
                header=header,
                overview=overview,
                lines=loaded.lines,
                question=body.question,
                budget_tokens=budget,
                max_tokens=ASK_MAX_OUTPUT_TOKENS,
            ):
                answer.append(piece)
                yield _sse("token", {"text": piece})
            citations = ask.parse_citations("".join(answer), duration)
            yield _sse(
                "done",
                {"citations": [{"start_s": c.start_s, "label": c.label} for c in citations]},
            )
        except LLMError as exc:
            yield _sse("error", {"message": str(exc)[:300]})
        finally:
            await provider.aclose()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
