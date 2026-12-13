"""Subtitle cues (SRT / WebVTT) built from word timings."""

from __future__ import annotations

from dataclasses import dataclass

from meetmind.export.model import ExportDocument, ExportSegment, ExportWord

MAX_CUE_S = 7.0
MAX_CUE_CHARS = 84  # two lines of 42, the common broadcast limit; includes the speaker prefix
LINE_CHARS = 42
MAX_GAP_S = 1.5  # a pause this long starts a new cue
MIN_CUE_S = 0.3
SENTENCE_BREAK_CHARS = 30  # after sentence-final punctuation, break once the cue has this much


@dataclass(slots=True)
class Cue:
    start_s: float
    end_s: float
    text: str


def _words_of(segment: ExportSegment) -> list[ExportWord]:
    words = [w for w in segment.words if w.text.strip()]
    if words:
        return words
    tokens = segment.text.split()
    if not tokens:
        return []
    span = max(segment.end_s - segment.start_s, 0.01)
    step = span / len(tokens)
    return [
        ExportWord(segment.start_s + i * step, segment.start_s + (i + 1) * step, tok)
        for i, tok in enumerate(tokens)
    ]


def wrap_cue_text(text: str, line_chars: int = LINE_CHARS) -> str:
    """Split into two lines at the space closest to the middle when longer than one line."""
    if len(text) <= line_chars:
        return text
    middle = len(text) // 2
    spaces = [i for i, ch in enumerate(text) if ch == " "]
    if not spaces:
        return text
    cut = min(spaces, key=lambda i: abs(i - middle))
    return f"{text[:cut]}\n{text[cut + 1 :]}"


def build_cues(
    segments: list[ExportSegment],
    *,
    max_s: float = MAX_CUE_S,
    max_chars: int = MAX_CUE_CHARS,
    max_gap_s: float = MAX_GAP_S,
) -> list[Cue]:
    """Cues never span two segments (so never two speakers), stay within `max_s` seconds and
    `max_chars` characters (a single overlong word is kept whole), and break on long pauses or
    after a sentence once the cue is reasonably full."""
    cues: list[Cue] = []
    for segment in segments:
        words = _words_of(segment)
        if not words:
            continue
        prefix = f"{segment.speaker}: " if segment.speaker else ""
        groups: list[list[ExportWord]] = [[]]
        for word in words:
            current = groups[-1]
            if current:
                candidate = len(prefix) + sum(len(w.text.strip()) + 1 for w in current)
                candidate += len(word.text.strip())
                too_long = candidate > max_chars
                too_slow = word.end_s - current[0].start_s > max_s
                paused = word.start_s - current[-1].end_s > max_gap_s
                sentence_done = current[-1].text.strip().endswith((".", "?", "!")) and (
                    candidate - len(word.text.strip()) >= SENTENCE_BREAK_CHARS
                )
                if too_long or too_slow or paused or sentence_done:
                    groups.append([])
            groups[-1].append(word)
        for group in groups:
            if not group:
                continue
            start = group[0].start_s
            end = max(group[-1].end_s, start + MIN_CUE_S)
            text = prefix + " ".join(w.text.strip() for w in group)
            cues.append(Cue(round(start, 3), round(end, 3), text))
    return cues


def _timestamp(seconds: float, sep: str) -> str:
    millis = max(0, round(seconds * 1000))
    hours, rem = divmod(millis, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{sep}{ms:03d}"


def srt_timestamp(seconds: float) -> str:
    return _timestamp(seconds, ",")


def vtt_timestamp(seconds: float) -> str:
    return _timestamp(seconds, ".")


def render_srt(doc: ExportDocument) -> str:
    blocks = []
    for n, cue in enumerate(build_cues(doc.segments), start=1):
        text = wrap_cue_text(cue.text.replace("\n", " "))
        blocks.append(f"{n}\n{srt_timestamp(cue.start_s)} --> {srt_timestamp(cue.end_s)}\n{text}\n")
    return "\n".join(blocks)


def _vtt_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_vtt(doc: ExportDocument) -> str:
    title = " ".join(doc.title.split()).replace("-->", "->")
    out = [f"WEBVTT - {title}" if title else "WEBVTT", ""]
    for n, cue in enumerate(build_cues(doc.segments), start=1):
        text = wrap_cue_text(_vtt_escape(cue.text.replace("\n", " ")))
        out.append(str(n))
        out.append(f"{vtt_timestamp(cue.start_s)} --> {vtt_timestamp(cue.end_s)}")
        out.append(text)
        out.append("")
    return "\n".join(out)
