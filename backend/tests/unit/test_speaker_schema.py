"""Whitespace handling of user-facing name fields in the meetings API schemas (pure pydantic)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from meetmind.api.schemas.meetings import MeetingCreate, MeetingUpdate, SegmentOut, SpeakerUpdate


@pytest.mark.parametrize("raw", ["", " ", "   ", "\t", "\n", " \t\n "])
def test_speaker_display_name_blank_rejected(raw: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        SpeakerUpdate(display_name=raw)
    assert exc_info.value.errors()[0]["loc"] == ("display_name",)


def test_speaker_display_name_stripped() -> None:
    assert SpeakerUpdate(display_name="  Alice  ").display_name == "Alice"
    assert SpeakerUpdate(display_name="\tBob Smith\n").display_name == "Bob Smith"


def test_speaker_display_name_optional() -> None:
    assert SpeakerUpdate().display_name is None
    assert SpeakerUpdate(display_name=None).display_name is None
    body = SpeakerUpdate(user_id="u1")
    assert body.display_name is None and body.user_id == "u1" and body.clear_user is False


def test_speaker_display_name_too_long_still_rejected() -> None:
    with pytest.raises(ValidationError):
        SpeakerUpdate(display_name="x" * 201)
    assert len(SpeakerUpdate(display_name="x" * 200).display_name or "") == 200


@pytest.mark.parametrize("raw", ["", "   ", "\n\t"])
def test_meeting_title_blank_rejected(raw: str) -> None:
    with pytest.raises(ValidationError):
        MeetingCreate(title=raw)
    with pytest.raises(ValidationError):
        MeetingUpdate(title=raw)


def test_meeting_title_stripped_and_optional_on_update() -> None:
    assert MeetingCreate(title="  Weekly sync ").title == "Weekly sync"
    assert MeetingUpdate(title=" Renamed ").title == "Renamed"
    assert MeetingUpdate().title is None
    assert MeetingUpdate(title=None).title is None
    # Omitting the title must not count as setting it, so PATCH semantics are preserved.
    assert "title" not in MeetingUpdate(visibility="private").model_dump(exclude_unset=True)


def test_segment_out_speaker_label_defaults_to_none() -> None:
    seg = SegmentOut(
        id="s1",
        idx=0,
        start_s=0.0,
        end_s=1.0,
        text="hi",
        speaker_key="SPEAKER_00",
        channel=None,
        has_overlap=False,
        confidence=None,
    )
    assert seg.speaker_id is None and seg.speaker_label is None
    assert seg.model_copy(update={"speaker_label": "SPEAKER_00"}).speaker_label == "SPEAKER_00"
