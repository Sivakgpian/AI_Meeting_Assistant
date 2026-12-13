"""ffmpeg/ffprobe wrappers. Every function is synchronous and blocking; the worker calls them
from a thread-free single process, the API never calls them directly."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from meetmind.core.errors import MeetMindError


class AudioToolError(MeetMindError):
    code = "audio_tool_error"


@dataclass(slots=True)
class MediaInfo:
    duration_s: float
    sample_rate: int
    channels: int
    codec: str
    container: str
    has_video: bool
    bit_rate: int | None


def _bin(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise AudioToolError(f"{name} is not installed or not on PATH")
    return path


def probe(path: Path) -> MediaInfo:
    cmd = [
        _bin("ffprobe"),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
    if res.returncode != 0:
        raise AudioToolError(f"ffprobe failed: {res.stderr.strip()[:500]}")
    data = json.loads(res.stdout)
    streams = data.get("streams", [])
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if audio is None:
        raise AudioToolError("No audio stream found in the file")
    fmt = data.get("format", {})
    duration = _as_float(audio.get("duration")) or _as_float(fmt.get("duration"))
    if duration <= 0:
        # Browser MediaRecorder WebM/Opus files carry no duration in their header (Phase 5
        # recorder); decode once to measure it.
        duration = decoded_duration(path)
    return MediaInfo(
        duration_s=duration,
        sample_rate=int(audio.get("sample_rate") or 0),
        channels=int(audio.get("channels") or 1),
        codec=str(audio.get("codec_name", "")),
        container=str(fmt.get("format_name", "")),
        has_video=any(s.get("codec_type") == "video" for s in streams),
        bit_rate=int(fmt["bit_rate"]) if fmt.get("bit_rate") else None,
    )


def _as_float(value: object) -> float:
    """ffprobe reports missing values as absent or "N/A"."""
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


_TIME_RE = re.compile(r"time=(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")


def decoded_duration(path: Path) -> float:
    """Duration measured by decoding the first audio stream (for headers without one)."""
    cmd = [
        _bin("ffmpeg"),
        "-hide_banner",
        "-nostdin",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-vn",
        "-f",
        "null",
        "-",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
    if res.returncode != 0:
        raise AudioToolError(f"ffmpeg failed: {res.stderr.strip()[-500:]}")
    matches = _TIME_RE.findall(res.stderr)
    if not matches:
        return 0.0
    hours, minutes, seconds = matches[-1]
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
    if res.returncode != 0:
        raise AudioToolError(f"ffmpeg failed: {res.stderr.strip()[-800:]}")


def to_mono_16k(src: Path, dst: Path) -> Path:
    """Downmix to mono, resample to 16 kHz, PCM16 WAV. Only used AFTER channel extraction."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            _bin("ffmpeg"),
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-sample_fmt",
            "s16",
            "-c:a",
            "pcm_s16le",
            str(dst),
        ]
    )
    return dst


def extract_channel(src: Path, dst: Path, channel_index: int) -> Path:
    """Extract one channel of a multi-channel file as 16 kHz PCM16 WAV without downmixing."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            _bin("ffmpeg"),
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-vn",
            "-af",
            f"pan=mono|c0=c{channel_index}",
            "-ar",
            "16000",
            "-sample_fmt",
            "s16",
            "-c:a",
            "pcm_s16le",
            str(dst),
        ]
    )
    return dst


def extract_audio_copy(src: Path, dst: Path) -> Path:
    """For video containers: pull the audio track losslessly into its own file (for playback)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    _run([_bin("ffmpeg"), "-y", "-v", "error", "-i", str(src), "-vn", "-c:a", "copy", str(dst)])
    return dst
