"""Benchmark datasets: audio file, reference transcript, reference RTTM and a term list."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from meetmind.core.settings import REPO_VENDOR_DIR

REPO_ROOT = Path(__file__).resolve().parents[3]
AMI_REF_DIR = REPO_ROOT / "benchmarks" / "datasets" / "ami"
AMI_ZIP = REPO_VENDOR_DIR / "datasets" / "ami" / "ami_public_manual_1.6.2.zip"
REPORTS_DIR = REPO_ROOT / "benchmarks" / "reports"

# Domain vocabulary of the AMI remote-control design scenario, fixed before any run. Used for
# term accuracy and as the glossary for the "after glossary correction" score (no aliases: the
# fuzzy pass alone, so nothing is tuned on the errors it then fixes).
AMI_TERMS: tuple[str, ...] = (
    "remote control",
    "user interface",
    "industrial designer",
    "project manager",
    "marketing",
    "PowerPoint",
    "whiteboard",
    "prototype",
    "functional design",
    "conceptual design",
    "detailed design",
    "kick-off meeting",
)


@dataclass(frozen=True, slots=True)
class Dataset:
    name: str
    description: str
    audio: Path
    reference: Path
    rttm: Path | None
    terms: tuple[str, ...] = field(default_factory=tuple)
    # (meeting, start_s, end_s) inside the AMI recording, for rebuilding the references
    ami_window: tuple[str, float, float] | None = None


DATASETS: dict[str, Dataset] = {
    "ami-es2002a-8min": Dataset(
        name="ami-es2002a-8min",
        description="AMI ES2002a Mix-Headset, 0-480 s (4 speakers, kick-off meeting)",
        audio=REPO_ROOT / "benchmarks" / "datasets" / "samples" / "ami_ES2002a_first8min.wav",
        reference=AMI_REF_DIR / "ES2002a_0-480.ref.json",
        rttm=AMI_REF_DIR / "ES2002a_0-480.rttm",
        terms=AMI_TERMS,
        ami_window=("ES2002a", 0.0, 480.0),
    ),
    "ami-es2002a-full": Dataset(
        name="ami-es2002a-full",
        description="AMI ES2002a Mix-Headset, whole meeting (about 21 min, 4 speakers)",
        audio=REPO_ROOT / "benchmarks" / "datasets" / "samples" / "ES2002a.Mix-Headset.wav",
        reference=AMI_REF_DIR / "ES2002a_full.ref.json",
        rttm=AMI_REF_DIR / "ES2002a_full.rttm",
        terms=AMI_TERMS,
        ami_window=("ES2002a", 0.0, 1272.6),
    ),
    "ami-es2002a-60s": Dataset(
        name="ami-es2002a-60s",
        description="AMI ES2002a Mix-Headset, 76.5-136.5 s (introductions of all 4 speakers)",
        audio=REPO_ROOT / "backend" / "tests" / "fixtures" / "ami_es2002a_4spk_60s.flac",
        reference=AMI_REF_DIR / "ES2002a_76.5-136.5.ref.json",
        rttm=AMI_REF_DIR / "ES2002a_76.5-136.5.rttm",
        terms=AMI_TERMS,
        ami_window=("ES2002a", 76.5, 136.5),
    ),
}


def get_dataset(name: str) -> Dataset:
    try:
        return DATASETS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown dataset '{name}'. Known: {', '.join(DATASETS)}") from exc
