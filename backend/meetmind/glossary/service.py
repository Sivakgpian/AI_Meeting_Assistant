"""Glossary persistence helpers: which terms apply to a meeting, input validation, CSV import
parsing, and writing a `glossary_corrected` transcript version."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.core.errors import ValidationError
from meetmind.core.ids import new_id
from meetmind.db.models import (
    GlossaryTerm,
    Meeting,
    TranscriptKind,
    TranscriptSegment,
    TranscriptVersion,
    TranscriptWord,
)
from meetmind.glossary.engine import (
    ENGINE_VERSION,
    FUZZY_THRESHOLD,
    Correction,
    Term,
    Token,
    correct_tokens,
    terms_fingerprint,
)

MAX_TERM_LEN = 200
MAX_ALIASES = 50
MAX_LOGGED_CORRECTIONS = 2000
MAX_IMPORT_ROWS = 5000


def to_engine_term(row: GlossaryTerm) -> Term:
    return Term(
        text=row.term,
        aliases=tuple(str(a) for a in (row.aliases or [])),
        case_sensitive=row.case_sensitive,
        id=row.id,
    )


async def terms_for_meeting(session: AsyncSession, meeting: Meeting) -> list[Term]:
    """Organisation-wide terms plus the terms of the meeting's team."""
    scope: ColumnElement[bool] = GlossaryTerm.team_id.is_(None)
    if meeting.team_id:
        scope = or_(scope, GlossaryTerm.team_id == meeting.team_id)
    rows = await session.scalars(
        select(GlossaryTerm)
        .where(GlossaryTerm.org_id == meeting.org_id, scope)
        .order_by(GlossaryTerm.term)
    )
    return [to_engine_term(r) for r in rows.all()]


def clean_term(value: str) -> str:
    term = " ".join(value.split())
    if not term:
        raise ValidationError("The term cannot be empty")
    if len(term) > MAX_TERM_LEN:
        raise ValidationError(f"Terms are limited to {MAX_TERM_LEN} characters")
    return term


def clean_aliases(values: list[str], term: str) -> list[str]:
    """Strip, collapse whitespace, drop blanks, the term itself and case-insensitive duplicates."""
    out: list[str] = []
    seen = {term.casefold()}
    for value in values:
        alias = " ".join(str(value).split())
        if not alias:
            continue
        if len(alias) > MAX_TERM_LEN:
            raise ValidationError(f"Aliases are limited to {MAX_TERM_LEN} characters")
        if alias.casefold() in seen:
            continue
        seen.add(alias.casefold())
        out.append(alias)
    if len(out) > MAX_ALIASES:
        raise ValidationError(f"At most {MAX_ALIASES} aliases per term")
    return out


@dataclass(slots=True)
class ImportRow:
    line: int
    term: str
    aliases: list[str]
    case_sensitive: bool | None  # None: column absent or empty, keep the stored value


_TRUE = {"1", "true", "yes", "y", "x"}
_FALSE = {"0", "false", "no", "n", ""}


def parse_import_csv(text: str) -> tuple[list[ImportRow], list[str]]:
    """Parse `term,aliases,case_sensitive` rows. Aliases inside the second column are separated
    by `|` or `;`. A header row (first cell "term") and blank lines are ignored. Returns the rows
    and per-line error messages."""
    rows: list[ImportRow] = []
    errors: list[str] = []
    reader = csv.reader(io.StringIO(text.strip("﻿")))
    for n, cells in enumerate(reader, start=1):
        cells = [c.strip() for c in cells]
        if not cells or not any(cells):
            continue
        if n == 1 and cells[0].casefold() in {"term", "terms", "glossary term"}:
            continue
        if len(rows) >= MAX_IMPORT_ROWS:
            errors.append(f"line {n}: more than {MAX_IMPORT_ROWS} rows, the rest was ignored")
            break
        try:
            term = clean_term(cells[0])
            raw_aliases = cells[1] if len(cells) > 1 else ""
            parts = [p for chunk in raw_aliases.split("|") for p in chunk.split(";")]
            aliases = clean_aliases(parts, term)
            flag: bool | None = None
            if len(cells) > 2 and cells[2]:
                value = cells[2].casefold()
                if value in _TRUE:
                    flag = True
                elif value in _FALSE:
                    flag = False
                else:
                    raise ValidationError(f"case_sensitive must be true or false, got '{cells[2]}'")
        except ValidationError as exc:
            errors.append(f"line {n}: {exc.message}")
            continue
        rows.append(ImportRow(n, term, aliases, flag))
    return rows, errors


async def _segment_layout(
    session: AsyncSession, version_id: str
) -> list[tuple[int, float, float, str | None, bool]]:
    rows = await session.execute(
        select(
            TranscriptSegment.idx,
            TranscriptSegment.start_s,
            TranscriptSegment.end_s,
            TranscriptSegment.speaker_key,
            TranscriptSegment.has_overlap,
        )
        .where(TranscriptSegment.version_id == version_id)
        .order_by(TranscriptSegment.idx)
    )
    return [(r.idx, r.start_s, r.end_s, r.speaker_key, r.has_overlap) for r in rows.all()]


