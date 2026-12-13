"""Benchmark harness: normalisation, WER/CER/DER wrappers, timestamps, terms, file formats."""

from __future__ import annotations

from pathlib import Path

import pytest

from meetmind.bench.ami import parse_words_xml, window
from meetmind.bench.metrics import (
    TimedWord,
    diarization_errors,
    term_accuracy,
    timestamp_accuracy,
    wer_details,
)
from meetmind.bench.normalize import int_to_words, normalize_text, ordinal_words
from meetmind.bench.references import (
    Reference,
    RefWord,
    SpeakerTurn,
    load_reference,
    parse_rttm,
    render_rttm,
    save_reference,
    speech_turns,
)
from meetmind.bench.report import render_markdown


def timed(text: str, start: float = 0.0, step: float = 0.5) -> list[TimedWord]:
    return [
        TimedWord(w, start + i * step, start + i * step + 0.4) for i, w in enumerate(text.split())
    ]


def test_numbers_to_words() -> None:
    assert int_to_words(0) == "zero"
    assert int_to_words(25) == "twenty five"
    assert int_to_words(1200) == "one thousand two hundred"
    assert int_to_words(2004) == "two thousand four"
    assert int_to_words(3_000_017) == "three million seventeen"
    assert ordinal_words(1) == "first" and ordinal_words(22) == "twenty second"
    assert ordinal_words(20) == "twentieth" and ordinal_words(12) == "twelfth"


def test_normalisation_handles_case_punctuation_numbers_fillers() -> None:
    assert normalize_text("Um, I'm David. OK?") == ["i'm", "david", "okay"]
    assert normalize_text("It costs €25, i.e. 40% off the 2nd one") == [
        "it",
        "costs",
        "twenty",
        "five",
        "euros",
        "ie",
        "forty",
        "percent",
        "off",
        "the",
        "second",
        "one",
    ]
    assert normalize_text("Mm-hmm. uh-huh, twenty-five alright") == [
        "twenty",
        "five",
        "all",
        "right",
    ]
    assert normalize_text("3.5 'cause $1,000") == [
        "three",
        "point",
        "five",
        "because",
        "one",
        "thousand",
        "dollars",
    ]
    # Both sides normalise the same way, so formatting differences cost nothing.
    assert normalize_text("PowerPoint, 12 slides!") == normalize_text("powerpoint twelve slides")


def test_wer_details_counts_errors_after_normalisation() -> None:
    ref = timed("Um the remote control costs twenty five euros")
    hyp = timed("The remote controls cost €25.")
    d = wer_details(ref, hyp)
    # ref tokens: the remote control costs twenty five euros (7); hyp: the remote controls cost
    # twenty five euros -> 2 substitutions.
    assert d["ref_words"] == 7 and d["hyp_words"] == 7
    assert d["substitutions"] == 2 and d["deletions"] == 0 and d["insertions"] == 0
    assert d["wer"] == pytest.approx(2 / 7, abs=1e-4)
    assert 0 < d["cer"] < d["wer"]
    empty = wer_details(ref, [])
    assert empty["wer"] == 1.0 and empty["deletions"] == 7
    with pytest.raises(ValueError):
        wer_details(timed("um uh"), hyp)


def test_timestamp_accuracy_uses_only_correct_single_token_words() -> None:
    ref = [TimedWord("hello", 1.00, 1.4), TimedWord("big", 1.5, 1.8), TimedWord("world", 2.0, 2.4)]
    hyp = [
        TimedWord("hello", 1.05, 1.4),  # 50 ms
        TimedWord("bag", 1.5, 1.8),  # substitution: not scored
        TimedWord("world", 2.2, 2.5),  # 200 ms
        TimedWord("extra", 3.0, 3.2),
    ]
    acc = timestamp_accuracy(ref, hyp)
    assert acc["matched_words"] == 2
    assert acc["within_100ms"] == 0.5 and acc["within_250ms"] == 1.0
    assert acc["median_start_error_ms"] == pytest.approx(125.0)
    nothing = timestamp_accuracy(ref, [TimedWord("nope", 0, 1)])
    assert nothing["matched_words"] == 0 and nothing["within_100ms"] is None


