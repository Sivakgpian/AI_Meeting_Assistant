"""Build an `ExportDocument` for a meeting from the database (speaker merges resolved, names as
displayed, notes from the current intelligence with user-maintained action item state)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.core.errors import NotFoundError
from meetmind.db.base import utcnow
from meetmind.db.models import (
    ActionItem,
    Meeting,
    MeetingIntelligence,
    Team,
    TranscriptSegment,
    TranscriptVersion,
    TranscriptWord,
    User,
)
from meetmind.export.model import (
    ExportActionItem,
    ExportDocument,
    ExportNotes,
    ExportQuestion,
    ExportSegment,
    ExportSpeaker,
    ExportWord,
)
from meetmind.meetings.speakers import aggregate, load_speakers


async def load_export_document(
    session: AsyncSession, meeting: Meeting, *, version_id: str | None = None
) -> ExportDocument:
    stmt = select(TranscriptVersion).where(TranscriptVersion.meeting_id == meeting.id)
    stmt = (
        stmt.where(TranscriptVersion.id == version_id)
        if version_id
        else stmt.where(TranscriptVersion.is_current.is_(True))
    )
    version = await session.scalar(stmt)
    if version_id and version is None:
        raise NotFoundError("Version not found")

    resolved = await load_speakers(session, meeting.id)
    totals = aggregate(resolved)
    roots = [r for r in resolved.rows if resolved.by_key[r.key].id == r.id]
    speakers = [
        ExportSpeaker(
            id=r.id,
            name=r.display_name,
            user_name=resolved.users[r.user_id].name if r.user_id in resolved.users else None,
            talk_time_s=float(totals.get(r.id, {}).get("talk_time_s", 0.0)),
            word_count=int(totals.get(r.id, {}).get("word_count", 0)),
        )
        for r in roots
    ]

    segments: list[ExportSegment] = []
    if version is not None:
        seg_rows = (
            await session.execute(
                select(
                    TranscriptSegment.id,
                    TranscriptSegment.idx,
                    TranscriptSegment.start_s,
                    TranscriptSegment.end_s,
                    TranscriptSegment.text,
                    TranscriptSegment.speaker_key,
                    TranscriptSegment.has_overlap,
                )
                .where(TranscriptSegment.version_id == version.id)
                .order_by(TranscriptSegment.idx)
            )
        ).all()
        words: dict[str, list[ExportWord]] = {}
        word_rows = await session.execute(
            select(
                TranscriptWord.segment_id,
                TranscriptWord.start_s,
                TranscriptWord.end_s,
                TranscriptWord.text,
                TranscriptWord.confidence,
            )
            .where(TranscriptWord.version_id == version.id)
            .order_by(TranscriptWord.idx)
        )
        for seg_id, start_s, end_s, text, conf in word_rows.all():
            words.setdefault(seg_id, []).append(ExportWord(start_s, end_s, text, conf))
        for seg_id, idx, start_s, end_s, text, key, overlap in seg_rows:
            row = resolved.by_key.get(key or "")
            segments.append(
                ExportSegment(
                    idx=idx,
                    start_s=float(start_s),
                    end_s=float(end_s),
                    text=text or "",
                    speaker=row.display_name if row else key,
                    speaker_id=row.id if row else None,
                    has_overlap=bool(overlap),
                    words=words.get(seg_id, []),
                )
            )

    participants: list[str] = []
    seen: set[str] = set()
    by_id = {s.id: s for s in speakers}
    for seg in segments:
        if seg.speaker_id and seg.speaker_id not in seen and seg.speaker_id in by_id:
            seen.add(seg.speaker_id)
            sp = by_id[seg.speaker_id]
            label = sp.name
            if sp.user_name and sp.user_name.casefold() not in sp.name.casefold():
                label = f"{sp.name} ({sp.user_name})"
            participants.append(label)
    if not participants:
        participants = [s.name for s in speakers]

    notes, payload = await _load_notes(session, meeting.id)
    team_name = None
    if meeting.team_id:
        team = await session.get(Team, meeting.team_id)
        team_name = team.name if team else None
    return ExportDocument(
        meeting_id=meeting.id,
        title=meeting.title,
        starts_at=meeting.starts_at,
        duration_s=meeting.duration_s,
        platform=meeting.platform,
        team_name=team_name,
        participants=participants,
        speakers=speakers,
        segments=segments,
        version_id=version.id if version else None,
        version_kind=version.kind if version else None,
        language=meeting.language,
        notes=notes,
        notes_payload=payload,
        generated_at=utcnow(),
    )


async def _load_notes(
    session: AsyncSession, meeting_id: str
) -> tuple[ExportNotes | None, dict | None]:
    intel = await session.scalar(
        select(MeetingIntelligence)
        .where(
            MeetingIntelligence.meeting_id == meeting_id,
            MeetingIntelligence.is_current.is_(True),
            MeetingIntelligence.status == "ok",
        )
        .order_by(MeetingIntelligence.created_at.desc())
        .limit(1)
    )
    if intel is None:
        return None, None
    payload = dict(intel.payload or {})
    items = list(
        (
            await session.scalars(
                select(ActionItem)
                .where(ActionItem.intelligence_id == intel.id)
                .order_by(ActionItem.idx)
            )
        ).all()
    )
    owner_ids = {i.owner_user_id for i in items if i.owner_user_id}
    owners = (
        {u.id: u.name for u in (await session.scalars(select(User).where(User.id.in_(owner_ids))))}
        if owner_ids
        else {}
    )
    action_items = [
        ExportActionItem(
            text=i.text,
            owner=owners.get(i.owner_user_id or "") or i.owner_name,
            due=i.due_date.isoformat() if i.due_date else i.due_text,
            status=i.status,
        )
        for i in items
        if i.status != "dismissed"
    ]
    notes = ExportNotes(
        overview=str(payload.get("overview") or "").strip(),
        key_points=[str(p) for p in payload.get("key_points") or [] if str(p).strip()],
        decisions=[
            str(d.get("text") or "")
            for d in payload.get("decisions") or []
            if isinstance(d, dict) and str(d.get("text") or "").strip()
        ],
        action_items=action_items,
        questions=[
            ExportQuestion(
                question=str(q.get("question") or ""),
                answer=q.get("answer") or None,
                asked_by=q.get("asked_by") or None,
            )
            for q in payload.get("questions") or []
            if isinstance(q, dict) and str(q.get("question") or "").strip()
        ],
        provider=intel.provider,
        model=intel.model,
    )
    return notes, payload
