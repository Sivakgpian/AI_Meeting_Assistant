"""Team-scoped voice matching (D-021): the meeting's own team is tried first, then the rest of
the organization for anyone still unidentified. Pure logic, no database or model."""

from __future__ import annotations

import numpy as np
import pytest

from meetmind.core.settings import Settings
from meetmind.db.models import MeetingSpeaker, MeetingSpeakerEmbedding, SpeakerProfile, User
from meetmind.pipeline.stages.identify_speakers import _match_and_label
from meetmind.speakers.profiles import ActiveProfile


def _settings(**overrides: object) -> Settings:
    base = {"secret_key": "x" * 32, "speaker_match_threshold": 0.6, "speaker_match_margin": 0.05}
    return Settings(**{**base, **overrides})  # type: ignore[arg-type]


def _unit(*xs: float) -> np.ndarray:
    v = np.asarray(xs, dtype=np.float64)
    return v / np.linalg.norm(v)


def _speaker(key: str, *, order: int = 0) -> MeetingSpeaker:
    return MeetingSpeaker(
        meeting_id="m1",
        key=key,
        display_name=f"Speaker {order + 1}",
        source="diarization",
        order_index=order,
    )


def _row(key: str, rejected: list[str] | None = None) -> MeetingSpeakerEmbedding:
    return MeetingSpeakerEmbedding(
        meeting_id="m1", speaker_key=key, rejected_profile_ids=rejected or []
    )


def _profile(user_id: str, name: str, vec: np.ndarray) -> ActiveProfile:
    return ActiveProfile(
        profile=SpeakerProfile(id=f"p-{user_id}", org_id="org1", user_id=user_id),
        user=User(id=user_id, name=name),
        centroid=vec,
    )


# Two people whose voices are close enough to be ambiguous at org scale (separated by less than
# the 0.05 margin) but clearly separated once the candidate pool is narrowed to one team.
ALICE_VOICE = _unit(1.0, 0.0)
BOB_VOICE = _unit(0.97, 0.243)  # cosine(ALICE_VOICE, BOB_VOICE) ~= 0.97: close, but not Alice's


def test_without_team_scoping_a_close_org_wide_voice_blocks_the_match() -> None:
    # Baseline: today's single-pool behaviour (team_member_ids=None) is unaffected by this change.
    speakers = [_speaker("A")]
    rows = {"A": _row("A")}
    vectors = {"A": ALICE_VOICE}
    profiles = [_profile("alice", "Alice", ALICE_VOICE), _profile("bob", "Bob", BOB_VOICE)]
    matched = _match_and_label(_settings(), speakers, rows, vectors, profiles)
    assert matched == []  # margin rejects: Bob is too close a competitor
    assert speakers[0].source == "diarization" and speakers[0].user_id is None


def test_team_scoping_resolves_the_ambiguity_when_the_competitor_is_on_another_team() -> None:
    speakers = [_speaker("A")]
    rows = {"A": _row("A")}
    vectors = {"A": ALICE_VOICE}
    profiles = [_profile("alice", "Alice", ALICE_VOICE), _profile("bob", "Bob", BOB_VOICE)]
    # Only Alice is on the meeting's team; Bob is elsewhere in the org.
    matched = _match_and_label(
        _settings(), speakers, rows, vectors, profiles, team_member_ids={"alice"}
    )
    assert matched == [{"key": "A", "user_id": "alice", "score": pytest.approx(1.0)}]
    assert speakers[0].source == "voiceprint" and speakers[0].user_id == "alice"
    assert rows["A"].match_profile_id == "p-alice"


def test_cross_team_guest_is_still_found_in_the_second_pass() -> None:
    # Carol is not on the meeting's team but is the only enrolled voice anywhere close.
    carol_voice = _unit(0.0, 1.0)
    speakers = [_speaker("A")]
    rows = {"A": _row("A")}
    vectors = {"A": carol_voice}
    profiles = [_profile("alice", "Alice", ALICE_VOICE), _profile("carol", "Carol", carol_voice)]
    matched = _match_and_label(
        _settings(), speakers, rows, vectors, profiles, team_member_ids={"alice"}
    )
    assert matched == [{"key": "A", "user_id": "carol", "score": pytest.approx(1.0)}]


def test_same_person_is_never_matched_twice_across_passes() -> None:
    # Two clusters both sound like Alice; only one can have her, even across pool boundaries.
    speakers = [_speaker("A", order=0), _speaker("B", order=1)]
    rows = {"A": _row("A"), "B": _row("B")}
    vectors = {"A": ALICE_VOICE, "B": _unit(0.99, 0.141)}  # both close to Alice only
    profiles = [_profile("alice", "Alice", ALICE_VOICE)]
    matched = _match_and_label(
        _settings(), speakers, rows, vectors, profiles, team_member_ids=set()
    )
    assert len(matched) == 1
    assigned_keys = {m["key"] for m in matched}
    assert assigned_keys <= {"A", "B"}
    unmatched_key = ({"A", "B"} - assigned_keys).pop()
    assert speakers[[s.key for s in speakers].index(unmatched_key)].source == "diarization"


def test_empty_team_falls_back_to_the_whole_organization() -> None:
    # A team with no recorded members behaves exactly like no team scoping at all.
    speakers = [_speaker("A")]
    rows = {"A": _row("A")}
    vectors = {"A": ALICE_VOICE}
    profiles = [_profile("alice", "Alice", ALICE_VOICE)]
    matched = _match_and_label(
        _settings(), speakers, rows, vectors, profiles, team_member_ids=set()
    )
    assert matched == [{"key": "A", "user_id": "alice", "score": pytest.approx(1.0)}]


def test_rejected_profile_is_still_forbidden_in_either_pass() -> None:
    speakers = [_speaker("A")]
    rows = {"A": _row("A", rejected=["p-alice"])}
    vectors = {"A": ALICE_VOICE}
    profiles = [_profile("alice", "Alice", ALICE_VOICE)]
    assert _match_and_label(_settings(), speakers, rows, vectors, profiles) == []
    assert (
        _match_and_label(_settings(), speakers, rows, vectors, profiles, team_member_ids={"alice"})
        == []
    )


def test_a_manually_assigned_speaker_is_never_reconsidered_or_reused() -> None:
    manual = _speaker("A", order=0)
    manual.source = "manual"
    manual.user_id = "alice"
    cluster = _speaker("B", order=1)
    speakers = [manual, cluster]
    rows = {"A": _row("A"), "B": _row("B")}
    vectors = {"A": ALICE_VOICE, "B": ALICE_VOICE}  # B also sounds like Alice
    profiles = [_profile("alice", "Alice", ALICE_VOICE)]
    matched = _match_and_label(
        _settings(), speakers, rows, vectors, profiles, team_member_ids={"alice"}
    )
    assert matched == []  # Alice is taken by the manual assignment; B gets no one
    assert manual.source == "manual" and manual.user_id == "alice"  # untouched
    assert cluster.source == "diarization" and cluster.user_id is None


def test_a_stale_voiceprint_label_is_cleared_when_no_longer_supported() -> None:
    spk = _speaker("A")
    spk.source = "voiceprint"
    spk.user_id = "alice"
    spk.confidence = 0.9
    speakers = [spk]
    rows = {"A": _row("A")}
    vectors = {"A": ALICE_VOICE}
    # Alice's profile is gone now (deleted or expired); nothing to confirm the old label.
    matched = _match_and_label(_settings(), speakers, rows, vectors, profiles=[])
    assert matched == []
    assert spk.source == "diarization" and spk.user_id is None and spk.confidence is None
