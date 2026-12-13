"""Stage protocol and config hashing."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Protocol

from meetmind.pipeline.context import StageContext


class StageSkipped(Exception):  # noqa: N818 (control-flow signal, not an error)
    """Raised by a stage that cannot or need not run (e.g. diarization not configured). The
    runner records the stage as skipped with the reason and continues."""

    def __init__(self, reason: str, **metrics: Any) -> None:
        super().__init__(reason)
        self.reason = reason
        self.metrics = metrics


class Stage(Protocol):
    name: str
    weight: float  # relative share of overall progress

    def config(self, ctx: StageContext) -> dict[str, Any]:
        """Settings that affect this stage's output; hashed to decide reuse on reprocess."""
        ...

    async def outputs_present(self, ctx: StageContext) -> bool:
        """True when a previous run left everything later stages need."""
        ...

    async def run(self, ctx: StageContext) -> dict[str, Any]:
        """Execute and return metrics."""
        ...


def config_hash(config: dict[str, Any]) -> str:
    payload = json.dumps(config, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
