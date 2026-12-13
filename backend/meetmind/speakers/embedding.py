"""Speaker embeddings with the WeSpeaker ResNet34 model that ships inside
`pyannote/speaker-diarization-community-1` (the diarization pipeline's own embedding model, so
nothing extra is downloaded). Audio is fed as in-memory waveforms: torchcodec cannot load
against FFmpeg 8 (see diarization/backends/pyannote_community1.py).

Lifecycle: load -> embed -> unload. Torch models are never kept resident between uses."""

from __future__ import annotations

import contextlib
import gc
import math
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from meetmind.core.errors import MeetMindError
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.models.speaker_profile import EMBEDDING_DIM
from meetmind.diarization.types import DiarSegment

log = get_logger(__name__)

EMBEDDING_REPO = "pyannote/speaker-diarization-community-1"
EMBEDDING_SUBFOLDER = "embedding"
EMBEDDING_MODEL_ID = "pyannote/speaker-diarization-community-1/embedding"
SAMPLE_RATE = 16000
MAX_WINDOW_S = 10.0  # longer stretches are embedded in pieces and averaged
MIN_PIECE_S = 1.0

__all__ = [
    "EMBEDDING_DIM",
    "EMBEDDING_MODEL_ID",
    "SAMPLE_RATE",
    "SpeakerEmbedder",
    "SpeakerEmbeddingError",
    "centroid",
    "l2_normalize",
    "select_segments",
    "speech_windows",
    "split_window",
]


class SpeakerEmbeddingError(MeetMindError):
    status_code = 503
    code = "speaker_embedding_unavailable"


Window = tuple[float, float]


def l2_normalize(vectors: np.ndarray) -> np.ndarray:
    """Row-wise L2 normalisation (a 1-D vector is treated as one row). Zero rows stay zero."""
    arr = np.asarray(vectors, dtype=np.float32)
    if arr.ndim == 1:
        norm = float(np.linalg.norm(arr))
        return arr / norm if norm > 0 else arr
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return arr / norms


def centroid(vectors: np.ndarray, weights: Sequence[float] | None = None) -> np.ndarray:
    """L2-normalised mean of L2-normalised vectors (optionally duration-weighted)."""
    arr = l2_normalize(np.atleast_2d(np.asarray(vectors, dtype=np.float32)))
    if arr.shape[0] == 0:
        raise ValueError("centroid of no vectors")
    if weights is not None:
        w = np.asarray(weights, dtype=np.float32).reshape(-1, 1)
        mean = (arr * w).sum(axis=0) / max(float(w.sum()), 1e-9)
    else:
        mean = arr.mean(axis=0)
    return l2_normalize(mean)


def select_segments(
    segments: Sequence[DiarSegment],
    speaker: str,
    *,
    max_segments: int = 20,
    min_duration_s: float = 1.5,
) -> list[Window]:
    """Up to `max_segments` of the speaker's exclusive segments of at least `min_duration_s`,
    longest first (most reliable), returned in time order."""
    candidates = [
        (s.start, s.end)
        for s in segments
        if s.speaker == speaker and (s.end - s.start) >= min_duration_s
    ]
    candidates.sort(key=lambda w: (-(w[1] - w[0]), w[0]))
    return sorted(candidates[:max_segments])


def split_window(start: float, end: float, max_s: float = MAX_WINDOW_S) -> list[Window]:
    """Split a span into equal pieces of at most `max_s` seconds."""
    duration = end - start
    if duration <= 0:
        return []
    pieces = max(1, math.ceil(duration / max_s))
    step = duration / pieces
    return [(start + i * step, start + (i + 1) * step) for i in range(pieces)]


def speech_windows(
    regions: Sequence[Window], *, min_s: float = MIN_PIECE_S, max_s: float = MAX_WINDOW_S
) -> list[Window]:
    """VAD speech regions -> windows of at most `max_s` seconds, dropping fragments < `min_s`."""
    out: list[Window] = []
    for start, end in regions:
        for piece in split_window(start, end, max_s):
            if piece[1] - piece[0] >= min_s:
                out.append(piece)
    return out