def test_term_accuracy_is_time_aware() -> None:
    ref = timed("the remote control and the user interface then remote control", step=1.0)
    hyp = timed("the remote control and the user inter face then remote control", step=1.0)
    hyp_late = [TimedWord(w.text, w.start + 20.0, w.end + 20.0) for w in hyp]
    terms = ["remote control", "user interface", "PowerPoint"]
    acc = term_accuracy(ref, hyp, terms)
    assert acc["occurrences"] == 3 and acc["recognised"] == 2
    assert acc["accuracy"] == pytest.approx(0.6667, abs=1e-4)
    assert acc["per_term"]["user interface"] == {"reference": 1, "recognised": 0, "inserted": 0}
    assert "PowerPoint" not in acc["per_term"]
    late = term_accuracy(ref, hyp_late, terms)
    assert late["recognised"] == 0 and late["false_insertions"] == 2
    none = term_accuracy(ref, hyp, ["PowerPoint"])
    assert none["accuracy"] is None


def test_der_and_jer_on_hand_made_turns() -> None:
    ref = [SpeakerTurn(0, 10, "A"), SpeakerTurn(10, 20, "B")]
    perfect = [SpeakerTurn(0, 10, "s1"), SpeakerTurn(10, 20, "s2")]
    d = diarization_errors(ref, perfect, duration_s=20)
    assert d["der"] == 0.0 and d["jer"] == 0.0
    assert d["reference_speakers"] == 2 and d["hypothesis_speakers"] == 2
    one_speaker = [SpeakerTurn(0, 20, "s1")]
    d1 = diarization_errors(ref, one_speaker, duration_s=20)
    # Half of the speech goes to the wrong label (collar trims 0.25 s each side of t=10).
    assert d1["confusion"] == pytest.approx(9.75 / 19.5, abs=1e-3)
    assert d1["false_alarm"] == 0.0 and d1["missed_detection"] == 0.0
    missed = diarization_errors(ref, [SpeakerTurn(0, 10, "s1")], duration_s=20)
    assert missed["missed_detection"] > 0.45


def test_rttm_roundtrip_and_validation() -> None:
    turns = [SpeakerTurn(1.0, 2.5, "B"), SpeakerTurn(0.0, 1.2, "A"), SpeakerTurn(3.0, 3.0, "A")]
    text = render_rttm("meet", turns)
    assert text.splitlines()[0] == "SPEAKER meet 1 0.000 1.200 <NA> <NA> A <NA> <NA>"
    assert len(text.splitlines()) == 2  # the zero-length turn is dropped
    uri, parsed = parse_rttm(";; comment\n" + text)
    assert uri == "meet"
    assert parsed == [SpeakerTurn(0.0, 1.2, "A"), SpeakerTurn(1.0, 2.5, "B")]
    with pytest.raises(ValueError):
        parse_rttm("LEXEME meet 1 0 1 x x x x x")


def test_speech_turns_merge_short_pauses_per_speaker() -> None:
    words = [
        RefWord("a", 0.0, 0.5, "A"),
        RefWord("b", 0.6, 1.0, "A"),  # 0.1 s pause: merged
        RefWord("c", 2.0, 2.5, "A"),  # 1 s pause: new turn
        RefWord("x", 0.8, 1.5, "B"),  # overlapping speaker kept separately
        RefWord("um", 3.0, 3.0, "B"),  # zero length ignored
    ]
    assert speech_turns(words) == [
        SpeakerTurn(0.0, 1.0, "A"),
        SpeakerTurn(0.8, 1.5, "B"),
        SpeakerTurn(2.0, 2.5, "A"),
    ]


def test_reference_roundtrip(tmp_path: Path) -> None:
    ref = Reference(
        uri="x",
        duration_s=10.0,
        words=[RefWord("Hi", 0.1, 0.4, "A"), RefWord("des", 1.0, 1.2, "B", truncated=True)],
        speakers={"A": {"role": "PM"}},
        source={"license": "CC BY 4.0"},
    )
    path = tmp_path / "r.json"
    save_reference(ref, path)
    loaded = load_reference(path)
    assert loaded.words == ref.words and loaded.speakers == ref.speakers
    assert [w.text for w in loaded.scored_words()] == ["Hi"]


