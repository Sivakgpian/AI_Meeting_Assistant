"""Transcript version management: write ASR output, derive user-edited versions, switch current."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Integer, String, column, delete, insert, select, update, values
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from meetmind.alignment.assign import Turn
from meetmind.asr.segmenter import Segment
from meetmind.asr.types import Word
from meetmind.core.errors import NotFoundError
from meetmind.core.ids import ID_LENGTH, new_id
from meetmind.db.models import (
    Meeting,
    TranscriptKind,
    TranscriptSegment,
    TranscriptVersion,
    TranscriptWord,
)


async def _clear_current(session: AsyncSession, meeting_id: str) -> None:
    await session.execute(
        update(TranscriptVersion)
        .where(TranscriptVersion.meeting_id == meeting_id, TranscriptVersion.is_current.is_(True))
        .values(is_current=False)
    )


async def write_asr_version(
    session: AsyncSession,
    *,
    meeting: Meeting,
    segments: list[Segment],
    asr_backend: str,
    asr_model: str,
    config: dict[str, Any],
    stats: dict[str, Any],
) -> TranscriptVersion:
    """Persist a fresh `asr_raw` version and make it current. Old versions stay for history."""
    await _clear_current(session, meeting.id)
    version = TranscriptVersion(
        id=new_id(),
        meeting_id=meeting.id,
        kind=TranscriptKind.asr_raw,
        is_current=True,
        asr_backend=asr_backend,
        asr_model=asr_model,
        config=config,
        stats=stats,
    )
    session.add(version)
    await session.flush()
    word_rows: list[dict[str, Any]] = []
    word_idx = 0
    for idx, seg in enumerate(segments):
        seg_id = new_id()
        session.add(
            TranscriptSegment(
                id=seg_id,
                version_id=version.id,
                idx=idx,
                start_s=seg.start,
                end_s=seg.end,
                text=seg.text,
                channel=seg.channel,
                confidence=_mean_conf(seg),
            )
        )
        for w in seg.words:
            word_rows.append(
                {
                    "version_id": version.id,
                    "segment_id": seg_id,
                    "idx": word_idx,
                    "start_s": w.start,
                    "end_s": w.end,
                    "text": w.text[:200],
                    "confidence": w.confidence,
                    "channel": w.channel,
                }
            )
            word_idx += 1
    await session.flush()
    if word_rows:
        await session.execute(insert(TranscriptWord), word_rows)
    version.stats = {**stats, "segments": len(segments), "words": word_idx}
    await session.flush()
    return version


def _mean_conf(seg: Segment) -> float | None:
    confs = [w.confidence for w in seg.words if w.confidence is not None]
    return round(sum(confs) / len(confs), 4) if confs else None


async def resegment_version(
    session: AsyncSession,
    version: TranscriptVersion,
    turns: Sequence[Turn],
    word_idx: Sequence[int],
) -> None:
    """Replace a version's segments with speaker turns, keeping every word row (and its
    timestamps/text) intact. `turns[i].words` are the Word objects built from the version's words
    in idx order; `word_idx[j]` is the DB idx of the j-th such word.

    Everything runs as bulk statements with `synchronize_session=False`: the ORM "evaluate"
    strategy would otherwise test every loaded TranscriptWord against each UPDATE's predicate
    (O(turns x words)). Any TranscriptWord instances already in the session are therefore not
    refreshed; callers treat them as read-only input, which the align stage does.
    """
    index_of = {id(w): word_idx[j] for j, w in enumerate(_flatten_words(turns))}
    # New segments are inserted in a temporary idx space so they never collide with the old
    # ones under the (version_id, idx) unique constraint; the old rows are deleted and the new
    # ones shifted down only once every word points at its new segment.
    offset = 1_000_000
    new_segments: list[TranscriptSegment] = []
    spans: list[tuple[str, int, int]] = []  # (segment_id, first word idx, last word idx)
    for i, turn in enumerate(turns):
        seg = TranscriptSegment(
            id=new_id(),
            version_id=version.id,
            idx=offset + i,
            start_s=round(turn.start, 3),
            end_s=round(turn.end, 3),
            text=turn.text,
            speaker_key=turn.speaker,
            channel=turn.channel,
            has_overlap=turn.has_overlap,
            confidence=_mean_conf_words(turn.words),
        )
        session.add(seg)
        new_segments.append(seg)
        idxs = [index_of[id(w)] for w in turn.words]
        spans.append((seg.id, min(idxs), max(idxs)))
    await session.flush()
    if spans:
        # One UPDATE ... FROM (VALUES ...) round trip for all turns. Values are rendered inline
        # (ULIDs and ints) so a long meeting cannot exceed the driver's bind-parameter limit.
        span_table = values(
            column("segment_id", String(ID_LENGTH)),
            column("lo_idx", Integer),
            column("hi_idx", Integer),
            name="spans",
            literal_binds=True,
        ).data(spans)
        await session.execute(
            update(TranscriptWord)
            .where(
                TranscriptWord.version_id == version.id,
                TranscriptWord.idx.between(span_table.c.lo_idx, span_table.c.hi_idx),
            )
            .values(segment_id=span_table.c.segment_id)
            .execution_options(synchronize_session=False)
        )
    await session.execute(
        delete(TranscriptSegment)
        .where(TranscriptSegment.version_id == version.id, TranscriptSegment.idx < offset)
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        update(TranscriptSegment)
        .where(TranscriptSegment.version_id == version.id)
        .values(idx=TranscriptSegment.idx - offset)
        .execution_options(synchronize_session=False)
    )
    for i, seg in enumerate(new_segments):
        # The bulk UPDATE bypassed the ORM, so mirror the final idx in memory without
        # marking the instance dirty (and without an async-unsafe lazy reload on access).
        set_committed_value(seg, "idx", i)
    await session.flush()


def _flatten_words(turns: Sequence[Turn]) -> list[Word]:
    return [w for t in turns for w in t.words]


def _mean_conf_words(words: Sequence[Word]) -> float | None:
    confs = [w.confidence for w in words if w.confidence is not None]
    return round(sum(confs) / len(confs), 4) if confs else None


async def set_current(
    session: AsyncSession, meeting: Meeting, version_id: str
) -> TranscriptVersion:
    version = await session.get(TranscriptVersion, version_id)
    if version is None or version.meeting_id != meeting.id:
        raise NotFoundError("Version not found")
    await _clear_current(session, meeting.id)
    version.is_current = True
    await session.flush()
    return version


async def apply_user_edit(
    session: AsyncSession, meeting: Meeting, segment_id: str, text: str, user_id: str
) -> TranscriptVersion:
    """Create a `user_edited` version derived from the current one with a single segment changed.

    Words of the edited segment are regenerated by evenly spreading the new tokens over the
    segment's time span so playback highlighting keeps working; other segments are copied.
    """
    current = await session.scalar(
        select(TranscriptVersion).where(
            TranscriptVersion.meeting_id == meeting.id, TranscriptVersion.is_current.is_(True)
        )
    )
    if current is None:
        raise NotFoundError("No transcript to edit")
    target = await session.get(TranscriptSegment, segment_id)
    if target is None or target.version_id != current.id:
        raise NotFoundError("Segment not found in the current version")

    new_version = TranscriptVersion(
        id=new_id(),
        meeting_id=meeting.id,
        kind=TranscriptKind.user_edited,
        parent_id=current.id,
        is_current=True,
        asr_backend=current.asr_backend,
        asr_model=current.asr_model,
        config=current.config,
        stats=dict(current.stats),
        created_by_user_id=user_id,
        note=f"Edited segment {target.idx}",
    )
    await _clear_current(session, meeting.id)
    session.add(new_version)
    await session.flush()

    segments = (
        await session.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.version_id == current.id)
            .order_by(TranscriptSegment.idx)
        )
    ).all()
    old_words = (
        (
            await session.execute(
                select(TranscriptWord)
                .where(TranscriptWord.version_id == current.id)
                .order_by(TranscriptWord.idx)
            )
        )
        .scalars()
        .all()
    )
    words_by_segment: dict[str, list[TranscriptWord]] = {}
    for w in old_words:
        words_by_segment.setdefault(w.segment_id, []).append(w)

    new_word_rows: list[dict[str, Any]] = []
    word_idx = 0
    for seg in segments:
        seg_id = new_id()
        is_target = seg.id == target.id
        new_text = text.strip() if is_target else seg.text
        session.add(
            TranscriptSegment(
                id=seg_id,
                version_id=new_version.id,
                idx=seg.idx,
                start_s=seg.start_s,
                end_s=seg.end_s,
                text=new_text,
                speaker_key=seg.speaker_key,
                channel=seg.channel,
                has_overlap=seg.has_overlap,
                confidence=None if is_target else seg.confidence,
            )
        )
        if is_target:
            tokens = new_text.split()
            span = max(seg.end_s - seg.start_s, 0.01)
            step = span / max(len(tokens), 1)
            for k, tok in enumerate(tokens):
                new_word_rows.append(
                    {
                        "version_id": new_version.id,
                        "segment_id": seg_id,
                        "idx": word_idx,
                        "start_s": round(seg.start_s + k * step, 3),
                        "end_s": round(seg.start_s + (k + 1) * step, 3),
                        "text": tok[:200],
                        "confidence": None,
                        "channel": seg.channel,
                    }
                )
                word_idx += 1
        else:
            for w in words_by_segment.get(seg.id, []):
                new_word_rows.append(
                    {
                        "version_id": new_version.id,
                        "segment_id": seg_id,
                        "idx": word_idx,
                        "start_s": w.start_s,
                        "end_s": w.end_s,
                        "text": w.text,
                        "confidence": w.confidence,
                        "channel": w.channel,
                    }
                )
                word_idx += 1
    await session.flush()
    if new_word_rows:
        await session.execute(insert(TranscriptWord), new_word_rows)
    new_version.stats = {**new_version.stats, "words": word_idx, "segments": len(segments)}
    await session.flush()
    return new_version