def _resolve_checkpoint(token: str | None) -> Path:
    """The `embedding/` folder of the community-1 snapshot in the local Hugging Face cache
    (HF_HOME, i.e. <repo>/vendor/huggingface). Downloads it only if it is not cached yet."""
    from huggingface_hub import snapshot_download

    patterns = [f"{EMBEDDING_SUBFOLDER}/*"]
    try:
        cached = Path(
            snapshot_download(
                EMBEDDING_REPO, allow_patterns=patterns, local_files_only=True, token=token
            )
        )
        if (cached / EMBEDDING_SUBFOLDER / "pytorch_model.bin").is_file():
            return cached / EMBEDDING_SUBFOLDER
    except Exception as exc:  # noqa: BLE001 (not cached yet: fall through to a download)
        log.info("speaker_embedding.not_cached", error=type(exc).__name__)
    if not token:
        raise SpeakerEmbeddingError(
            "The speaker embedding model is not cached and HF_TOKEN is not set. Accept the terms "
            f"at https://huggingface.co/{EMBEDDING_REPO} and add HF_TOKEN to .env"
        )
    try:
        downloaded = Path(snapshot_download(EMBEDDING_REPO, allow_patterns=patterns, token=token))
    except Exception as exc:  # noqa: BLE001
        raise SpeakerEmbeddingError(
            f"Could not download {EMBEDDING_REPO}/{EMBEDDING_SUBFOLDER}: {type(exc).__name__}"
        ) from exc
    return downloaded / EMBEDDING_SUBFOLDER


class SpeakerEmbedder:
    """WeSpeaker ResNet34 (256-d) from the pyannote community-1 snapshot."""

    name = "pyannote_wespeaker_resnet34"
    model_id = EMBEDDING_MODEL_ID
    dim = EMBEDDING_DIM
    min_gpu_mb = 600

    def __init__(self) -> None:
        self._model: Any = None
        self.device = "cpu"
        self.load_s: float | None = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self, device: str = "cpu") -> None:
        settings = get_settings()  # sets HF_HOME before huggingface_hub is imported
        try:
            import torch
            from pyannote.audio import Model
        except ImportError as exc:
            raise SpeakerEmbeddingError(
                "pyannote.audio/torch are not installed in this process "
                "(uv sync --extra cpu or --extra gpu)"
            ) from exc
        t0 = time.perf_counter()
        checkpoint = _resolve_checkpoint(settings.hf_token)
        try:
            model = Model.from_pretrained(checkpoint)
        except Exception as exc:  # noqa: BLE001
            raise SpeakerEmbeddingError(
                f"Could not load the speaker embedding model: {type(exc).__name__}: "
                f"{str(exc)[:200]}"
            ) from exc
        if model is None:
            raise SpeakerEmbeddingError("The speaker embedding checkpoint returned no model")
        dimension = int(getattr(model, "dimension", EMBEDDING_DIM))
        if dimension != EMBEDDING_DIM:
            raise SpeakerEmbeddingError(
                f"Embedding model produces {dimension}-d vectors; the database stores "
                f"{EMBEDDING_DIM}-d (a migration is needed to change models)"
            )
        model.eval()
        if device == "cuda" and torch.cuda.is_available():
            model.to(torch.device("cuda"))
            self.device = "cuda"
        else:
            self.device = "cpu"
        self._model = model
        self.load_s = round(time.perf_counter() - t0, 2)
        log.info("speaker_embedding.loaded", device=self.device, load_s=self.load_s)

    def unload(self) -> None:
        self._model = None
        gc.collect()
        with contextlib.suppress(Exception):
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()

    def embed_windows(
        self, waveform: np.ndarray, windows: Sequence[Window], sample_rate: int = SAMPLE_RATE
    ) -> np.ndarray:
        """One L2-normalised embedding per window, shape (len(windows), dim). Windows longer
        than MAX_WINDOW_S are embedded in pieces and averaged (duration-weighted)."""
        if self._model is None:
            raise RuntimeError("Embedder not loaded")
        if sample_rate != SAMPLE_RATE:
            raise ValueError(f"expected {SAMPLE_RATE} Hz audio, got {sample_rate}")
        import torch

        mono = np.asarray(waveform, dtype=np.float32).reshape(-1)
        out = np.zeros((len(windows), self.dim), dtype=np.float32)
        with torch.inference_mode():
            for i, (start, end) in enumerate(windows):
                vectors: list[np.ndarray] = []
                weights: list[float] = []
                for p_start, p_end in split_window(start, end):
                    a = max(0, int(round(p_start * sample_rate)))
                    b = min(mono.shape[0], int(round(p_end * sample_rate)))
                    if b - a < int(0.5 * sample_rate):
                        continue
                    chunk = torch.from_numpy(np.ascontiguousarray(mono[a:b])).reshape(1, 1, -1)
                    emb = self._model(chunk.to(self.device))
                    vectors.append(emb.detach().float().cpu().numpy().reshape(-1))
                    weights.append((b - a) / sample_rate)
                if vectors:
                    out[i] = centroid(np.stack(vectors), weights)
        return out