AMI_XML = b"""<?xml version="1.0" encoding="ISO-8859-1" standalone="yes"?>
<nite:root nite:id="ES2002a.A.words" xmlns:nite="http://nite.sourceforge.net/">
   <w nite:id="w0" starttime="77.44" endtime="77.74">Hi</w>
   <w nite:id="w1" starttime="77.74" endtime="77.74" punc="true">,</w>
   <vocalsound nite:id="w2" starttime="77.8" endtime="77.9" type="laugh"/>
   <w nite:id="w3" starttime="77.74" endtime="78.16">I&#39;m</w>
   <w nite:id="w4" starttime="109.98" endtime="110.19" trunc="true">des</w>
   <disfmarker nite:id="w5" starttime="110.2" endtime="110.2"/>
   <w nite:id="w6" starttime="140.0" endtime="140.5">later</w>
</nite:root>"""


def test_ami_words_parsing_and_window() -> None:
    words = parse_words_xml(AMI_XML, "A")
    assert [(w.text, w.truncated) for w in words] == [
        ("Hi", False),
        ("I'm", False),
        ("des", True),
        ("later", False),
    ]
    win = window(words, 76.5, 136.5)
    assert [w.text for w in win] == ["Hi", "I'm", "des"]
    assert win[0].start == pytest.approx(0.94) and win[0].speaker == "A"


def test_rescore_report_reapplies_glossary_to_stored_words(tmp_path: Path) -> None:
    from meetmind.bench.datasets import Dataset
    from meetmind.bench.runner import rescore_report

    ref_path = tmp_path / "tiny.ref.json"
    words = "the remote control works fine".split()
    save_reference(
        Reference(
            uri="tiny",
            duration_s=5.0,
            words=[RefWord(w, i * 0.5, i * 0.5 + 0.4, "A") for i, w in enumerate(words)],
        ),
        ref_path,
    )
    ds = Dataset("tiny", "tiny", tmp_path / "a.wav", ref_path, None, ("remote control",))
    hyp = "the remote kontrol works fine".split()
    result = {
        "config": {"glossary_terms": ["remote control"]},
        "stages": {"correct": {"seconds": 0.01, "corrections": 0}},
        "scores": {"asr": {}, "diarization": {"der": 0.1}},
        "hypothesis": {"words": [[w, i * 0.5, i * 0.5 + 0.4] for i, w in enumerate(hyp)]},
    }
    out = rescore_report(result, ds)
    sc = out["scores"]
    assert sc["asr"]["wer"] == pytest.approx(0.2) and sc["asr_after_glossary"]["wer"] == 0.0
    assert sc["terms_before_glossary"]["recognised"] == 0
    assert sc["terms_after_glossary"]["recognised"] == 1
    assert sc["diarization"] == {"der": 0.1}  # kept as measured
    assert out["stages"]["correct"]["corrections"] == 1 and out["rescored_at"]


def test_markdown_report_renders_minimal_result() -> None:
    result = {
        "started_at": "2026-12-13T10:00:00+00:00",
        "dataset": {
            "name": "tiny",
            "audio": "a.wav",
            "duration_s": 10.0,
            "reference_speakers": 2,
            "reference_words": 7,
        },
        "config": {
            "asr_backend": "parakeet_onnx",
            "asr_model": "m",
            "quantization": "int8",
            "max_chunk_s": 60,
            "overlap_s": 5,
            "diarization": False,
            "diar_backend": None,
        },
        "hardware": {"device": "cpu", "packages": {"jiwer": "4.0.0"}},
        "stages": {"asr": {"seconds": 1.0, "rtf": 0.1, "peak_rss_mb": 900, "words": 7}},
        "rtf_total_processing": 0.1,
        "rtf_total_with_loads": 0.3,
        "peak_rss_mb": 900,
        "scores": {
            "asr": wer_details(timed("a b c d"), timed("a b c e")),
            "timestamps": {"matched_words": 0, "within_100ms": None, "within_250ms": None},
            "terms_before_glossary": term_accuracy(timed("a b"), timed("a b"), ["b"]),
        },
    }
    md = render_markdown(result)
    assert "| WER | 25.0 %" in md and "| asr | 1.00 | 0.1000 | 900 | words=7 |" in md
