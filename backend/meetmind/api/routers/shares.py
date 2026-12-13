"""Share links (Phase 7): management under a meeting, and the public read-only view."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from meetmind.api.request_info import client_ip, user_agent
from meetmind.api.schemas.common import Message
from meetmind.api.schemas.enterprise import (
    SharedMeetingOut,
    ShareLinkCreate,
    ShareLinkCreated,
    ShareLinkOut,
)
from meetmind.audit.service import record_audit
from meetmind.auth.deps import CurrentUser, SessionDep
from meetmind.auth.rate_limit import RateLimited
from meetmind.core.errors import NotFoundError
from meetmind.db.base import utcnow
from meetmind.db.models import ShareLink, User
from meetmind.meetings.access import get_meeting_for_edit
from meetmind.sharing import service

router = APIRouter(tags=["shares"])


async def _links_out(session: SessionDep, links: list[ShareLink]) -> list[ShareLinkOut]:
    creator_ids = {link.created_by_user_id for link in links if link.created_by_user_id}
    names = (
        {
            u.id: u.name
            for u in (await session.scalars(select(User).where(User.id.in_(creator_ids))))
        }
        if creator_ids
        else {}
    )
    return [
        ShareLinkOut.model_validate(link).model_copy(
            update={
                "created_by_name": names.get(link.created_by_user_id or ""),
                "active": service.share_is_active(link),
            }
        )
        for link in links
    ]


@router.get("/meetings/{meeting_id}/shares", response_model=list[ShareLinkOut])
async def list_shares(
    meeting_id: str, session: SessionDep, user: CurrentUser
) -> list[ShareLinkOut]:
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    rows = await session.scalars(
        select(ShareLink)
        .where(ShareLink.meeting_id == meeting.id)
        .order_by(ShareLink.created_at.desc())
    )
    return await _links_out(session, list(rows.all()))


@router.post("/meetings/{meeting_id}/shares", response_model=ShareLinkCreated, status_code=201)
async def create_share(
    meeting_id: str,
    body: ShareLinkCreate,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
) -> ShareLinkCreated:
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    created = await service.create_share(
        session,
        meeting=meeting,
        created_by_user_id=user.id,
        expires_in_days=body.expires_in_days,
        include_transcript=body.include_transcript,
        include_notes=body.include_notes,
        include_audio=body.include_audio,
    )
    record_audit(
        session,
        action="share.created",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={
            "share_id": created.link.id,
            "expires_at": created.link.expires_at.isoformat(),
            "transcript": body.include_transcript,
            "notes": body.include_notes,
            "audio": body.include_audio,
        },
    )
    out = (await _links_out(session, [created.link]))[0]
    return ShareLinkCreated(**out.model_dump(), url=created.url, token=created.token)


@router.delete("/meetings/{meeting_id}/shares/{share_id}", response_model=Message)
async def revoke_share(
    meeting_id: str, share_id: str, session: SessionDep, user: CurrentUser, request: Request
) -> Message:
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    link = await session.get(ShareLink, share_id)
    if link is None or link.meeting_id != meeting.id:
        raise NotFoundError("Share link not found")
    if link.revoked_at is None:
        link.revoked_at = utcnow()
        record_audit(
            session,
            action="share.revoked",
            org_id=user.org_id,
            actor_user_id=user.id,
            target_type="meeting",
            target_id=meeting.id,
            ip=client_ip(request),
            meta={"share_id": link.id},
        )
    return Message(message="Share link revoked")


@router.get(
    "/share/{token}",
    response_model=SharedMeetingOut,
    dependencies=[RateLimited("share_view", 60, 60)],
)
async def view_share(
    token: str, session: SessionDep, request: Request, response: Response
) -> SharedMeetingOut:
    """Public, unauthenticated. Every successful view is audited."""
    link = await service.resolve_share(session, token)
    view = await service.shared_meeting_view(session, link)
    record_audit(
        session,
        action="share.viewed",
        org_id=link.org_id,
        actor_user_id=None,
        target_type="meeting",
        target_id=link.meeting_id,
        ip=client_ip(request),
        meta={"share_id": link.id, "user_agent": user_agent(request)},
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return view
