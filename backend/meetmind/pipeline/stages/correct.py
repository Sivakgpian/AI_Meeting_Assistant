"""Stage `correct`: apply the organisation's glossary to the current transcript version and store
the result as a new `glossary_corrected` version (the verbatim parent is kept, D-004).

Skipped (never failed) when there is no transcript, the org has no applicable terms, nothing
needs correcting, or the current version is a user edit: manual edits are never overwritten.

When the current version is already a glossary correction (re-run after a glossary change), the
glossary is applied afresh to its uncorrected ancestor; if nothing is left to correct, that
ancestor becomes current again, so deleted terms and aliases stop applying.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from meetmind.db.models import TranscriptKind, TranscriptVersion
from meetmind.glossary.engine import (
    ENGINE_VERSION,
    FUZZY_THRESHOLD,
    MAX_WINDOW,
    MIN_FUZZY_CHARS,
    terms_fingerprint,
)
from meetmind.glossary.service import (
    correction_base,
    terms_for_meeting,
    write_corrected_version,
)
from meetmind.meetings.transcripts import set_current
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.stage import StageSkipped

USER_EDIT_REASON = (
    "the current transcript is a user edit; glossary corrections are never applied over manual "
    "edits (restore an earlier version and reprocess from 'correct' to apply them)"
)


class CorrectStage:
    name = "correct"
    weight = 0.2

    def config(self, ctx: StageContext) -> dict[str, Any]:
        # The glossary content is compared in outputs_present (it needs a database read).
        return {
            "engine": ENGINE_VERSION,
            "fuzzy_threshold": FUZZY_THRESHOLD,
            "min_fuzzy_chars": MIN_FUZZY_CHARS,
            "max_window": MAX_WINDOW,
        }

    async def outputs_present(self, ctx: StageContext) -> bool:
        """Reusable only when the current version was corrected with exactly today's glossary."""
        current = await _current_version(ctx)
        if current is None or current.kind != TranscriptKind.glossary_corrected:
            return False
        stored = (current.config or {}).get("glossary", {}).get("terms_hash")
        terms = await terms_for_meeting(ctx.session, ctx.meeting)
        return bool(terms) and stored == terms_fingerprint(terms)

    async def run(self, ctx: StageContext) -> dict[str, Any]:
        current = await _current_version(ctx)
        if current is None:
            raise StageSkipped("no transcript to correct")
        if current.kind == TranscriptKind.user_edited:
            raise StageSkipped(USER_EDIT_REASON)
        terms = await terms_for_meeting(ctx.session, ctx.meeting)
        # A corrected current version is re-derived from its uncorrected ancestor, so terms or
        # aliases removed from the glossary stop applying (see correction_base).
        base = await correction_base(ctx.session, current)
        if not terms:
            if base.id != current.id:
                return await self._restore(ctx, current, base, "no glossary terms any more", 0)
            raise StageSkipped("no glossary terms for this organisation or team")
        stored = (current.config or {}).get("glossary", {}).get("terms_hash")
        if base.id != current.id and stored == terms_fingerprint(terms):
            raise StageSkipped("glossary corrections already applied", terms=len(terms))
        await ctx.progress(0.1, f"Checking {len(terms)} glossary terms")
        # Defence in depth (as in align): a user edit committed meanwhile wins.
        if await _current_version_id(ctx) != current.id:
            raise StageSkipped("transcript changed while correcting; the newer version is kept")
        result = await write_corrected_version(
            ctx.session, meeting=ctx.meeting, parent=base, terms=terms
        )
        if result.version is None:
            if base.id != current.id:
                return await self._restore(
                    ctx, current, base, "the glossary no longer corrects anything", len(terms)
                )
            raise StageSkipped(
                "no glossary corrections needed", terms=len(terms), words=result.words
            )
        by_method: dict[str, int] = {}
        for c in result.corrections:
            by_method[c.method] = by_method.get(c.method, 0) + 1
        await ctx.progress(1.0, f"{len(result.corrections)} glossary corrections")
        return {
            "terms": len(terms),
            "words": result.words,
            "corrections": len(result.corrections),
            "by_method": by_method,
            "version_id": result.version.id,
            "parent_version_id": base.id,
            "replaced_version_id": current.id if base.id != current.id else None,
        }

    async def _restore(
        self,
        ctx: StageContext,
        current: TranscriptVersion,
        base: TranscriptVersion,
        why: str,
        terms: int,
    ) -> dict[str, Any]:
        """Make the uncorrected `base` current again: the stored corrections came from glossary
        entries that no longer exist. The corrected version stays in the history."""
        if await _current_version_id(ctx) != current.id:
            raise StageSkipped("transcript changed while correcting; the newer version is kept")
        await set_current(ctx.session, ctx.meeting, base.id)
        await ctx.progress(1.0, f"Glossary corrections removed: {why}")
        return {
            "terms": terms,
            "corrections": 0,
            "restored_version_id": base.id,
            "replaced_version_id": current.id,
            "reason": why,
        }


async def _current_version(ctx: StageContext) -> TranscriptVersion | None:
    return await ctx.session.scalar(
        select(TranscriptVersion).where(
            TranscriptVersion.meeting_id == ctx.meeting.id, TranscriptVersion.is_current.is_(True)
        )
    )


async def _current_version_id(ctx: StageContext) -> str | None:
    return await ctx.session.scalar(
        select(TranscriptVersion.id).where(
            TranscriptVersion.meeting_id == ctx.meeting.id, TranscriptVersion.is_current.is_(True)
        )
    )
