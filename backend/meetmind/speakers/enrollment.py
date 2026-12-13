"""Enrollment: decode the uploaded sample, check its length, compute the voiceprint in a child
process (one at a time per API process), delete the audio. Nothing here keeps a model loaded."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from meetmind.core.errors import ValidationError
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.speakers.embedding import EMBEDDING_DIM, SpeakerEmbeddingError

log = get_logger(__name__)

MIN_SAMPLE_S = 10.0
MAX_SAMPLE_S = 120.0
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
ALLOWED_SUFFIXES = {
    ".wav",
    ".webm",
    ".ogg",
    ".oga",
    ".opus",
    ".mp3",
    ".m4a",
    ".mp4",
    ".aac",
    ".flac",
}

# One embedding computation at a time per API process (CPU-bound, ~1 GB peak in the child).
_PROCESS_LOCK = threading.Lock()


@dataclass(slots=True)
class EnrollmentEmbedding:
    vector: np.ndarray
    speech_s: float
    duration_s: float
    windows: int
    model: str


def work_root() -> Path:
    root = Path(get_settings().work_dir) / "enroll"
    root.mkdir(parents=True, exist_ok=True)
    return root


DECODE_TIMEOUT_S = 120


def _decode(src: Path, dst: Path) -> float:
    """16 kHz mono PCM16 WAV of at most MAX_SAMPLE_S + 1 s: a long (or hours-long, low-bitrate)
    upload is cut while decoding, so it can neither fill the disk nor tie up the thread; the
    length check below then rejects it as too long."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SpeakerEmbeddingError("ffmpeg is not installed on the API host")
    cmd = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-nostdin",
        "-i",
        str(src),
        "-vn",
        "-t",
        f"{MAX_SAMPLE_S + 1:.0f}",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(dst),
    ]
    try:
        proc = subprocess.run(  # noqa: S603 (fixed argv)
            cmd, capture_output=True, text=True, timeout=DECODE_TIMEOUT_S, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise ValidationError("Decoding the audio file took too long") from exc
    if proc.returncode != 0 or not dst.is_file():
        log.info("enroll.decode_failed", returncode=proc.returncode, stderr=proc.stderr[-300:])
        raise ValidationError("Could not read the audio file; record again or upload WAV/WebM/MP3")
    info = sf.info(str(dst))
    return float(info.frames) / float(info.samplerate or 16000)


def _run_child(wav: Path, out: Path) -> dict[str, object]:
    cmd = [sys.executable, "-m", "meetmind.speakers.enroll_worker", str(wav), str(out)]
    with _PROCESS_LOCK:
        try:
            proc = subprocess.run(  # noqa: S603 (fixed argv, our own module)
                cmd,
                capture_output=True,
                text=True,
                timeout=get_settings().speaker_enroll_timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SpeakerEmbeddingError("Computing the voiceprint timed out") from exc
    if not out.is_file():
        log.error("enroll.child_failed", returncode=proc.returncode, stderr=proc.stderr[-800:])
        raise SpeakerEmbeddingError("Computing the voiceprint failed (see API logs)")
    data: dict[str, object] = json.loads(out.read_text(encoding="utf-8"))
    return data


def compute_enrollment_sync(src: Path) -> EnrollmentEmbedding:
    """Blocking: decode, validate the length, embed. Deletes every temporary file it made."""
    tmp = Path(tempfile.mkdtemp(prefix="enroll-", dir=work_root()))
    try:
        wav = tmp / "sample.wav"
        duration = _decode(src, wav)
        if duration < MIN_SAMPLE_S:
            raise ValidationError(
                f"The sample is {duration:.0f} s long; record at least {MIN_SAMPLE_S:.0f} s"
            )
        if duration > MAX_SAMPLE_S:
            raise ValidationError(
                f"The sample is {duration:.0f} s long; keep it under {MAX_SAMPLE_S:.0f} s"
            )
        data = _run_child(wav, tmp / "result.json")
        if "error" in data:
            message = str(data["error"])
            if data.get("kind") == "input":
                raise ValidationError(message)
            raise SpeakerEmbeddingError(message)
        raw = data.get("vector")
        vector = np.asarray(raw if isinstance(raw, list) else [], dtype=np.float32)
        if vector.shape != (EMBEDDING_DIM,) or not np.isfinite(vector).all():
            raise SpeakerEmbeddingError("The voiceprint has an unexpected shape")
        speech = data.get("speech_s")
        windows = data.get("windows")
        return EnrollmentEmbedding(
            vector=vector,
            speech_s=float(speech) if isinstance(speech, int | float) else 0.0,
            duration_s=round(duration, 2),
            windows=int(windows) if isinstance(windows, int) else 0,
            model=str(data.get("model")),
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def compute_enrollment_embedding(src: Path) -> EnrollmentEmbedding:
    """Off the event loop: the decode and the child process run in a worker thread."""
    return await asyncio.to_thread(compute_enrollment_sync, src)
