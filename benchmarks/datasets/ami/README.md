# AMI reference files (meeting ES2002a)

Small reference transcripts and RTTMs used by `meetmind bench run`. They are derived from the
AMI Meeting Corpus and committed so benchmarks are reproducible without the full corpus.

## Provenance

| Item | Value |
|---|---|
| Corpus | AMI Meeting Corpus, manual annotations release 1.6.2 |
| Download | `ami_public_manual_1.6.2.zip` from https://groups.inf.ed.ac.uk/ami/download/ (direct file: https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip) |
| Downloaded | 2026-12-13, 22,887,865 bytes, SHA-256 `b56e5babb2496b8795deeeda7e71178d7fbc9963f94276cf2a3f4b56ebbc9f9d` |
| Local copy | `vendor/datasets/ami/ami_public_manual_1.6.2.zip` (git-ignored, read in place, never extracted into the repo) |
| Layers used | `words/ES2002a.{A,B,C,D}.words.xml`, `corpusResources/meetings.xml` (speaker roles) |
| Audio | `ES2002a.Mix-Headset.wav` (AMI, CC BY 4.0) in `benchmarks/datasets/samples/` |
| License | Creative Commons Attribution 4.0 International (CC BY 4.0), (c) AMI Consortium. Attribution: "AMI Meeting Corpus, http://groups.inf.ed.ac.uk/ami/corpus/". The derived files below are adaptations under the same license. |

Speakers (from `meetings.xml`): A = MEE006 industrial designer (ID), B = FEE005 project manager
(PM), C = MEE007 user interface designer (UI), D = MEE008 marketing expert (ME).

## Files

| File | Audio it matches | Window in ES2002a |
|---|---|---|
| `ES2002a_0-480.ref.json`, `ES2002a_0-480.rttm` | `benchmarks/datasets/samples/ami_ES2002a_first8min.wav` | 0-480 s |
| `ES2002a_76.5-136.5.ref.json`, `ES2002a_76.5-136.5.rttm` | `backend/tests/fixtures/ami_es2002a_4spk_60s.flac` | 76.5-136.5 s |
| `ES2002a_full.ref.json`, `ES2002a_full.rttm` | `benchmarks/datasets/samples/ES2002a.Mix-Headset.wav` | whole meeting |

Times in every file are relative to the start of the matching audio file.

## How they are built

`uv run meetmind bench build-ami` (code: `backend/meetmind/bench/ami.py`):

- `<w>` elements are words; tokens with `punc="true"` are punctuation and dropped; vocal
  sounds, disfluency markers and gaps are not words.
- `trunc="true"` (partial words such as "des-") are kept with a `truncated` flag: they count as
  speech in the RTTM but are excluded from the WER/term/timestamp references.
- A word belongs to a window when its midpoint lies inside it; times are shifted to the window
  start and clipped to it.
- RTTM speech turns are the union of each speaker's word intervals with pauses shorter than
  0.3 s bridged. Overlapping speech between speakers is kept.

`*.ref.json` format: `{"uri", "duration_s", "speakers", "source", "words": [[text, start, end,
speaker, truncated], ...]}`.
