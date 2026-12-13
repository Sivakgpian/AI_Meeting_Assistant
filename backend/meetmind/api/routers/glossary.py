"""Glossary (custom vocabulary) API.

Scopes: a term with `team_id = null` is organisation-wide and applies to every meeting; a team
term applies to that team's meetings. Everyone in the organisation reads organisation-wide
terms, team members read their team's terms. Org admins edit everything, team admins edit their
team's terms.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from meetmind.api.request_info import client_ip
from meetmind.api.schemas.common import Message
from meetmind.api.schemas.glossary import (
    GlossaryImport,
    GlossaryImportResult,
    GlossaryList,
    GlossaryTermCreate,
    GlossaryTermOut,
    GlossaryTermUpdate,
)
from meetmind.audit.service import record_audit
from meetmind.auth.deps import CurrentUser, SessionDep, get_team_for_user
from meetmind.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from meetmind.db.models import GlossaryTerm, Team, TeamMembership, TeamRole, User
from meetmind.glossary.service import clean_aliases, clean_term, parse_import_csv

router = APIRouter(prefix="/glossary", tags=["glossary"])


async def _roles(session: SessionDep, user: User) -> dict[str, TeamRole]:
    rows = await session.execute(
        select(TeamMembership.team_id, TeamMembership.role).where(TeamMembership.user_id == user.id)
    )
    return {team_id: TeamRole(role) for team_id, role in rows.tuples().all()}


def _can_edit(user: User, roles: dict[str, TeamRole], team_id: str | None) -> bool:
    if user.is_org_admin:
        return True
    return team_id is not None and roles.get(team_id) == TeamRole.team_admin


def _can_read(user: User, roles: dict[str, TeamRole], team_id: str | None) -> bool:
    return user.is_org_admin or team_id is None or team_id in roles


async def _check_scope(session: SessionDep, user: User, team_id: str | None) -> None:
    """Raise unless `user` may add or change terms in this scope."""
    if team_id is not None:
        await get_team_for_user(session, user, team_id)  # 404 for other organisations' teams
    if not _can_edit(user, await _roles(session, user), team_id):
        raise PermissionDeniedError(
            "Only org admins edit organisation-wide terms"
            if team_id is None
            else "Team admin required to edit this team's glossary"
        )


async def _get_term(session: SessionDep, user: User, term_id: str) -> GlossaryTerm:
    row = await session.get(GlossaryTerm, term_id)
    if row is None or row.org_id != user.org_id:
        raise NotFoundError("Glossary term not found")
    if not _can_read(user, await _roles(session, user), row.team_id):
        raise NotFoundError("Glossary term not found")
    return row


async def _duplicate(
    session: SessionDep, org_id: str, team_id: str | None, term: str, exclude_id: str | None
) -> GlossaryTerm | None:
    stmt = select(GlossaryTerm).where(
        GlossaryTerm.org_id == org_id,
        GlossaryTerm.team_id.is_(None) if team_id is None else GlossaryTerm.team_id == team_id,
        func.lower(GlossaryTerm.term) == term.lower(),
    )
    if exclude_id:
        stmt = stmt.where(GlossaryTerm.id != exclude_id)
    return await session.scalar(stmt)


async def _out(session: SessionDep, row: GlossaryTerm, can_edit: bool) -> GlossaryTermOut:
    team_name = await session.scalar(select(Team.name).where(Team.id == row.team_id))
    return GlossaryTermOut(
        id=row.id,
        term=row.term,
        aliases=[str(a) for a in (row.aliases or [])],
        case_sensitive=row.case_sensitive,
        team_id=row.team_id,
        team_name=team_name,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        can_edit=can_edit,
    )


@router.get("", response_model=GlossaryList)
async def list_terms(
    session: SessionDep,
    user: CurrentUser,
    scope: Literal["all", "org", "team"] = "all",
    team_id: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
) -> GlossaryList:
    """Terms the caller can read. `scope=org` only organisation-wide terms, `scope=team` with
    `team_id` only that team's terms."""
    roles = await _roles(session, user)
    stmt = select(GlossaryTerm, Team.name).outerjoin(Team, Team.id == GlossaryTerm.team_id)
    stmt = stmt.where(GlossaryTerm.org_id == user.org_id)
    if scope == "org":
        stmt = stmt.where(GlossaryTerm.team_id.is_(None))
    elif scope == "team":
        if not team_id:
            raise ValidationError("team_id is required for scope=team")
        await get_team_for_user(session, user, team_id)
        if not _can_read(user, roles, team_id):
            raise PermissionDeniedError("Not a member of this team")
        stmt = stmt.where(GlossaryTerm.team_id == team_id)
    elif not user.is_org_admin:
        stmt = stmt.where(
            or_(GlossaryTerm.team_id.is_(None), GlossaryTerm.team_id.in_(list(roles)))
        )
    if q and q.strip():
        needle = f"%{q.strip().lower()}%"
        stmt = stmt.where(func.lower(GlossaryTerm.term).like(needle))
    rows = (await session.execute(stmt.order_by(func.lower(GlossaryTerm.term)))).tuples().all()
    items = [
        GlossaryTermOut(
            id=row.id,
            term=row.term,
            aliases=[str(a) for a in (row.aliases or [])],
            case_sensitive=row.case_sensitive,
            team_id=row.team_id,
            team_name=team_name,
            created_by_user_id=row.created_by_user_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
            can_edit=_can_edit(user, roles, row.team_id),
        )
        for row, team_name in rows
    ]
    if user.is_org_admin:
        editable = list(
            (await session.scalars(select(Team.id).where(Team.org_id == user.org_id))).all()
        )
    else:
        editable = [t for t, r in roles.items() if r == TeamRole.team_admin]
    return GlossaryList(items=items, can_edit_org=user.is_org_admin, editable_team_ids=editable)