async def correction_base(session: AsyncSession, current: TranscriptVersion) -> TranscriptVersion:
    """The version a fresh glossary correction starts from.

    For a `glossary_corrected` current version this is its nearest ancestor that is not itself a
    glossary correction, so a changed glossary is applied to the uncorrected words: removing a
    wrong alias undoes its corrections instead of stacking new corrections on old ones. The
    ancestor is used only when its segments (times, speaker keys, overlap flags) still match the
    current version; when align re-segmented the corrected version in place (reprocess from
    `diarize`/`align`) the current version is corrected as it is."""
    if current.kind != TranscriptKind.glossary_corrected:
        return current
    node = current
    seen = {current.id}
    while node.kind == TranscriptKind.glossary_corrected and node.parent_id:
        if node.parent_id in seen:
            return current
        parent = await session.get(TranscriptVersion, node.parent_id)
        if parent is None or parent.meeting_id != current.meeting_id:
            return current
        seen.add(parent.id)
        node = parent
    if node.kind in (TranscriptKind.glossary_corrected, TranscriptKind.user_edited):
        return current
    if await _segment_layout(session, node.id) != await _segment_layout(session, current.id):
        return current
    return node


@dataclass(slots=True)
class CorrectionResult:
    version: TranscriptVersion | None
    corrections: list[Correction]
    words: int


async def write_corrected_version(
    session: AsyncSession,
    *,
    meeting: Meeting,
    parent: TranscriptVersion,
    terms: list[Term],
) -> CorrectionResult:
    """Apply the glossary to `parent` and, when anything changes, store the result as a new
    current `glossary_corrected` version (segments with speaker keys/overlap flags and words
    copied, corrected text substituted, word idx contiguous). `parent` itself is never modified.
    """
    segments = (
        await session.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.version_id == parent.id)
            .order_by(TranscriptSegment.idx)
        )
    ).all()
    seg_pos = {s.id: n for n, s in enumerate(segments)}
    rows = (
        await session.execute(
            select(
                TranscriptWord.segment_id,
                TranscriptWord.text,
                TranscriptWord.start_s,
                TranscriptWord.end_s,
                TranscriptWord.confidence,
                TranscriptWord.channel,
            )
            .where(TranscriptWord.version_id == parent.id)
            .order_by(TranscriptWord.idx)
        )
    ).all()
    tokens = [
        Token(r.text, r.start_s, r.end_s, seg_pos[r.segment_id], r.confidence, r.channel)
        for r in rows
        if r.segment_id in seg_pos
    ]
    new_tokens, corrections = correct_tokens(tokens, terms)
    if not corrections:
        return CorrectionResult(None, [], len(tokens))

    await session.execute(
        update(TranscriptVersion)
        .where(TranscriptVersion.meeting_id == meeting.id, TranscriptVersion.is_current.is_(True))
        .values(is_current=False)
    )
    logged = [c.to_json() for c in corrections[:MAX_LOGGED_CORRECTIONS]]
    version = TranscriptVersion(
        id=new_id(),
        meeting_id=meeting.id,
        kind=TranscriptKind.glossary_corrected,
        parent_id=parent.id,
        is_current=True,
        asr_backend=parent.asr_backend,
        asr_model=parent.asr_model,
        config={
            **(parent.config or {}),
            "glossary": {
                "terms_hash": terms_fingerprint(terms),
                "engine_version": ENGINE_VERSION,
                "fuzzy_threshold": FUZZY_THRESHOLD,
                "terms": len(terms),
                "corrections": logged,
                "corrections_total": len(corrections),
                "truncated": len(corrections) > MAX_LOGGED_CORRECTIONS,
            },
        },
        stats={
            **(parent.stats or {}),
            "glossary_corrections": len(corrections),
            "words": len(new_tokens),
            "segments": len(segments),
        },
        note=f"{len(corrections)} glossary correction{'s' if len(corrections) != 1 else ''}",
    )
    session.add(version)
    await session.flush()

    changed_segments = {c.segment for c in corrections}
    by_segment: dict[int, list[str]] = {}
    for tok in new_tokens:
        by_segment.setdefault(tok.segment, []).append(tok.text)
    new_seg_ids = [new_id() for _ in segments]
    seg_rows: list[dict[str, Any]] = []
    for n, seg in enumerate(segments):
        text = " ".join(by_segment.get(n, [])) if n in changed_segments else seg.text
        seg_rows.append(
            {
                "id": new_seg_ids[n],
                "version_id": version.id,
                "idx": seg.idx,
                "start_s": seg.start_s,
                "end_s": seg.end_s,
                "text": text,
                "speaker_key": seg.speaker_key,
                "channel": seg.channel,
                "has_overlap": seg.has_overlap,
                "confidence": seg.confidence,
            }
        )
    if seg_rows:
        await session.execute(insert(TranscriptSegment), seg_rows)
    word_rows = [
        {
            "version_id": version.id,
            "segment_id": new_seg_ids[tok.segment],
            "idx": idx,
            "start_s": tok.start,
            "end_s": tok.end,
            "text": tok.text[:200],
            "confidence": tok.confidence,
            "channel": tok.channel,
        }
        for idx, tok in enumerate(new_tokens)
    ]
    if word_rows:
        await session.execute(insert(TranscriptWord), word_rows)
    await session.flush()
    return CorrectionResult(version, corrections, len(tokens))
