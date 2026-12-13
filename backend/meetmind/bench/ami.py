"""Build reference files from the AMI Meeting Corpus manual annotations (CC BY 4.0).

Source: `ami_public_manual_1.6.2.zip` from https://groups.inf.ed.ac.uk/ami/download/ (words
layer `words/<meeting>.<agent>.words.xml`, speaker roles from `corpusResources/meetings.xml`).
The zip is read in place; nothing is extracted to disk.

Word rules: `<w>` elements are words; `punc="true"` tokens are punctuation and are dropped;
`trunc="true"` marks a partial word (kept for speech activity, excluded from WER); vocal sounds,
disfluency markers and gaps are not words.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET  # noqa: N817 (stdlib parser on a trusted corpus file)

from meetmind.bench.references import Reference, RefWord, SpeakerTurn, speech_turns

NITE_NS = "{http://nite.sourceforge.net/}"
_WORDS_RE = re.compile(
    r"(?:^|/)words/(?P<meeting>[A-Z]{2}\d{4}[a-z])\.(?P<agent>[A-Z])\.words\.xml$"
)


def parse_words_xml(data: bytes, speaker: str) -> list[RefWord]:
    root = ET.fromstring(data)  # noqa: S314 (AMI corpus file, not user input)
    words: list[RefWord] = []
    for el in root:
        if el.tag != "w" or el.get("punc") == "true":
            continue
        start, end = el.get("starttime"), el.get("endtime")
        text = (el.text or "").strip()
        if start is None or end is None or not text:
            continue
        words.append(
            RefWord(
                text=text,
                start=float(start),
                end=float(end),
                speaker=speaker,
                truncated=el.get("trunc") == "true",
            )
        )
    return words


def meeting_speakers(meetings_xml: bytes, meeting: str) -> dict[str, dict[str, str]]:
    """`{"A": {"global_name": "MEE006", "role": "ID"}, ...}` for one meeting."""
    root = ET.fromstring(meetings_xml)  # noqa: S314
    for m in root:
        if m.get("observation") != meeting:
            continue
        return {
            str(s.get("nxt_agent")): {
                "global_name": str(s.get("global_name")),
                "role": str(s.get("role")),
            }
            for s in m
        }
    raise KeyError(f"meeting {meeting} not in meetings.xml")


def load_meeting_words(zip_path: Path, meeting: str) -> tuple[list[RefWord], dict]:
    """All words of a meeting from the annotation zip, sorted by time, speaker = agent letter."""
    words: list[RefWord] = []
    with zipfile.ZipFile(zip_path) as zf:
        speakers = meeting_speakers(zf.read("corpusResources/meetings.xml"), meeting)
        for name in zf.namelist():
            m = _WORDS_RE.search(name)
            if m and m.group("meeting") == meeting:
                words.extend(parse_words_xml(zf.read(name), m.group("agent")))
    if not words:
        raise ValueError(f"no words for {meeting} in {zip_path}")
    words.sort(key=lambda w: (w.start, w.end, w.speaker))
    return words, speakers


def window(words: list[RefWord], start_s: float, end_s: float) -> list[RefWord]:
    """Words whose midpoint lies in [start_s, end_s), shifted so the window starts at 0 and
    clipped to the window."""
    out = []
    length = end_s - start_s
    for w in words:
        mid = (w.start + w.end) / 2
        if start_s <= mid < end_s:
            out.append(
                RefWord(
                    w.text,
                    round(max(0.0, w.start - start_s), 3),
                    round(min(length, w.end - start_s), 3),
                    w.speaker,
                    w.truncated,
                )
            )
    return out


def build_window_reference(
    zip_path: Path, meeting: str, start_s: float, end_s: float, uri: str
) -> tuple[Reference, list[SpeakerTurn]]:
    words, speakers = load_meeting_words(zip_path, meeting)
    selected = window(words, start_s, end_s)
    ref = Reference(
        uri=uri,
        duration_s=round(end_s - start_s, 3),
        words=selected,
        speakers=speakers,
        source={
            "corpus": "AMI Meeting Corpus manual annotations 1.6.2",
            "license": "CC BY 4.0",
            "meeting": meeting,
            "window_s": [start_s, end_s],
            "rules": (
                "words layer; punctuation tokens dropped; truncated words flagged; "
                "words kept when their midpoint lies in the window; times shifted to the window"
            ),
        },
    )
    return ref, speech_turns(selected)
