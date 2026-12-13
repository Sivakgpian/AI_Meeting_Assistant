"""Device selection and GPU memory sampling (nvidia-smi based, framework-agnostic)."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field

from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings

log = get_logger(__name__)


@dataclass(slots=True)
class GpuInfo:
    available: bool
    name: str | None = None
    driver: str | None = None
    total_mb: int | None = None
    used_mb: int | None = None
    cuda_provider: bool = False
    reason: str | None = None


def _nvidia_smi(query: str) -> list[str] | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run(  # noqa: S603
            [exe, f"--query-gpu={query}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0 or not out.stdout.strip():
        return None
    return [v.strip() for v in out.stdout.strip().splitlines()[0].split(",")]


def gpu_info() -> GpuInfo:
    values = _nvidia_smi("name,driver_version,memory.total,memory.used")
    try:
        import onnxruntime as ort

        cuda = "CUDAExecutionProvider" in ort.get_available_providers()
    except Exception:  # noqa: BLE001
        cuda = False
    if not values:
        return GpuInfo(available=False, cuda_provider=cuda, reason="nvidia-smi not available")
    name, driver, total, used = values
    return GpuInfo(
        available=True,
        name=name,
        driver=driver,
        total_mb=int(float(total)),
        used_mb=int(float(used)),
        cuda_provider=cuda,
        reason=None if cuda else "onnxruntime CUDA provider not installed (pip extra [gpu])",
    )


def resolve_device(min_gpu_mb: int = 0) -> tuple[str, str]:
    """Return (device, reason) honouring MM_DEVICE and MM_GPU_BUDGET_MB."""
    settings = get_settings()
    if settings.device == "cpu":
        return "cpu", "MM_DEVICE=cpu"
    info = gpu_info()
    if not info.available or not info.cuda_provider:
        reason = info.reason or "no GPU"
        if settings.device == "cuda":
            log.warning("gpu.requested_but_unavailable", reason=reason)
        return "cpu", reason
    free = (info.total_mb or 0) - (info.used_mb or 0)
    budget = min(settings.gpu_budget_mb, free)
    if min_gpu_mb and budget < min_gpu_mb:
        return "cpu", f"GPU budget {budget} MB below backend minimum {min_gpu_mb} MB"
    return "cuda", f"{info.name} ({free} MB free, budget {budget} MB)"


def resolve_torch_device(min_gpu_mb: int = 0) -> tuple[str, str]:
    """Like resolve_device, but for PyTorch backends (pyannote): needs a CUDA-enabled torch."""
    settings = get_settings()
    if settings.device == "cpu":
        return "cpu", "MM_DEVICE=cpu"
    try:
        import torch

        if not torch.cuda.is_available():
            return "cpu", "torch has no CUDA device (CPU build or driver too old)"
    except ImportError:
        return "cpu", "torch not installed"
    info = gpu_info()
    free = (info.total_mb or 0) - (info.used_mb or 0)
    budget = min(settings.gpu_budget_mb, free)
    if min_gpu_mb and budget < min_gpu_mb:
        return "cpu", f"GPU budget {budget} MB below backend minimum {min_gpu_mb} MB"
    return "cuda", f"{info.name} ({free} MB free, budget {budget} MB)"


@dataclass
class GpuMemorySampler:
    """Samples total GPU memory use in a background thread; reports peak delta over a stage."""

    interval_s: float = 0.5
    baseline_mb: int | None = None
    peak_mb: int | None = None
    samples: int = 0
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None

    def __enter__(self) -> GpuMemorySampler:
        first = _nvidia_smi("memory.used")
        if first is None:
            return self
        self.baseline_mb = int(float(first[0]))
        self.peak_mb = self.baseline_mb
        self._thread = threading.Thread(target=self._loop, name="gpu-sampler", daemon=True)
        self._thread.start()
        return self

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            values = _nvidia_smi("memory.used")
            if values is None:
                continue
            used = int(float(values[0]))
            self.samples += 1
            if self.peak_mb is None or used > self.peak_mb:
                self.peak_mb = used

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def metrics(self) -> dict[str, float]:
        if self.baseline_mb is None or self.peak_mb is None:
            return {}
        return {
            "gpu_mem_baseline_mb": self.baseline_mb,
            "gpu_mem_peak_mb": self.peak_mb,
            "gpu_mem_delta_mb": self.peak_mb - self.baseline_mb,
            "gpu_samples": self.samples,
        }


class Timer:
    def __enter__(self) -> Timer:
        self.start = time.perf_counter()
        return self

    def __exit__(self, *exc: object) -> None:
        self.elapsed = time.perf_counter() - self.start
