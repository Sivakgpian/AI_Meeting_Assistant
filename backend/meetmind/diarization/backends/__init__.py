from __future__ import annotations

from collections.abc import Callable

from meetmind.diarization.types import DiarizationBackend


def _pyannote(model_id: str | None) -> DiarizationBackend:
    from meetmind.diarization.backends.pyannote_community1 import PyannoteBackend

    return PyannoteBackend(model_id=model_id or PyannoteBackend.DEFAULT_MODEL)


REGISTRY: dict[str, Callable[[str | None], DiarizationBackend]] = {
    "pyannote_community1": _pyannote,
}


def create_backend(name: str, model_id: str | None = None) -> DiarizationBackend:
    try:
        factory = REGISTRY[name]
    except KeyError as exc:
        raise ValueError(
            f"Unknown diarization backend '{name}'. Available: {', '.join(REGISTRY)}"
        ) from exc
    return factory(model_id)
