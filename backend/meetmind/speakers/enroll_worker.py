"""Compute one enrollment voiceprint in a short-lived child process.

    python -m meetmind.speakers.enroll_worker <input.wav (16 kHz mono)> <output.json>

The API never imports torch: it runs this module as a subprocess so the model (and torch's own
memory) is released to the OS as soon as the embedding is written. Output JSON:
{"vector": [...], "speech_s": float, "windows": int, "model": str, "load_s": float}
or {"error": str, "kind": "input" | "setup"} with exit code 2.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

MIN_SPEECH_S = 5.0


def compute(wav_path: Path) -> dict[str, Any]:
    from meetmind.core.settings import get_settings

    get_settings()  # points HF_HOME at vendor/ before onnx-asr/pyannote touch the HF cache
    from meetmind.audio.vad import detect_speech, load_mono_16k
    from meetmind.speakers.embedding import (
        EMBEDDING_MODEL_ID,
        SAMPLE_RATE,
        SpeakerEmbedder,
        centroid,
        speech_windows,
    )

    samples, sr = load_mono_16k(wav_path)
    if sr != SAMPLE_RATE:
        return {"error": f"expected {SAMPLE_RATE} Hz audio, got {sr}", "kind": "input"}
    regions = detect_speech(samples, sr)
    windows = speech_windows(regions)
    speech_s = float(sum(e - s for s, e in windows))
    if speech_s < MIN_SPEECH_S:
        return {
            "error": (
                f"Only {speech_s:.1f} s of speech was detected; speak for at least "
                f"{MIN_SPEECH_S:.0f} s in a quiet place"
            ),
            "kind": "input",
        }
    embedder = SpeakerEmbedder()
    embedder.load("cpu")
    try:
        vectors = embedder.embed_windows(samples, windows, sr)
    finally:
        embedder.unload()
    weights = [e - s for s, e in windows]
    keep = [i for i in range(len(windows)) if float(np.linalg.norm(vectors[i])) > 0]
    if not keep:
        return {"error": "No usable speech found in the sample", "kind": "input"}
    vec = centroid(vectors[keep], [weights[i] for i in keep])
    return {
        "vector": [float(x) for x in vec],
        "speech_s": round(speech_s, 2),
        "windows": len(keep),
        "model": EMBEDDING_MODEL_ID,
        "load_s": embedder.load_s,
    }


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: python -m meetmind.speakers.enroll_worker <in.wav> <out.json>")
        return 64
    src, dst = Path(argv[1]), Path(argv[2])
    from meetmind.speakers.embedding import SpeakerEmbeddingError

    try:
        result = compute(src)
    except SpeakerEmbeddingError as exc:
        result = {"error": exc.message, "kind": "setup"}
    except Exception as exc:  # noqa: BLE001
        result = {"error": f"{type(exc).__name__}: {str(exc)[:300]}", "kind": "setup"}
    dst.write_text(json.dumps(result), encoding="utf-8")
    return 2 if "error" in result else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
