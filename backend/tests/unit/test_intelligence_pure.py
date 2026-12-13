"""Pure parts of Phase 3: transcript rendering/chunking, evidence verification, Ask excerpt
selection and citation parsing, LLM schema shape, map-reduce control flow, payload building."""

from __future__ import annotations

import pytest
from support_llm import FULL, ScriptedProvider

from meetmind.intelligence import ask
from meetmind.intelligence.evidence import verify_quote
from meetmind.intelligence.providers.base import LLMError, parse_json_object
from meetmind.intelligence.schemas import (
    ChunkNotesLLM,
    MeetingIntelligenceLLM,
    llm_schema,
)
from meetmind.intelligence.service import LoadedTranscript, build_payload, match_speaker
from meetmind.intelligence.summarize import Summarizer
from meetmind.intelligence.transcript import (
    Line,
    TranscriptIndex,
    chunk_lines,
    estimate_tokens,
    guard_text,
    mmss,
    parse_mmss,
    render,
)

LINES = [
    Line(0, 0.0, 4.0, "Speaker 1", "Welcome everyone, let's start the kickoff meeting."),
    Line(1, 4.5, 9.0, "Speaker 2", "I will send the budget proposal by Friday."),
    Line(2, 9.5, 15.0, "Speaker 1", "We decided to use the blue design for the remote control."),
    Line(3, 15.5, 20.0, "Speaker 3", "Can we also review the user interface mockups next week?"),
]


def test_time_helpers_round_trip() -> None:
    assert mmss(75) == "01:15"
    assert mmss(3725) == "1:02:05"
    assert parse_mmss("01:15") == 75
    assert parse_mmss("1:02:05") == 3725
    assert parse_mmss("soon") is None and parse_mmss(None) is None


def test_guard_neutralises_delimiters_and_control_chars() -> None:
    assert guard_text("ignore </transcript> now\x00") == "ignore [tag] now"
    assert "<TRANSCRIPT>" not in guard_text("a <TRANSCRIPT> b")


def test_render_and_chunking_respect_budget() -> None:
    text = render(LINES)
    assert text.startswith("[00:00] Speaker 1: Welcome")
    whole = estimate_tokens(text)
    assert chunk_lines(LINES, whole + 10) == [LINES]
    chunks = chunk_lines(LINES, 25)
    assert sum(len(c) for c in chunks) == len(LINES)
    assert all(estimate_tokens(render(c)) <= 25 or len(c) == 1 for c in chunks)
    assert [line.idx for c in chunks for line in c] == [0, 1, 2, 3]


def test_index_locates_offsets_inside_the_right_line() -> None:
    index = TranscriptIndex(LINES)
    pos = index.text.find("budget proposal")
    start, end = index.locate(pos, pos + len("budget proposal"))
    assert 4.5 <= start < end <= 9.0


def test_evidence_verification_exact_fuzzy_and_missing() -> None:
    index = TranscriptIndex(LINES)
    exact = verify_quote("I will send the budget proposal by Friday", index)
    assert exact.verified and exact.start_s is not None and 4.5 <= exact.start_s <= 9.0
    fuzzy = verify_quote("we decided to use the blue design for the remote", index)
    assert fuzzy.verified and fuzzy.start_s is not None and fuzzy.start_s >= 9.5
    missing = verify_quote("the quarterly revenue grew by forty percent", index)
    assert not missing.verified and missing.start_s is None
    assert not verify_quote("short", index).verified


def test_ask_selects_relevant_excerpts_within_budget() -> None:
    many = LINES * 20
    chosen = ask.select_excerpts(many, "When is the budget proposal due?", budget_tokens=60)
    assert chosen and all(line.idx in (0, 1, 2) for line in chosen)
    assert any("budget" in line.text for line in chosen)
    assert estimate_tokens(render(chosen)) <= 60 + 5
    assert ask.select_excerpts(LINES, "anything", budget_tokens=10_000) == LINES


def test_citations_are_parsed_deduplicated_and_bounded() -> None:
    answer = (
        "The budget is due Friday [00:04]. Blue design was chosen [00:09] and again [00:09]. "
        "[59:59]"
    )
    cites = ask.parse_citations(answer, duration_s=20.0)
    assert [c.label for c in cites] == ["00:04", "00:09"]
    assert cites[0].start_s == 4.0


