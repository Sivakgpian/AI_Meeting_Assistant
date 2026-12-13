"""Calibration maths on synthetic embeddings (no model)."""

from __future__ import annotations

import numpy as np

from meetmind.speakers.calibrate import (
    ClusterEmbeddings,
    calibrate,
    describe,
    equal_error_threshold,
    probe_groups,
    suggest_threshold,
)


def test_probe_groups_accumulate_and_absorb_remainder() -> None:
    windows = [(0.0, 4.0), (5.0, 9.0), (10.0, 13.0), (14.0, 16.0)]
    assert probe_groups(windows, 4.0) == [[0], [1], [2, 3]]
    assert probe_groups(windows, 8.0) == [[0, 1, 2, 3]]  # 5 s remainder joins the last group
    assert probe_groups(windows, 100.0) == [[0, 1, 2, 3]]
    assert probe_groups([], 5.0) == []


def test_thresholds_from_separable_and_overlapping_scores() -> None:
    assert suggest_threshold([0.7, 0.8], [0.1, 0.3]) == 0.5
    overlapping = suggest_threshold([0.4, 0.8], [0.1, 0.5])
    assert overlapping > 0.5  # stays above (almost) every different-speaker score
    t, rate = equal_error_threshold([0.7, 0.8, 0.9], [0.1, 0.2, 0.75])
    assert 0.2 < t <= 0.8 and 0 <= rate <= 0.5
    assert describe([])["n"] == 0
    assert describe([0.5, 0.7])["max"] == 0.7


def _cluster(key: str, base: np.ndarray, n: int, rng: np.random.Generator) -> ClusterEmbeddings:
    vectors = base + 0.15 * rng.standard_normal((n, base.size))
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    windows = [(i * 5.0, i * 5.0 + 4.0) for i in range(n)]
    return ClusterEmbeddings(key, windows, vectors.astype(np.float32))


def test_calibrate_separates_distinct_voices() -> None:
    rng = np.random.default_rng(7)
    dim = 32
    bases = [rng.standard_normal(dim) for _ in range(3)]
    bases = [b / np.linalg.norm(b) for b in bases]
    clusters = [_cluster(f"SPEAKER_0{i}", b, 8, rng) for i, b in enumerate(bases)]
    report = calibrate(clusters, probe_s=8.0)
    summary = report.summary()
    assert summary["same"]["n"] == 12  # 3 clusters x 4 probes of 2 windows
    assert summary["different"]["n"] == 24
    assert min(report.same) > max(report.different)
    assert report.suggested_threshold is not None
    assert max(report.different) < report.suggested_threshold < min(report.same)
    assert report.suggested_margin is not None and 0.03 <= report.suggested_margin <= 0.15
    assert all(g > 0 for g in report.gaps)


def test_single_probe_clusters_only_serve_as_impostors() -> None:
    rng = np.random.default_rng(1)
    a = _cluster("A", np.eye(8)[0], 6, rng)
    b = _cluster("B", np.eye(8)[1], 1, rng)  # too little speech for two probes
    report = calibrate([a, b], probe_s=4.0)
    assert report.clusters["B"]["probes"] == 0
    assert len(report.same) == 6 and len(report.different) == 6
