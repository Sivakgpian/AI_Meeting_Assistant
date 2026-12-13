"""Ordered pipeline stages. Later phases insert identify_speakers and correct."""

from __future__ import annotations

from meetmind.pipeline.stage import Stage
from meetmind.pipeline.stages.align import AlignStage
from meetmind.pipeline.stages.asr import ASRStage
from meetmind.pipeline.stages.correct import CorrectStage
from meetmind.pipeline.stages.diarize import DiarizeStage
from meetmind.pipeline.stages.identify_speakers import IdentifySpeakersStage
from meetmind.pipeline.stages.index import IndexStage
from meetmind.pipeline.stages.intelligence import IntelligenceStage
from meetmind.pipeline.stages.preprocess import PreprocessStage
from meetmind.pipeline.stages.vad import VADStage

STAGES: list[Stage] = [
    PreprocessStage(),
    VADStage(),
    ASRStage(),
    DiarizeStage(),
    AlignStage(),
    IdentifySpeakersStage(),  # voiceprints (Phase 6)
    CorrectStage(),  # glossary
    IntelligenceStage(),
    IndexStage(),
]
STAGE_NAMES: list[str] = [s.name for s in STAGES]


def stage_index(name: str) -> int:
    try:
        return STAGE_NAMES.index(name)
    except ValueError as exc:
        raise ValueError(f"Unknown stage '{name}'. Known: {', '.join(STAGE_NAMES)}") from exc
