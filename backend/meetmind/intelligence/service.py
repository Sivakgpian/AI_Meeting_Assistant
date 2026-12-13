"""Transcript loading for prompts, evidence verification of the model output, and persistence
of intelligence rows and action items (with status carried over on regeneration)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.db.models import (
    ActionItem,
    IntelligenceStatus,
    Meeting,
    MeetingIntelligence,
    MeetingSpeaker,
    TranscriptSegment,
    TranscriptVersion,
)
from meetmind.intelligence.evidence import verify_quote
from meetmind.intelligence.prompts import PROMPT_VERSION
from meetmind.intelligence.schemas import (
    ActionItemPayload,
    DecisionPayload,
    Evidence,
    MeetingIntelligenceLLM,
    MeetingIntelligencePayload,
    OutlinePayload,
    QuestionPayload,
    SpeakerSummaryPayload,
    TopicPayload,
    VerificationStats,
)
from meetmind.intelligence.transcript import Line, TranscriptIndex, parse_mmss
from meetmind.meetings.speakers import load_speakers

if TYPE_CHECKING:
    from meetmind.intelligence.summarize import SummaryRun

SPEAKER_MATCH_THRESHOLD = 85.0
CARRY_OVER_THRESHOLD = 90.0


@dataclass(slots=True)
class LoadedTranscript:
    version: TranscriptVersion | None
    lines: list[Line]
    index: TranscriptIndex
    speakers_by_name: dict[str, MeetingSpeaker] = field(default_factory=dict)

    @property
    def speaker_names(self) -> list[str]:
        return list(self.speakers_by_name)


async def current_version_id(session: AsyncSession, meeting_id: str) -> str | None:
    return await session.scalar(
        select(TranscriptVersion.id).where(
            TranscriptVersion.meeting_id == meeting_id, TranscriptVersion.is_current.is_(True)
        )
    )


async def get_current(session: AsyncSession, meeting_id: str) -> MeetingIntelligence | None:
    return await session.scalar(
        select(MeetingIntelligence)
        .where(
            MeetingIntelligence.meeting_id == meeting_id,
            MeetingIntelligence.is_current.is_(True),
        )
        .order_by(MeetingIntelligence.created_at.desc())
        .limit(1)
    )


async def list_action_items(session: AsyncSession, intelligence_id: str) -> list[ActionItem]:
    rows = await session.scalars(
        select(ActionItem)
        .where(ActionItem.intelligence_id == intelligence_id)
        .order_by(ActionItem.idx)
    )
    return list(rows.all())


async def load_lines(session: AsyncSession, meeting: Meeting) -> LoadedTranscript:
    """Current transcript as speaker-labelled lines (merges resolved, names as displayed)."""
    version = await session.scalar(
        select(TranscriptVersion).where(
            TranscriptVersion.meeting_id == meeting.id, TranscriptVersion.is_current.is_(True)
        )
    )
    if version is None:
        return LoadedTranscript(None, [], TranscriptIndex([]))
    resolved = await load_speakers(session, meeting.id)
    speakers_by_name: dict[str, MeetingSpeaker] = {}
    for row in resolved.rows:
        target = resolved.by_key[row.key]
        speakers_by_name.setdefault(target.display_name, target)
    segments = await session.execute(
        select(
            TranscriptSegment.idx,
            TranscriptSegment.start_s,
            TranscriptSegment.end_s,
            TranscriptSegment.speaker_key,
            TranscriptSegment.text,
        )
        .where(TranscriptSegment.version_id == version.id)
        .order_by(TranscriptSegment.idx)
    )
    lines: list[Line] = []
    for idx, start_s, end_s, key, text in segments.all():
        if not text or not text.strip():
            continue
        resolved_row = resolved.by_key.get(key or "")
        name = resolved_row.display_name if resolved_row else (key or "Speaker")
        lines.append(Line(idx, float(start_s), float(end_s), name, text.strip()))
    return LoadedTranscript(version, lines, TranscriptIndex(lines), speakers_by_name)


def match_speaker(
    name: str | None, speakers_by_name: dict[str, MeetingSpeaker]
) -> MeetingSpeaker | None:
    """The meeting speaker a model-written name refers to (exact, then fuzzy)."""
    if not name:
        return None
    wanted = name.strip().casefold()
    for display, row in speakers_by_name.items():
        if display.casefold() == wanted:
            return row
    best: tuple[float, MeetingSpeaker | None] = (0.0, None)
    for display, row in speakers_by_name.items():
        score = fuzz.ratio(wanted, display.casefold())
        if score > best[0]:
            best = (score, row)
    return best[1] if best[0] >= SPEAKER_MATCH_THRESHOLD else None


def _time(value: str | None, duration_s: float | None) -> float | None:
    seconds = parse_mmss(value)
    if seconds is None:
        return None
    if duration_s and seconds > duration_s:
        return None
    return float(seconds)


def build_payload(
    result: MeetingIntelligenceLLM, loaded: LoadedTranscript, duration_s: float | None
) -> MeetingIntelligencePayload:
    """Verify every quote against the transcript and resolve times; nothing is dropped, but
    unsupported evidence is flagged so the UI can show it as unverified."""
    stats = VerificationStats()

    def evidence(quote: str) -> Evidence:
        match = verify_quote(quote, loaded.index)
        if match.verified:
            stats.verified += 1
        else:
            stats.unverified += 1
        return Evidence(
            quote=quote.strip(),
            start_s=match.start_s,
            end_s=match.end_s,
            verified=match.verified,
            score=match.score,
        )

    speaker_summaries = []
    for item in result.speaker_summaries:
        row = match_speaker(item.speaker, loaded.speakers_by_name)
        speaker_summaries.append(
            SpeakerSummaryPayload(
                speaker=row.display_name if row else item.speaker,
                speaker_id=row.id if row else None,
                summary=item.summary,
            )
        )
    return MeetingIntelligencePayload(
        suggested_title=result.suggested_title.strip(),
        meeting_type=result.meeting_type,
        overview=result.overview.strip(),
        key_points=[k.strip() for k in result.key_points if k.strip()],
        outline=[
            OutlinePayload(title=o.title.strip(), start_s=_time(o.time, duration_s))
            for o in result.outline
            if o.title.strip()
        ],
        decisions=[
            DecisionPayload(text=d.text.strip(), evidence=evidence(d.evidence_quote))
            for d in result.decisions
            if d.text.strip()
        ],
        action_items=[
            ActionItemPayload(
                text=a.text.strip(),
                owner=(a.owner or "").strip() or None,
                due=(a.due or "").strip() or None,
                evidence=evidence(a.evidence_quote),
            )
            for a in result.action_items
            if a.text.strip()
        ],
        questions=[
            QuestionPayload(
                question=q.question.strip(),
                answer=(q.answer or "").strip() or None,
                asked_by=(q.asked_by or "").strip() or None,
                evidence=evidence(q.evidence_quote),
            )
            for q in result.questions
            if q.question.strip()
        ],
        topics=[
            TopicPayload(
                title=t.title.strip(),
                summary=t.summary.strip(),
                start_s=_time(t.start_time, duration_s),
            )
            for t in result.topics
            if t.title.strip()
        ],
        keywords=[k.strip() for k in result.keywords if k.strip()][:30],
        speaker_summaries=speaker_summaries,
        verification=stats,
    )


async def persist(
    session: AsyncSession,
    *,
    meeting: Meeting,
    version: TranscriptVersion,
    payload: MeetingIntelligencePayload,
    run: SummaryRun,
    provider_name: str,
    model: str,
    loaded: LoadedTranscript,
) -> MeetingIntelligence:
    previous = await get_current(session, meeting.id)
    old_items = await list_action_items(session, previous.id) if previous else []
    if previous is not None:
        previous.is_current = False
    row = MeetingIntelligence(
        meeting_id=meeting.id,
        version_id=version.id,
        is_current=True,
        status=IntelligenceStatus.ok,
        provider=provider_name,
        model=model,
        prompt_version=PROMPT_VERSION,
        payload=payload.model_dump(),
        tokens_in=run.tokens_in,
        tokens_out=run.tokens_out,
        llm_calls=run.calls,
        chunks=run.chunks,
        duration_s=run.duration_s,
        verified_count=payload.verification.verified,
        unverified_count=payload.verification.unverified,
    )
    session.add(row)
    await session.flush()
    for idx, item in enumerate(payload.action_items):
        speaker = match_speaker(item.owner, loaded.speakers_by_name)
        carried = _carry_over(item.text, old_items)
        session.add(
            ActionItem(
                org_id=meeting.org_id,
                meeting_id=meeting.id,
                intelligence_id=row.id,
                idx=idx,
                text=item.text,
                owner_name=item.owner,
                owner_speaker_id=speaker.id if speaker else None,
                owner_user_id=(
                    carried.owner_user_id
                    if carried and carried.owner_user_id
                    else (speaker.user_id if speaker else None)
                ),
                due_text=item.due,
                due_date=carried.due_date if carried else None,
                status=carried.status if carried else "open",
                evidence_quote=item.evidence.quote,
                evidence_start_s=item.evidence.start_s,
                evidence_end_s=item.evidence.end_s,
                verified=item.evidence.verified,
            )
        )
    await session.flush()
    from meetmind.search.documents import refresh_meeting_search  # Phase 4 search document

    await refresh_meeting_search(session, meeting.id)
    return row


def _carry_over(text: str, old_items: list[ActionItem]) -> ActionItem | None:
    """The previous run's item this one restates, so user-set status/owner/due survive."""
    best: tuple[float, ActionItem | None] = (0.0, None)
    for old in old_items:
        score = fuzz.ratio(text.casefold(), old.text.casefold())
        if score > best[0]:
            best = (score, old)
    return best[1] if best[0] >= CARRY_OVER_THRESHOLD else None
