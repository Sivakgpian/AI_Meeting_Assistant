"""ASR backend registry. Backends are looked up by the MM_ASR_BACKEND setting."""

from __future__ import annotations

from collections.abc import Callable

from meetmind.asr.types import ASRBackend


def _parakeet_onnx(model_id: str, quantization: str | None) -> ASRBackend:
    from meetmind.asr.backends.parakeet_onnx import ParakeetOnnxBackend

    return ParakeetOnnxBackend(model_id=model_id, quantization=quantization)


REGISTRY: dict[str, Callable[[str, str | None], ASRBackend]] = {
    "parakeet_onnx": _parakeet_onnx,
}


def create_backend(name: str, model_id: str, quantization: str | None) -> ASRBackend:
    try:
        factory = REGISTRY[name]
    except KeyError as exc:
        raise ValueError(f"Unknown ASR backend '{name}'. Available: {', '.join(REGISTRY)}") from exc
    return factory(model_id, quantization)