@router.post("", response_model=GlossaryTermOut, status_code=201)
async def create_term(
    body: GlossaryTermCreate, session: SessionDep, user: CurrentUser, request: Request
) -> GlossaryTermOut:
    await _check_scope(session, user, body.team_id)
    term = clean_term(body.term)
    if await _duplicate(session, user.org_id, body.team_id, term, None):
        raise ConflictError(f"'{term}' is already in this glossary")
    row = GlossaryTerm(
        org_id=user.org_id,
        team_id=body.team_id,
        term=term,
        aliases=clean_aliases(body.aliases, term),
        case_sensitive=body.case_sensitive,
        created_by_user_id=user.id,
    )
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as exc:  # concurrent insert of the same spelling
        raise ConflictError(f"'{term}' is already in this glossary") from exc
    record_audit(
        session,
        action="glossary.term_created",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="glossary_term",
        target_id=row.id,
        ip=client_ip(request),
        meta={"term": term, "team_id": body.team_id, "aliases": len(row.aliases)},
    )
    await session.flush()
    await session.refresh(row)
    return await _out(session, row, True)


@router.patch("/{term_id}", response_model=GlossaryTermOut)
async def update_term(
    term_id: str,
    body: GlossaryTermUpdate,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
) -> GlossaryTermOut:
    row = await _get_term(session, user, term_id)
    await _check_scope(session, user, row.team_id)
    changes: dict[str, object] = {}
    if body.term is not None:
        term = clean_term(body.term)
        if term != row.term:
            if await _duplicate(session, user.org_id, row.team_id, term, row.id):
                raise ConflictError(f"'{term}' is already in this glossary")
            changes["term"] = {"from": row.term, "to": term}
            row.term = term
    if body.aliases is not None:
        aliases = clean_aliases(body.aliases, row.term)
        if aliases != list(row.aliases or []):
            changes["aliases"] = len(aliases)
            row.aliases = aliases
    elif "term" in changes:
        row.aliases = clean_aliases([str(a) for a in row.aliases or []], row.term)
    if body.case_sensitive is not None and body.case_sensitive != row.case_sensitive:
        changes["case_sensitive"] = body.case_sensitive
        row.case_sensitive = body.case_sensitive
    if changes:
        try:
            await session.flush()
        except IntegrityError as exc:
            raise ConflictError(f"'{row.term}' is already in this glossary") from exc
        record_audit(
            session,
            action="glossary.term_updated",
            org_id=user.org_id,
            actor_user_id=user.id,
            target_type="glossary_term",
            target_id=row.id,
            ip=client_ip(request),
            meta={"term": row.term, "team_id": row.team_id, **changes},
        )
        await session.flush()
        await session.refresh(row)
    return await _out(session, row, True)


@router.delete("/{term_id}", response_model=Message)
async def delete_term(
    term_id: str, session: SessionDep, user: CurrentUser, request: Request
) -> Message:
    row = await _get_term(session, user, term_id)
    await _check_scope(session, user, row.team_id)
    record_audit(
        session,
        action="glossary.term_deleted",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="glossary_term",
        target_id=row.id,
        ip=client_ip(request),
        meta={"term": row.term, "team_id": row.team_id},
    )
    await session.delete(row)
    await session.flush()
    return Message(message="Term deleted")


@router.post("/import", response_model=GlossaryImportResult)
async def import_terms(
    body: GlossaryImport, session: SessionDep, user: CurrentUser, request: Request
) -> GlossaryImportResult:
    """Bulk add from CSV text (`term,aliases,case_sensitive`, aliases separated by `|` or `;`).
    Existing terms (same spelling, any case) get the new aliases merged in."""
    await _check_scope(session, user, body.team_id)
    rows, errors = parse_import_csv(body.csv)
    created = updated = unchanged = 0
    seen: dict[str, GlossaryTerm] = {}
    for item in rows:
        key = item.term.lower()
        existing = seen.get(key) or await _duplicate(
            session, user.org_id, body.team_id, item.term, None
        )
        if existing is None:
            row = GlossaryTerm(
                org_id=user.org_id,
                team_id=body.team_id,
                term=item.term,
                aliases=item.aliases,
                case_sensitive=bool(item.case_sensitive),
                created_by_user_id=user.id,
            )
            session.add(row)
            seen[key] = row
            created += 1
            continue
        merged = clean_aliases(
            [*(str(a) for a in existing.aliases or []), *item.aliases], existing.term
        )
        flag = existing.case_sensitive if item.case_sensitive is None else item.case_sensitive
        if merged != list(existing.aliases or []) or flag != existing.case_sensitive:
            existing.aliases = merged
            existing.case_sensitive = flag
            updated += 1
        else:
            unchanged += 1
        seen[key] = existing
    try:
        await session.flush()
    except IntegrityError as exc:
        raise ConflictError("Another import changed this glossary at the same time; retry") from exc
    record_audit(
        session,
        action="glossary.imported",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="glossary",
        target_id=body.team_id,
        ip=client_ip(request),
        meta={
            "team_id": body.team_id,
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "errors": len(errors),
        },
    )
    return GlossaryImportResult(
        created=created, updated=updated, unchanged=unchanged, errors=errors[:100]
    )
