"""`meetmind speakers ...` commands: calibration and retention purge."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import typer

app = typer.Typer(help="Voice profiles and speaker identification (Phase 6)", no_args_is_help=True)

FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "ami_es2002a_4spk_60s.flac"


def _load_meeting_inputs(meeting: str, work: Path) -> tuple[Path, dict[str, Any], str]:
    """Normalized audio + stored diarization of a processed meeting (by id or title)."""
    from sqlalchemy import func, select

    from meetmind.db.models import Meeting, Recording, RecordingKind
    from meetmind.db.session import dispose_engine, get_session_factory
    from meetmind.storage import get_storage

    async def _run() -> tuple[Path, dict[str, Any], str]:
        try:
            async with get_session_factory()() as session:
                row = await session.get(Meeting, meeting) or await session.scalar(
                    select(Meeting)
                    .where(func.lower(Meeting.title) == meeting.lower())
                    .order_by(Meeting.created_at.desc())
                    .limit(1)
                )
                if row is None:
                    raise typer.BadParameter(f"no meeting with id or title '{meeting}'")

                async def latest(kind: RecordingKind) -> Recording | None:
                    return await session.scalar(
                        select(Recording)
                        .where(Recording.meeting_id == row.id, Recording.kind == kind.value)
                        .order_by(Recording.created_at.desc())
                        .limit(1)
                    )

                normalized = await latest(RecordingKind.normalized)
                diar = await latest(RecordingKind.diarization)
                if normalized is None or diar is None:
                    raise typer.BadParameter(
                        f"meeting '{row.title}' has no normalized audio or no diarization"
                    )
                storage = get_storage()
                wav = work / "normalized.wav"
                await asyncio.to_thread(storage.download_to, normalized.storage_key, wav)
                payload = json.loads(await asyncio.to_thread(storage.get_bytes, diar.storage_key))
                return wav, payload, f"meeting '{row.title}' ({row.id})"
        finally:
            await dispose_engine()

    return asyncio.run(_run())


def _diarize(wav: Path) -> dict[str, Any]:
    from meetmind.diarization.backends import create_backend
    from meetmind.pipeline.gpu import resolve_torch_device

    backend = create_backend("pyannote_community1")
    device, _ = resolve_torch_device(backend.min_gpu_mb)
    backend.load(device)
    try:
        return backend.diarize(wav).to_json()
    finally:
        backend.unload()


@app.command()
def calibrate(
    meeting: str | None = typer.Option(
        None, help="Use the stored audio + diarization of this meeting (id or title)"
    ),
    audio: Path = typer.Option(FIXTURE, help="Audio file (when --meeting is not given)"),
    diarization: Path | None = typer.Option(
        None, help="diarization.json for --audio; diarized with pyannote when omitted"
    ),
    save_diarization: Path | None = typer.Option(None, help="Write the diarization used here"),
    probe_s: float = typer.Option(10.0, help="Seconds of speech per enrollment-like probe"),
    as_json: bool = typer.Option(False, "--json", help="Print the report as JSON"),
) -> None:
    """Report same- vs different-speaker similarity and suggest MM_SPEAKER_MATCH_THRESHOLD and
    MM_SPEAKER_MATCH_MARGIN. Loads pyannote on CPU/GPU (minutes on CPU when diarizing)."""
    from meetmind.audio.ffmpeg import to_mono_16k
    from meetmind.audio.vad import load_mono_16k
    from meetmind.diarization.types import DiarResult
    from meetmind.pipeline.gpu import resolve_torch_device
    from meetmind.speakers.calibrate import ClusterEmbeddings
    from meetmind.speakers.calibrate import calibrate as run_calibration
    from meetmind.speakers.embedding import SpeakerEmbedder

    work = Path(tempfile.mkdtemp(prefix="meetmind-calibrate-"))
    try:
        if meeting:
            wav, diar_json, source = _load_meeting_inputs(meeting, work)
        else:
            if not audio.is_file():
                raise typer.BadParameter(f"{audio} does not exist")
            wav = to_mono_16k(audio, work / "audio.wav")
            source = str(audio)
            if diarization is not None:
                diar_json = json.loads(diarization.read_text(encoding="utf-8"))
            else:
                typer.echo("Diarizing with pyannote (a few minutes on CPU)...", err=True)
                diar_json = _diarize(wav)
        if save_diarization is not None:
            save_diarization.write_text(json.dumps(diar_json), encoding="utf-8")
        result = DiarResult.from_json(diar_json)
        samples, sr = load_mono_16k(wav)
        by_key: dict[str, list[tuple[float, float]]] = {}
        for seg in result.exclusive:
            if seg.end - seg.start >= 1.5:
                by_key.setdefault(seg.speaker, []).append((seg.start, seg.end))
        embedder = SpeakerEmbedder()
        device, _ = resolve_torch_device(embedder.min_gpu_mb)
        embedder.load(device)
        try:
            clusters = [
                ClusterEmbeddings(key, sorted(w), embedder.embed_windows(samples, sorted(w), sr))
                for key, w in sorted(by_key.items())
            ]
        finally:
            embedder.unload()
        report = run_calibration(clusters, probe_s=probe_s)
        summary = {"source": source, "speakers": result.num_speakers, **report.summary()}
        if as_json:
            typer.echo(json.dumps(summary, indent=2))
            return
        typer.echo(f"Source: {source} ({result.num_speakers} diarization clusters)")
        for key, info in summary["clusters"].items():
            typer.echo(
                f"  {key}: {info['segments']} segments, {info['speech_s']} s, "
                f"{info['probes']} probes"
            )
        for label in ("same", "different", "gap"):
            d = summary[label]
            typer.echo(
                f"{label:>9}: n={d['n']} min={d['min']} p05={d['p05']} p50={d['p50']} "
                f"p95={d['p95']} max={d['max']}"
            )
        typer.echo(f"EER {summary['eer']} at threshold {summary['eer_threshold']}")
        typer.echo(
            f"Suggested MM_SPEAKER_MATCH_THRESHOLD={summary['suggested_threshold']} "
            f"MM_SPEAKER_MATCH_MARGIN={summary['suggested_margin']}"
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.command()
def purge() -> None:
    """Delete voice profiles past their retention date (and stale meeting centroids) now."""
    from meetmind.db.base import utcnow
    from meetmind.db.session import dispose_engine, get_session_factory
    from meetmind.speakers.profiles import purge_expired

    async def _run() -> int:
        try:
            async with get_session_factory()() as session:
                count = await purge_expired(session, utcnow())
                await session.commit()
                return count
        finally:
            await dispose_engine()

    typer.echo(f"Deleted {asyncio.run(_run())} expired voice profile(s)")
