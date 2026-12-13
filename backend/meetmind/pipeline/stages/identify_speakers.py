"""Stage: identify diarization clusters as enrolled people (voiceprints, Phase 6).

Runs after `align`. Skipped with a reason when identification is disabled, speakers are audio
channels, there is no diarization, or the organization has no consented voice profiles (then no
centroid is computed at all). Otherwise: one centroid per cluster from up to 20 exclusive
segments >= 1.5 s, stored in `meeting_speaker_embeddings`; clusters are matched to profiles
(threshold + margin + Hungarian) and `meeting_speakers` updated. Speakers a user renamed or
assigned (source manual), named from channels or platform events, are never overridden."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.core.settings import Settings
from meetmind.db.base import utcnow
from meetmind.db.models import (
    MeetingSpeaker,
    MeetingSpeakerEmbedding,
    RecordingKind,
    SpeakerSource,
)
from meetmind.diarization.types import DiarResult
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.gpu import resolve_torch_device
from meetmind.pipeline.stage import StageSkipped
from meetmind.pipeline.stages.diarize import is_per_speaker
from meetmind.speakers import profiles as profile_svc
from meetmind.speakers.embedding import (
    EMBEDDING_MODEL_ID,
    SAMPLE_RATE,
    SpeakerEmbedder,
    centroid,
    select_segments,
)
from meetmind.speakers.matching import best_scores, match_clusters, similarity_matrix

MAX_SEGMENTS = 20
MIN_SEGMENT_S = 1.5
# Sources a voiceprint may (re)label. manual/channel/platform rank above voiceprints.
RELABELABLE = {SpeakerSource.diarization.value, SpeakerSource.voiceprint.value}

Window = tuple[float, float]


def default_name(speaker: MeetingSpeaker) -> str:
    return "Unknown" if speaker.key == "UNKNOWN" else f"Speaker {speaker.order_index + 1}"


def is_relabelable(speaker: MeetingSpeaker) -> bool:
    """Only anonymous clusters and earlier voiceprint labels; a cluster a user named or assigned
    keeps its identity whatever the voiceprint says."""
    if speaker.source not in RELABELABLE:
        return False
    return not (speaker.source == SpeakerSource.diarization and speaker.user_id is not None)


async def apply_identification(
    session: AsyncSession,
    *,
    meeting_id: str,
    settings: Settings,
    speakers: list[MeetingSpeaker],
    vectors: dict[str, np.ndarray],
    windows: dict[str, list[Window]],
    profiles: list[profile_svc.ActiveProfile],
    team_member_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Store cluster centroids, match them to profiles and label `meeting_speakers`. Pure
    database logic (no model): the stage computes `vectors` (L2-normalised, per cluster key).

    `team_member_ids`, when given, scopes matching to two passes: the meeting's own team first,
    then the rest of the organization for anyone still unidentified (see D-021)."""
    rows = await _store_centroids(session, meeting_id, windows, vectors)
    matched = _match_and_label(
        settings, speakers, rows, vectors, profiles, team_member_ids=team_member_ids
    )
    await session.flush()
    keys = [k for k in vectors]
    best: list[float | None] = []
    if keys and profiles:
        best = best_scores(
            similarity_matrix(
                np.stack([vectors[k] for k in keys]), np.stack([p.centroid for p in profiles])
            )
        )
    return {
        "profiles": len(profiles),
        "embedded_clusters": len(vectors),
        "matched": len(matched),
        "matches": matched,
        "best_scores": dict(zip(keys, best, strict=False)),
        "threshold": settings.speaker_match_threshold,
        "margin": settings.speaker_match_margin,
        "team_scoped": team_member_ids is not None,
        "team_members": len(team_member_ids) if team_member_ids is not None else None,
    }


async def _store_centroids(
    session: AsyncSession,
    meeting_id: str,
    windows: dict[str, list[Window]],
    vectors: dict[str, np.ndarray],
) -> dict[str, MeetingSpeakerEmbedding]:
    existing = {
        r.speaker_key: r
        for r in (
            await session.scalars(
                select(MeetingSpeakerEmbedding).where(
                    MeetingSpeakerEmbedding.meeting_id == meeting_id
                )
            )
        ).all()
    }
    rows: dict[str, MeetingSpeakerEmbedding] = {}
    for key, vec in vectors.items():
        row = existing.pop(key, None)
        if row is None:
            row = MeetingSpeakerEmbedding(
                meeting_id=meeting_id, speaker_key=key, rejected_profile_ids=[]
            )
            session.add(row)
        elif row.embedding_model != EMBEDDING_MODEL_ID:
            row.rejected_profile_ids = []
        spans = windows.get(key, [])
        row.embedding = [float(x) for x in np.asarray(vec, dtype=np.float32).reshape(-1)]
        row.embedding_model = EMBEDDING_MODEL_ID
        row.segment_count = len(spans)
        row.duration_s = round(sum(e - s for s, e in spans), 2)
        row.match_profile_id = None
        row.match_score = None
        row.updated_at = utcnow()
        rows[key] = row
    for stale in existing.values():  # clusters that no longer exist after a re-run
        await session.delete(stale)
    await session.flush()
    return rows


