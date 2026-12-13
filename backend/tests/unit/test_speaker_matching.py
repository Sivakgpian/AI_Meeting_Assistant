"""Phase 6 pure logic: cosine matrix, threshold + margin rule, Hungarian assignment, ties,
forbidden pairs, centroid and segment selection helpers."""

from __future__ import annotations

import numpy as np
import pytest

from meetmind.diarization.types import DiarSegment
from meetmind.speakers.embedding import (
    centroid,
    l2_normalize,
    select_segments,
    speech_windows,
    split_window,
)
from meetmind.speakers.matching import best_scores, match_clusters, similarity_matrix


def _unit(*xs: float) -> np.ndarray:
    v = np.asarray(xs, dtype=np.float64)
    return v / np.linalg.norm(v)


def test_similarity_matrix_is_cosine_and_scale_free() -> None:
    clusters = np.array([[2.0, 0.0], [0.0, 3.0]])
    profiles = np.array([[1.0, 0.0], [1.0, 1.0]])
    sim = similarity_matrix(clusters, profiles)
    assert sim.shape == (2, 2)
    assert sim[0, 0] == pytest.approx(1.0)
    assert sim[1, 0] == pytest.approx(0.0)
    assert sim[0, 1] == pytest.approx(np.sqrt(0.5))
    assert similarity_matrix(np.zeros((0, 2)), profiles).shape == (0, 2)


def test_threshold_rejects_weak_matches() -> None:
    sim = np.array([[0.49], [0.81]])
    matches = match_clusters(sim, threshold=0.5, margin=0.05)
    assert [(m.cluster, m.profile) for m in matches] == [(1, 0)]
    assert matches[0].score == pytest.approx(0.81)
    assert matches[0].margin == 1.0  # only one profile: no competitor
    assert matches[0].confidence == pytest.approx(0.81)


def test_margin_leaves_ambiguous_cluster_unlabelled() -> None:
    # One cluster sounds like two enrolled people (0.80 vs 0.77): too close to call.
    sim = np.array([[0.80, 0.77]])
    assert match_clusters(sim, threshold=0.6, margin=0.05) == []
    relaxed = match_clusters(sim, threshold=0.6, margin=0.02)
    assert [(m.cluster, m.profile) for m in relaxed] == [(0, 0)]
    assert relaxed[0].margin == pytest.approx(0.03)


def test_profile_explained_elsewhere_is_not_a_competitor() -> None:
    # Cluster 0 is close to both people, but person 1 is clearly cluster 1: cluster 0 is
    # person 0.
    sim = np.array([[0.80, 0.77], [0.20, 0.90]])
    matches = match_clusters(sim, threshold=0.6, margin=0.05)
    assert [(m.cluster, m.profile) for m in matches] == [(0, 0), (1, 1)]
    assert matches[0].margin == 1.0


def test_hungarian_beats_greedy() -> None:
    # Greedy would give profile 0 to cluster 0 (0.90) and leave cluster 1 with nothing above
    # threshold; the optimal assignment labels both clusters.
    sim = np.array([[0.90, 0.85], [0.88, 0.30]])
    matches = match_clusters(sim, threshold=0.6, margin=0.05)
    assert {(m.cluster, m.profile) for m in matches} == {(0, 1), (1, 0)}


def test_one_person_never_gets_two_clusters() -> None:
    sim = np.array([[0.90], [0.85], [0.70]])
    matches = match_clusters(sim, threshold=0.6, margin=0.05)
    assert [(m.cluster, m.profile) for m in matches] == [(0, 0)]


def test_tie_between_profiles_is_rejected_and_between_clusters_is_deterministic() -> None:
    profile_tie = np.array([[0.75, 0.75]])
    assert match_clusters(profile_tie, threshold=0.5, margin=0.01) == []
    cluster_tie = np.array([[0.75], [0.75]])
    first = match_clusters(cluster_tie, threshold=0.5, margin=0.01)
    again = match_clusters(cluster_tie, threshold=0.5, margin=0.01)
    assert [(m.cluster, m.profile) for m in first] == [(0, 0)]
    assert first == again


def test_forbidden_pairs_neither_match_nor_block() -> None:
    sim = np.array([[0.90, 0.86]])
    # Without the rejection the margin (0.04) blocks the match.
    assert match_clusters(sim, threshold=0.6, margin=0.05) == []
    # The user rejected profile 0 for this cluster: it no longer competes, profile 1 wins.
    matches = match_clusters(sim, threshold=0.6, margin=0.05, forbidden=[(0, 0)])
    assert [(m.cluster, m.profile) for m in matches] == [(0, 1)]
    assert match_clusters(sim, threshold=0.6, margin=0.05, forbidden=[(0, 0), (0, 1)]) == []


def test_empty_inputs() -> None:
    assert match_clusters(np.zeros((0, 3)), threshold=0.5, margin=0.1) == []
    assert match_clusters(np.zeros((2, 0)), threshold=0.5, margin=0.1) == []
    assert best_scores(np.zeros((2, 0))) == [None, None]
    assert best_scores(np.array([[0.1, 0.4], [0.3, 0.2]])) == [0.4, 0.3]


def test_centroid_is_normalised_weighted_mean() -> None:
    a, b = _unit(1, 0), _unit(0, 1)
    c = centroid(np.stack([a * 5, b]))  # inputs are normalised first
    assert np.linalg.norm(c) == pytest.approx(1.0)
    assert c[0] == pytest.approx(c[1])
    weighted = centroid(np.stack([a, b]), [3.0, 1.0])
    assert weighted[0] > weighted[1]
    assert np.allclose(l2_normalize(np.zeros(3)), 0)


def test_select_segments_longest_first_in_time_order() -> None:
    segs = [
        DiarSegment(0.0, 1.0, "A"),  # too short
        DiarSegment(2.0, 4.0, "A"),
        DiarSegment(5.0, 10.0, "A"),
        DiarSegment(11.0, 13.5, "A"),
        DiarSegment(3.0, 9.0, "B"),
    ]
    assert select_segments(segs, "A", max_segments=2, min_duration_s=1.5) == [
        (5.0, 10.0),
        (11.0, 13.5),
    ]
    assert select_segments(segs, "A", max_segments=20, min_duration_s=1.5) == [
        (2.0, 4.0),
        (5.0, 10.0),
        (11.0, 13.5),
    ]
    assert select_segments(segs, "C") == []


def test_split_and_speech_windows() -> None:
    pieces = split_window(0.0, 25.0, 10.0)
    assert len(pieces) == 3
    assert [x for p in pieces for x in p] == pytest.approx(
        [0.0, 25 / 3, 25 / 3, 50 / 3, 50 / 3, 25.0]
    )
    assert split_window(3.0, 3.0) == []
    assert speech_windows([(0.0, 0.5), (1.0, 4.0)], min_s=1.0) == [(1.0, 4.0)]
