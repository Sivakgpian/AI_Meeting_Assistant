"""Threshold calibration for voiceprint matching.

Simulates the production comparison: a short "enrollment-like" probe (consecutive segments of
one diarization cluster adding up to `probe_s` seconds) is compared with
- the centroid of the rest of the same cluster (same-speaker score), and
- the centroid of every other cluster (different-speaker scores).

Cluster labels come from diarization, so "same speaker" means "same cluster": the numbers are
as good as the diarization they are computed on (documented in docs/BENCHMARKS.md)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from meetmind.speakers.embedding import centroid

Window = tuple[float, float]


@dataclass(slots=True)
class ClusterEmbeddings:
    key: str
    windows: list[Window]
    vectors: np.ndarray  # (n, dim), one L2-normalised embedding per window


@dataclass(slots=True)
class CalibrationReport:
    same: list[float] = field(default_factory=list)
    different: list[float] = field(default_factory=list)
    gaps: list[float] = field(default_factory=list)  # same minus best different, per probe
    clusters: dict[str, dict[str, float]] = field(default_factory=dict)
    probe_s: float = 10.0
    suggested_threshold: float | None = None
    suggested_margin: float | None = None
    eer_threshold: float | None = None
    eer: float | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "probe_s": self.probe_s,
            "clusters": self.clusters,
            "same": describe(self.same),
            "different": describe(self.different),
            "gap": describe(self.gaps),
            "eer": self.eer,
            "eer_threshold": self.eer_threshold,
            "suggested_threshold": self.suggested_threshold,
            "suggested_margin": self.suggested_margin,
        }


def describe(values: Sequence[float]) -> dict[str, float | int | None]:
    if not values:
        return {"n": 0, "min": None, "p05": None, "p50": None, "p95": None, "max": None}
    arr = np.asarray(values, dtype=np.float64)
    return {
        "n": int(arr.size),
        "min": round(float(arr.min()), 4),
        "p05": round(float(np.percentile(arr, 5)), 4),
        "p50": round(float(np.percentile(arr, 50)), 4),
        "p95": round(float(np.percentile(arr, 95)), 4),
        "max": round(float(arr.max()), 4),
    }


def probe_groups(windows: Sequence[Window], probe_s: float) -> list[list[int]]:
    """Consecutive window indices grouped until each group holds >= probe_s seconds. A short
    remainder joins the last group."""
    groups: list[list[int]] = []
    current: list[int] = []
    acc = 0.0
    for i, (start, end) in enumerate(windows):
        current.append(i)
        acc += end - start
        if acc >= probe_s:
            groups.append(current)
            current, acc = [], 0.0
    if current:
        if groups:
            groups[-1].extend(current)
        else:
            groups.append(current)
    return groups


def equal_error_threshold(same: Sequence[float], different: Sequence[float]) -> tuple[float, float]:
    """Threshold where false-reject and false-accept rates cross, and that rate."""
    s = np.asarray(same, dtype=np.float64)
    d = np.asarray(different, dtype=np.float64)
    candidates = np.unique(np.concatenate([s, d]))
    best_t, best_gap, best_rate = float(candidates[0]), np.inf, 1.0
    for t in candidates:
        frr = float((s < t).mean())
        far = float((d >= t).mean())
        if abs(frr - far) < best_gap:
            best_t, best_gap, best_rate = float(t), abs(frr - far), (frr + far) / 2
    return best_t, best_rate


def suggest_threshold(same: Sequence[float], different: Sequence[float]) -> float:
    """Wrongly naming someone is worse than leaving a speaker anonymous, so the threshold sits
    above every different-speaker score seen: halfway into the gap when the classes separate,
    otherwise just above the 99th percentile of different-speaker scores."""
    s = np.asarray(same, dtype=np.float64)
    d = np.asarray(different, dtype=np.float64)
    if s.size == 0 or d.size == 0:
        raise ValueError("need same- and different-speaker scores")
    if s.min() > d.max():
        return round(float((s.min() + d.max()) / 2), 2)
    return round(float(np.percentile(d, 99)) + 0.02, 2)


def calibrate(clusters: Sequence[ClusterEmbeddings], *, probe_s: float = 10.0) -> CalibrationReport:
    report = CalibrationReport(probe_s=probe_s)
    usable = [c for c in clusters if c.vectors.shape[0] > 0]
    full = {c.key: centroid(c.vectors, [e - s for s, e in c.windows]) for c in usable}
    for c in usable:
        groups = probe_groups(c.windows, probe_s)
        report.clusters[c.key] = {
            "segments": int(c.vectors.shape[0]),
            "speech_s": round(sum(e - s for s, e in c.windows), 1),
            "probes": len(groups) if len(groups) > 1 else 0,
        }
        if len(groups) < 2:
            continue  # nothing left to compare a probe with
        for group in groups:
            members = set(group)
            rest = [i for i in range(c.vectors.shape[0]) if i not in members]
            probe = centroid(c.vectors[group], [c.windows[i][1] - c.windows[i][0] for i in group])
            rest_c = centroid(c.vectors[rest], [c.windows[i][1] - c.windows[i][0] for i in rest])
            same = float(np.dot(probe, rest_c))
            report.same.append(round(same, 4))
            others = [float(np.dot(probe, full[k])) for k in full if k != c.key]
            report.different.extend(round(v, 4) for v in others)
            if others:
                report.gaps.append(round(same - max(others), 4))
    if report.same and report.different:
        report.eer_threshold, report.eer = (
            round(v, 4) for v in equal_error_threshold(report.same, report.different)
        )
        report.suggested_threshold = suggest_threshold(report.same, report.different)
        if report.gaps:
            positive = [g for g in report.gaps if g > 0]
            # Half of the typical lead of the right person over the next one, within 0.03-0.15.
            lead = float(np.percentile(positive, 25)) if positive else 0.1
            report.suggested_margin = round(min(0.15, max(0.03, lead / 2)), 2)
    return report
