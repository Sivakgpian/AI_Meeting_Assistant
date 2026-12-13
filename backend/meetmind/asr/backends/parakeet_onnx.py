"""NVIDIA Parakeet TDT through onnx-asr + ONNX Runtime (CPU or CUDA execution provider)."""

from __future__ import annotations

import gc
import time
from typing import Any

import numpy as np

from meetmind.asr.types import ASRCapabilities, ASRChunkResult, AudioChunkData, Word
from meetmind.asr.words import tokens_to_words
from meetmind.core.logging import get_logger

log = get_logger(__name__)

# Silence added before and after every chunk. Measured in Phase 8 (docs/BENCHMARKS.md): without
# it the TDT decoder returns an empty transcript for some chunks that start mid-phrase (AMI
# ES2002a 265.6-276.9 s: "" unpadded, the full sentence with 0.5 s padding).
CHUNK_PAD_S = 0.5


def _unpad(words: list[Word], pad_s: float, duration_s: float) -> list[Word]:
    """Shift word times back by the leading pad and clamp them to the real chunk."""
    out = []
    for w in words:
        start = min(max(0.0, w.start - pad_s), duration_s)
        end = min(max(start, w.end - pad_s), duration_s)
        out.append(Word(w.text, round(start, 3), round(end, 3), w.confidence, w.channel))
    return out


class ParakeetOnnxBackend:
    name = "parakeet_onnx"
    capabilities = ASRCapabilities(
        word_timestamps=True,
        phrase_boosting=False,
        streaming=False,
        max_chunk_s=60,
        min_gpu_mb=1500,
    )

    def __init__(
        self, model_id: str = "nemo-parakeet-tdt-0.6b-v3", quantization: str | None = "int8"
    ) -> None:
        self.model_id = model_id
        self.quantization = quantization
        self._model: Any = None
        self.device = "cpu"
        self.load_s: float | None = None

    def load(self, device: str) -> None:
        import onnx_asr
        import onnxruntime as ort

        providers: list[Any]
        if device == "cuda" and "CUDAExecutionProvider" in ort.get_available_providers():
            providers = [
                ("CUDAExecutionProvider", {"arena_extend_strategy": "kSameAsRequested"}),
                "CPUExecutionProvider",
            ]
            self.device = "cuda"
        else:
            providers = ["CPUExecutionProvider"]
            self.device = "cpu"
        sess = ort.SessionOptions()
        sess.intra_op_num_threads = 0  # let ORT pick
        t0 = time.perf_counter()
        base = onnx_asr.load_model(
            self.model_id,
            quantization=self.quantization if self.device == "cpu" else None,
            providers=providers,
            sess_options=sess,
        )
        self._model = base.with_timestamps()
        self.load_s = round(time.perf_counter() - t0, 2)
        log.info(
            "asr.loaded",
            backend=self.name,
            model=self.model_id,
            device=self.device,
            quant=self.quantization,
            load_s=self.load_s,
        )

    def unload(self) -> None:
        self._model = None
        gc.collect()

    def transcribe_chunks(
        self,
        chunks: list[AudioChunkData],
        *,
        boost_phrases: list[str] | None = None,
        batch_size: int = 4,
    ) -> list[ASRChunkResult]:
        if self._model is None:
            raise RuntimeError("Backend not loaded")
        results: list[ASRChunkResult] = []
        for i in range(0, len(chunks), batch_size):
            batch = chunks[i : i + batch_size]
            sr = batch[0].sample_rate
            pad = np.zeros(int(round(CHUNK_PAD_S * sr)), dtype=np.float32)
            raw = [np.asarray(c.samples, dtype=np.float32) for c in batch]
            durations = [len(w) / sr for w in raw]
            waveforms = [np.concatenate([pad, w, pad]) for w in raw]
            t0 = time.perf_counter()
            outputs = self._model.recognize(waveforms, sample_rate=sr, batch_size=len(batch))
            if hasattr(outputs, "tokens"):
                outputs = [outputs]
            else:
                outputs = list(outputs)  # list or generator of results
            elapsed = time.perf_counter() - t0
            for out, duration in zip(outputs, durations, strict=True):
                words = _unpad(
                    tokens_to_words(
                        out.tokens,
                        out.timestamps,
                        getattr(out, "end_timestamps", None),
                        getattr(out, "logprobs", None),
                    ),
                    len(pad) / sr,
                    duration,
                )
                results.append(
                    ASRChunkResult(
                        words=words,
                        text=out.text,
                        metrics={"infer_s": round(elapsed / len(batch), 3)},
                    )
                )
        return results