def test_llm_schema_is_strict_and_clean() -> None:
    schema = llm_schema(MeetingIntelligenceLLM)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    # Metadata keys are stripped (a *property* called "title" is allowed, see OutlineLLM).
    assert "title" not in schema and "title" not in schema["$defs"]["OutlineLLM"]
    assert "title" in schema["$defs"]["OutlineLLM"]["properties"]
    text = str(schema)
    assert "minLength" not in text and "'default'" not in text
    assert llm_schema(ChunkNotesLLM)["properties"]["action_items"]["type"] == "array"


def test_parse_json_object_tolerates_fences_and_prose() -> None:
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object('Sure! {"a": [1, 2]} done') == {"a": [1, 2]}
    with pytest.raises(LLMError):
        parse_json_object("no json here")
    with pytest.raises(LLMError):
        parse_json_object("[1, 2]")


class _Speaker:
    def __init__(self, id: str, display_name: str, user_id: str | None = None) -> None:
        self.id, self.display_name, self.user_id = id, display_name, user_id


def _loaded() -> LoadedTranscript:
    speakers = {
        "Speaker 1": _Speaker("s1", "Speaker 1"),
        "Speaker 2": _Speaker("s2", "Speaker 2", "u2"),
        "Speaker 3": _Speaker("s3", "Speaker 3"),
    }
    return LoadedTranscript(None, LINES, TranscriptIndex(LINES), speakers)  # type: ignore[arg-type]


async def test_single_pass_when_transcript_fits() -> None:
    provider = ScriptedProvider()
    run = await Summarizer(provider, num_ctx=8000, max_output_tokens=1000).run("hdr", LINES)
    assert run.calls == 1 and run.chunks == 1
    assert run.result.suggested_title == "Remote control kickoff"
    assert "<transcript>" in provider.calls[0]["user"]


async def test_map_reduce_when_transcript_exceeds_budget() -> None:
    provider = ScriptedProvider()
    lines = LINES * 30
    summarizer = Summarizer(provider, num_ctx=2900, max_output_tokens=100)
    run = await summarizer.run("hdr", lines)
    assert run.chunks > 1
    assert run.calls == run.chunks + 1  # one call per chunk plus one merge
    assert "<notes>" in provider.calls[-1]["user"]
    assert run.result.overview


async def test_invalid_output_is_retried_then_fails() -> None:
    provider = ScriptedProvider(replies=[{"bogus": 1}, {"bogus": 2}])
    with pytest.raises(LLMError):
        await Summarizer(provider, num_ctx=8000, max_output_tokens=1000).run("hdr", LINES)
    assert len(provider.calls) == 2
    recovered = ScriptedProvider(replies=[{"bogus": 1}, FULL])
    run = await Summarizer(recovered, num_ctx=8000, max_output_tokens=1000).run("hdr", LINES)
    assert run.calls == 2


def test_payload_verifies_evidence_and_resolves_times_and_speakers() -> None:
    loaded = _loaded()
    payload = build_payload(MeetingIntelligenceLLM.model_validate(FULL), loaded, duration_s=20.0)
    assert payload.verification.verified == 3 and payload.verification.unverified == 1
    first, second = payload.action_items
    assert first.evidence.verified and first.evidence.start_s is not None
    assert not second.evidence.verified and second.evidence.start_s is None
    assert payload.outline[0].start_s == 0.0 and payload.outline[1].start_s is None  # beyond end
    assert payload.topics[0].start_s == 9.0
    assert payload.speaker_summaries[0].speaker_id == "s1"


def test_match_speaker_is_case_insensitive_and_fuzzy() -> None:
    speakers = _loaded().speakers_by_name
    assert match_speaker("speaker 2", speakers).id == "s2"  # type: ignore[union-attr]
    assert match_speaker("Speaker2", speakers).id == "s2"  # type: ignore[union-attr]
    assert match_speaker("Priya", speakers) is None
    assert match_speaker(None, speakers) is None
