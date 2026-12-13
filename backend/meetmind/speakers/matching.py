"""Pure matching of meeting speaker clusters to voice profiles.

Rule (all must hold for a cluster i to be labelled with profile j):
1. cosine(cluster_i, profile_j) >= threshold;
2. the pair is part of the optimal one-to-one assignment (Hungarian algorithm, maximising the
   total similarity), so one person is never given to two clusters and one cluster never gets
   two people;
3. the score beats the cluster's next-best competing profile by at least `margin` (two people
   who sound alike are left unlabelled rather than guessed). A profile the joint assignment
   placed on another cluster is not a competitor: its voice is explained there;
4. the pair was not rejected by a user before (`forbidden`).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
from scipy.optimize import linear_sum_assignment

_INVALID_COST = 1e6
_TIE_EPS = 1e-9


@dataclass(frozen=True, slots=True)
class Match:
    cluster: int  # row index into the cluster matrix
    profile: int  # column index into the profile matrix
    score: float  # cosine similarity
    margin: float  # score minus the cluster's next-best profile score (1.0 when only one)

    @property
    def confidence(self) -> float:
        """What the UI shows as "voice match NN %": the cosine similarity, clipped to 0..1."""
        return max(0.0, min(1.0, self.score))


def similarity_matrix(clusters: np.ndarray, profiles: np.ndarray) -> np.ndarray:
    """Cosine similarity, shape (n_clusters, n_profiles). Inputs need not be normalised."""
    c = np.atleast_2d(np.asarray(clusters, dtype=np.float64))
    p = np.atleast_2d(np.asarray(profiles, dtype=np.float64))
    if c.size == 0 or p.size == 0:
        return np.zeros((c.shape[0] if c.size else 0, p.shape[0] if p.size else 0))
    c = c / np.clip(np.linalg.norm(c, axis=1, keepdims=True), 1e-12, None)
    p = p / np.clip(np.linalg.norm(p, axis=1, keepdims=True), 1e-12, None)
    return np.clip(c @ p.T, -1.0, 1.0)


def match_clusters(
    sim: np.ndarray,
    *,
    threshold: float,
    margin: float,
    forbidden: Iterable[tuple[int, int]] = (),
) -> list[Match]:
    """Apply the threshold + margin rule and a one-to-one Hungarian assignment to a cosine
    similarity matrix. Returns matches sorted by cluster index. Forbidden pairs neither match
    nor count as the runner-up (a rejected profile does not block the right one)."""
    s = np.array(sim, dtype=np.float64, copy=True)
    if s.ndim != 2 or s.shape[0] == 0 or s.shape[1] == 0:
        return []
    n_clusters, n_profiles = s.shape
    blocked = np.zeros_like(s, dtype=bool)
    for i, j in forbidden:
        if 0 <= i < n_clusters and 0 <= j < n_profiles:
            blocked[i, j] = True
    s[blocked] = -np.inf
    valid = s >= threshold
    if not valid.any():
        return []
    # Maximise total similarity over valid pairs; a tiny index-based term makes ties between
    # clusters resolve deterministically to the earlier cluster.
    tie = np.arange(n_clusters, dtype=np.float64).reshape(-1, 1) * _TIE_EPS
    cost = np.where(valid, -np.where(np.isfinite(s), s, 0.0) + tie, _INVALID_COST)
    rows, cols = linear_sum_assignment(cost)
    pairs = [(i, j) for i, j in zip(rows.tolist(), cols.tolist(), strict=True) if valid[i, j]]
    placed = {j: i for i, j in pairs}
    matches: list[Match] = []
    for i, j in pairs:
        score = float(s[i, j])
        # Competitors: every other profile except people the joint assignment already placed on
        # another cluster (their voice is explained there).
        competitors = [
            float(s[i, k])
            for k in range(n_profiles)
            if k != j and np.isfinite(s[i, k]) and placed.get(k, i) == i
        ]
        gap = score - max(competitors) if competitors else 1.0
        if gap < margin:
            continue
        matches.append(Match(cluster=i, profile=j, score=score, margin=gap))
    matches.sort(key=lambda m: m.cluster)
    return matches


def best_scores(sim: np.ndarray) -> list[float | None]:
    """Best profile score per cluster (None when there are no profiles), for metrics."""
    s = np.asarray(sim, dtype=np.float64)
    if s.ndim != 2 or s.shape[1] == 0:
        return [None] * (s.shape[0] if s.ndim == 2 else 0)
    return [round(float(v), 4) for v in s.max(axis=1)]