def _match_pass(
    settings: Settings,
    rows: dict[str, MeetingSpeakerEmbedding],
    vectors: dict[str, np.ndarray],
    remaining: list[MeetingSpeaker],
    candidates: list[profile_svc.ActiveProfile],
) -> list[tuple[MeetingSpeaker, profile_svc.ActiveProfile, float]]:
    """One threshold + margin + Hungarian pass over `remaining` speakers against `candidates`."""
    if not remaining or not candidates:
        return []
    sim = similarity_matrix(
        np.stack([vectors[s.key] for s in remaining]),
        np.stack([p.centroid for p in candidates]),
    )
    index = {p.profile.id: j for j, p in enumerate(candidates)}
    forbidden = [
        (i, index[pid])
        for i, s in enumerate(remaining)
        for pid in (rows[s.key].rejected_profile_ids or [])
        if pid in index
    ]
    out = []
    for m in match_clusters(
        sim,
        threshold=settings.speaker_match_threshold,
        margin=settings.speaker_match_margin,
        forbidden=forbidden,
    ):
        out.append((remaining[m.cluster], candidates[m.profile], m.confidence))
    return out


def _match_and_label(
    settings: Settings,
    speakers: list[MeetingSpeaker],
    rows: dict[str, MeetingSpeakerEmbedding],
    vectors: dict[str, np.ndarray],
    profiles: list[profile_svc.ActiveProfile],
    *,
    team_member_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Label clusters with the profiles they match.

    With `team_member_ids`, matching runs in two passes: first against profiles of people on the
    meeting's own team (fewer confounders, so the margin rule rejects fewer true matches), then
    against the rest of the organization for any speaker still unidentified (covers guests from
    other teams). Without it, there is a single pass over every profile, as before."""
    # People a user already placed in this meeting are not proposed for another cluster.
    taken = {
        s.user_id
        for s in speakers
        if s.user_id and s.merged_into_id is None and not is_relabelable(s)
    }
    remaining = [
        s for s in speakers if s.merged_into_id is None and s.key in rows and is_relabelable(s)
    ]
    pools = (
        [
            [p for p in profiles if p.user.id in team_member_ids],
            [p for p in profiles if p.user.id not in team_member_ids],
        ]
        if team_member_ids is not None
        else [profiles]
    )
    matched: list[dict[str, Any]] = []
    for pool in pools:
        if not remaining:
            break
        candidates = [p for p in pool if p.user.id not in taken]
        hits = _match_pass(settings, rows, vectors, remaining, candidates)
        labeled_keys = {spk.key for spk, _, _ in hits}
        for spk, active, confidence in hits:
            rows[spk.key].match_profile_id = active.profile.id
            rows[spk.key].match_score = round(confidence, 4)
            spk.user_id = active.user.id
            spk.display_name = active.user.name
            spk.source = SpeakerSource.voiceprint
            spk.confidence = round(confidence, 4)
            taken.add(active.user.id)
            matched.append(
                {"key": spk.key, "user_id": active.user.id, "score": round(confidence, 4)}
            )
        remaining = [s for s in remaining if s.key not in labeled_keys]
    for spk in remaining:
        if spk.source == SpeakerSource.voiceprint:
            # An earlier voiceprint label no longer holds (profile deleted, threshold raised, or
            # rejected by a user): back to an anonymous cluster.
            spk.user_id = None
            spk.display_name = default_name(spk)
            spk.source = SpeakerSource.diarization
            spk.confidence = None
    return matched


class IdentifySpeakersStage:
    name = "identify_speakers"
    weight = 0.4

    def config(self, ctx: StageContext) -> dict[str, Any]:
        s = ctx.settings
        return {
            "version": 1,
            "enabled": s.speaker_identification_enabled,
            "model": EMBEDDING_MODEL_ID,
            "threshold": s.speaker_match_threshold,
            "margin": s.speaker_match_margin,
            "max_segments": MAX_SEGMENTS,
            "min_segment_s": MIN_SEGMENT_S,
            "scope_to_team": s.speaker_scope_to_team,
        }

    async def outputs_present(self, ctx: StageContext) -> bool:
        row = await ctx.session.scalar(
            select(MeetingSpeakerEmbedding.id)
            .where(MeetingSpeakerEmbedding.meeting_id == ctx.meeting.id)
            .limit(1)
        )
        return row is not None

    async def run(self, ctx: StageContext) -> dict[str, Any]:
        settings = ctx.settings
        if not settings.speaker_identification_enabled:
            raise StageSkipped(
                "speaker identification is disabled (MM_SPEAKER_IDENTIFICATION_ENABLED=false)"
            )
        normalized = await ctx.recording(RecordingKind.normalized)
        if normalized is None:
            raise StageSkipped("no normalized audio")
        if is_per_speaker(normalized):
            raise StageSkipped("speakers are audio channels; voiceprints not needed")
        diar_rec = await ctx.recording(RecordingKind.diarization)
        if diar_rec is None:
            raise StageSkipped("no diarization output (diarization skipped or not configured)")
        profiles = await profile_svc.load_active_profiles(ctx.session, ctx.meeting.org_id)
        if not profiles:
            raise StageSkipped(
                "no enrolled voice profiles with consent in this organization", profiles=0
            )
        team_member_ids: set[str] | None = None
        if settings.speaker_scope_to_team and ctx.meeting.team_id:
            team_member_ids = await profile_svc.team_member_user_ids(
                ctx.session, ctx.meeting.team_id
            )
        speakers = list(
            (
                await ctx.session.scalars(
                    select(MeetingSpeaker)
                    .where(MeetingSpeaker.meeting_id == ctx.meeting.id)
                    .order_by(MeetingSpeaker.order_index)
                )
            ).all()
        )
        clusters = [s for s in speakers if s.merged_into_id is None and s.key != "UNKNOWN"]
        if not clusters:
            raise StageSkipped("no speakers to identify", profiles=len(profiles))

        result = DiarResult.from_json(json.loads(await ctx.get_bytes(diar_rec.storage_key)))
        windows = {
            s.key: select_segments(
                result.exclusive, s.key, max_segments=MAX_SEGMENTS, min_duration_s=MIN_SEGMENT_S
            )
            for s in clusters
        }
        embeddable = [s for s in clusters if windows[s.key]]
        if not embeddable:
            raise StageSkipped(
                f"no speaker has a clean segment of at least {MIN_SEGMENT_S} s",
                profiles=len(profiles),
                clusters=len(clusters),
            )

        await ctx.progress(0.05, "Loading speaker embedding model")
        path = await ctx.fetch(normalized)
        embedder = SpeakerEmbedder()
        device, device_reason = resolve_torch_device(embedder.min_gpu_mb)
        t0 = time.perf_counter()
        vectors: dict[str, np.ndarray] = {}
        try:
            await asyncio.to_thread(embedder.load, device)
            waveform, sr = await asyncio.to_thread(_read_mono, path)
            if sr != SAMPLE_RATE:
                raise RuntimeError(f"normalized audio is {sr} Hz, expected {SAMPLE_RATE}")
            for n, spk in enumerate(embeddable):
                await ctx.progress(
                    0.1 + 0.7 * n / len(embeddable), f"Voiceprint of {spk.display_name}"
                )
                spans = windows[spk.key]
                per_window = await asyncio.to_thread(embedder.embed_windows, waveform, spans, sr)
                keep = [i for i in range(len(spans)) if np.linalg.norm(per_window[i]) > 0]
                if keep:
                    weights = [spans[i][1] - spans[i][0] for i in keep]
                    vectors[spk.key] = centroid(per_window[keep], weights)
            del waveform
        finally:
            await asyncio.to_thread(embedder.unload)
        embed_s = round(time.perf_counter() - t0, 2)

        await ctx.progress(0.85, "Matching voices to profiles")
        metrics = await apply_identification(
            ctx.session,
            meeting_id=ctx.meeting.id,
            settings=settings,
            speakers=speakers,
            vectors=vectors,
            windows=windows,
            profiles=profiles,
            team_member_ids=team_member_ids,
        )
        await ctx.progress(1.0, f"{metrics['matched']} of {len(vectors)} speakers identified")
        return {
            **metrics,
            "clusters": len(clusters),
            "model": EMBEDDING_MODEL_ID,
            "embed_device": embedder.device,
            "embed_device_reason": device_reason,
            "load_s": embedder.load_s,
            "embed_s": embed_s,
        }


def _read_mono(path: Path) -> tuple[np.ndarray, int]:
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    mono = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
    return np.ascontiguousarray(mono), int(sr)
