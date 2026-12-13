"""Stage 5: assign every word of the current transcript version to a speaker, build speaker
turns, re-segment the version in place, and upsert `meeting_speakers`."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from meetmind.alignment.assign import (
    AssignedWord,
    assign_speakers,
    build_turns,
    mark_overlaps,
    smooth_assignments,
    speaker_stats,
)
from meetmind.asr.types import Word
from meetmind.db.models import (
    MeetingSpeaker,
    RecordingKind,
    SpeakerSource,
    TranscriptSegment,
    TranscriptVersion,
    TranscriptWord,
)
from meetmind.diarization.types import DiarResult
from meetmind.meetings.transcripts import resegment_version
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.stage import StageSkipped
from meetmind.pipeline.stages.diarize import is_per_speaker

COLOR_COUNT = 8


class AlignStage:
    name = "align"
    weight = 0.3

    def config(self, ctx: StageContext) -> dict[str, Any]:
        return {"version": 1, "max_gap_s": 2.0, "turn_gap_s": 1.5, "turn_max_s": 45.0}

    async def outputs_present(self, ctx: StageContext) -> bool:
        current = await _current_version(ctx)
        if current is None:
            return False
        has_speakers = await ctx.session.scalar(
            select(MeetingSpeaker.id).where(MeetingSpeaker.meeting_id == ctx.meeting.id).limit(1)
        )
        return bool(has_speakers and current.config.get("alignment"))

    async def run(self, ctx: StageContext) -> dict[str, Any]:
        current = await _current_version(ctx)
        if current is None:
            raise RuntimeError("No transcript version; run asr first")
        # Plain column rows, not TranscriptWord instances: resegment_version bulk-UPDATEs these
        # words, and ORM instances in the identity map would only cost memory and sync work.
        rows = (
            await ctx.session.execute(
                select(
                    TranscriptWord.idx,
                    TranscriptWord.text,
                    TranscriptWord.start_s,
                    TranscriptWord.end_s,
                    TranscriptWord.confidence,
                    TranscriptWord.channel,
                )
                .where(TranscriptWord.version_id == current.id)
                .order_by(TranscriptWord.idx)
            )
        ).all()
        words = [Word(r.text, r.start_s, r.end_s, r.confidence, r.channel) for r in rows]
        word_idx = [r.idx for r in rows]
        normalized = await ctx.recording(RecordingKind.normalized)
        labels: dict[str, str] = {}
        source = SpeakerSource.diarization

        if is_per_speaker(normalized):
            source = SpeakerSource.channel
            channel_labels = (normalized.channel_map or {}).get("labels", {}) if normalized else {}
            assigned = [
                AssignedWord(w, f"CH{w.channel if w.channel is not None else 0}") for w in words
            ]
            labels = {f"CH{k}": str(v) for k, v in dict(channel_labels).items()}
            num_speakers = len({a.speaker for a in assigned})
        else:
            diar_rec = await ctx.recording(RecordingKind.diarization)
            if diar_rec is None:
                raise StageSkipped("no diarization output (diarization skipped or not configured)")
            result = DiarResult.from_json(json.loads(await ctx.get_bytes(diar_rec.storage_key)))
            await ctx.progress(0.2, "Assigning words to speakers")
            assigned = smooth_assignments(assign_speakers(words, result.exclusive, max_gap_s=2.0))
            mark_overlaps(assigned, result.overlapping)
            num_speakers = result.num_speakers

        await ctx.progress(0.5, "Building speaker turns")
        turns = build_turns(assigned, gap_s=1.5, max_duration_s=45.0, max_words=90)
        # Defence in depth: a user edit meanwhile makes a new version current; aligning the one
        # we loaded would label a superseded transcript. The retry reuses earlier stages and
        # aligns the new version.
        if await _current_version_id(ctx) != current.id:
            raise RuntimeError(
                "Transcript changed during alignment; retry will realign the new version"
            )
        await resegment_version(ctx.session, current, turns, word_idx)

        await ctx.progress(0.8, "Updating speakers")
        stats = speaker_stats(turns)
        ordered = sorted(stats, key=lambda k: stats[k]["first_start"])
        existing = {
            s.key: s
            for s in (
                await ctx.session.scalars(
                    select(MeetingSpeaker).where(MeetingSpeaker.meeting_id == ctx.meeting.id)
                )
            ).all()
        }
        for n, key in enumerate(ordered):
            st = stats[key]
            speaker = existing.pop(key, None)
            if speaker is None:
                speaker = MeetingSpeaker(
                    meeting_id=ctx.meeting.id,
                    key=key,
                    display_name=labels.get(key) or _default_name(key, n),
                    source=source,
                    color_index=n % COLOR_COUNT,
                )
                ctx.session.add(speaker)
            elif speaker.source != SpeakerSource.manual and speaker.user_id is None:
                # A re-run clusters afresh, so default names and colours follow the new order of
                # appearance; only speakers the user renamed or assigned keep theirs.
                speaker.display_name = labels.get(key) or _default_name(key, n)
                speaker.color_index = n % COLOR_COUNT
            speaker.order_index = n
            speaker.talk_time_s = round(st["talk_time_s"], 2)
            speaker.word_count = int(st["word_count"])
            speaker.segment_count = int(st["segment_count"])
        for stale in existing.values():  # clusters that no longer exist after a re-run
            await ctx.session.delete(stale)
        current.config = {
            **current.config,
            "alignment": {**self.config(ctx), "speakers": num_speakers, "source": source.value},
        }
        current.stats = {**current.stats, "speakers": num_speakers, "segments": len(turns)}
        await ctx.session.flush()
        overlap_words = sum(1 for a in assigned if a.overlap)
        await ctx.progress(1.0, f"{num_speakers} speakers, {len(turns)} turns")
        return {
            "speakers": num_speakers,
            "turns": len(turns),
            "words": len(words),
            "overlap_words": overlap_words,
            "unknown_words": sum(1 for a in assigned if a.speaker == "UNKNOWN"),
            "source": source.value,
        }


def _default_name(key: str, order: int) -> str:
    if key == "UNKNOWN":
        return "Unknown"
    return f"Speaker {order + 1}"


async def _current_version(ctx: StageContext) -> TranscriptVersion | None:
    return await ctx.session.scalar(
        select(TranscriptVersion).where(
            TranscriptVersion.meeting_id == ctx.meeting.id, TranscriptVersion.is_current.is_(True)
        )
    )


async def _current_version_id(ctx: StageContext) -> str | None:
    """Fresh read of the current version id (a separate statement sees concurrent commits)."""
    return await ctx.session.scalar(
        select(TranscriptVersion.id).where(
            TranscriptVersion.meeting_id == ctx.meeting.id, TranscriptVersion.is_current.is_(True)
        )
    )


__all__ = ["AlignStage", "TranscriptSegment"]
