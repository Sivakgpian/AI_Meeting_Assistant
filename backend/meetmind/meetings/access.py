"""Meeting-level authorization."""

from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from meetmind.auth.deps import get_team_role
from meetmind.core.errors import NotFoundError, PermissionDeniedError
from meetmind.db.models import Meeting, TeamMembership, TeamRole, User, Visibility


def visible_meetings_query(user: User) -> Select[Meeting]:
    """Meetings the user may read: org admins see all; others see their own plus team-visible
    meetings of teams they belong to."""
    base = select(Meeting).where(Meeting.org_id == user.org_id)
    if user.is_org_admin:
        return base
    team_ids = select(TeamMembership.team_id).where(TeamMembership.user_id == user.id)
    return base.where(
        or_(
            Meeting.owner_user_id == user.id,
            (Meeting.visibility == Visibility.team.value) & Meeting.team_id.in_(team_ids),
        )
    )


async def can_view(session: AsyncSession, user: User, meeting: Meeting) -> bool:
    if meeting.org_id != user.org_id:
        return False
    if user.is_org_admin or meeting.owner_user_id == user.id:
        return True
    if meeting.visibility == Visibility.team.value and meeting.team_id:
        return await get_team_role(session, user, meeting.team_id) is not None
    return False


async def can_edit(session: AsyncSession, user: User, meeting: Meeting) -> bool:
    if meeting.org_id != user.org_id:
        return False
    if user.is_org_admin or meeting.owner_user_id == user.id:
        return True
    if meeting.team_id:
        return await get_team_role(session, user, meeting.team_id) == TeamRole.team_admin
    return False


async def get_meeting_for_view(session: AsyncSession, user: User, meeting_id: str) -> Meeting:
    meeting = await session.get(Meeting, meeting_id)
    if meeting is None or not await can_view(session, user, meeting):
        raise NotFoundError("Meeting not found")
    return meeting


async def get_meeting_for_edit(session: AsyncSession, user: User, meeting_id: str) -> Meeting:
    meeting = await get_meeting_for_view(session, user, meeting_id)
    if not await can_edit(session, user, meeting):
        raise PermissionDeniedError("You cannot modify this meeting")
    return meeting
