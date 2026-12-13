# Benchmarks

Numbers in this file are measured on this machine and state how they were obtained. Targets that
have not been measured are not reported.

## Transcription, diarization, timestamps and terms (Phase 8, 2026-12-13)

### Method

Harness: `backend/meetmind/bench/` and `meetmind bench run --dataset <name> [--asr-model ...]
[--quantization ...] [--diar/--no-diar]`. It calls the same functions as the worker, without the
database: ffmpeg normalisation to 16 kHz mono, Silero VAD with the `vad` stage parameters
(threshold 0.5, min speech 0.25 s, min silence 0.4 s, pad 0.1 s), chunk planning (VAD-bounded,
<= 60 s, 5 s overlap for long regions) and overlap reconciliation, the ASR backend
(`parakeet_onnx`), segment building, the diarization backend (pyannote community-1), word-to-speaker
alignment with the `align` stage parameters, and the glossary engine. Every run writes
`benchmarks/reports/<date>-<dataset>-<config>.json` (all numbers, the hypothesis with word times)
and a `.md` summary.

References: AMI Meeting Corpus manual annotations 1.6.2 (CC BY 4.0) for meeting ES2002a,
Mix-Headset audio; see `benchmarks/datasets/ami/README.md` for provenance and build rules
(`meetmind bench build-ami`).

| Dataset | Audio | Length | Reference words (scored) | Speakers |
|---|---|---|---|---|
| `ami-es2002a-8min` | `benchmarks/datasets/samples/ami_ES2002a_first8min.wav` | 480 s | 821 after normalisation | 4 |
| `ami-es2002a-60s` | `backend/tests/fixtures/ami_es2002a_4spk_60s.flac` (76.5-136.5 s) | 60 s | 130 after normalisation | 4 |
| `ami-es2002a-full` | `benchmarks/datasets/samples/ES2002a.Mix-Headset.wav` | 1272.6 s | 2416 after normalisation | 4 |

Scoring:

- WER/CER: jiwer 4.0 after one normalisation applied to both sides
  (`meetmind/bench/normalize.py`): lowercase, punctuation removed except word-internal
  apostrophes, numbers/ordinals/percent/currency spelled out (`25` -> `twenty five`, `€25` ->
  `twenty five euros`), hyphens split, `ok` -> `okay`, `alright` -> `all right`, fillers and
  backchannels removed (um, uh, er, erm, ah, hmm, mm, mhm, mm-hmm, uh-huh). AMI partial words
  (`trunc="true"`) are not in the WER reference.
- DER/JER: pyannote.metrics 4.3, collar 0.25 s, overlapping speech scored, evaluated over the
  whole file. Hypothesis = pyannote's overlap-aware output. Reference RTTM = union of each
  speaker's AMI word intervals (pauses < 0.3 s bridged).
- Word timestamps: among words the WER alignment marks correct (and that normalise to one token
  on both sides), the share whose start is within 100 ms / 250 ms of the AMI word start.
- Term accuracy: occurrences of each term of a fixed AMI term list (remote control, user
  interface, industrial designer, project manager, marketing, PowerPoint, whiteboard, prototype,
  functional/conceptual/detailed design, kick-off meeting; chosen before any run) in the
  reference, counted as recognised when the hypothesis has the same normalised term within 2 s.
  "After glossary" applies the production glossary engine with exactly these terms and no
  aliases, so nothing is tuned on the errors it then fixes.
- Speed: wall time per stage, RTF = stage seconds / audio seconds, peak RSS of the process, the
  1-minute load average at start and end. Model loads are separate rows.

Hardware: WSL2 Ubuntu on the dev PC, Intel Core i5-11320H (4 cores / 8 threads), 4.9 GB RAM
visible to WSL, **CPU only**: the RTX 3050 4 GB is unusable until the Windows NVIDIA driver is
updated (529.04 is too old for CUDA 12.8 wheels, see DEVELOPMENT_PLAN Phase 0). Four other
agents ran tests on the same machine during these runs; the load average is recorded per run and
speed numbers are upper bounds, not clean baselines (accuracy is unaffected: two v3 runs at load
averages 10 and 5-10 gave identical WER).

### Finding: empty chunks from Parakeet TDT, fixed

The first run on `ami-es2002a-8min` (v3 int8) measured WER 36.7 % (S 24, D 237, I 40) with
deletions clustered in a few time ranges. Transcribing the planned chunks one by one showed that
the TDT decoder returns an **empty transcript** for some chunks that start mid-phrase (chunk
265.6-276.9 s: "" unpadded; with 0.5 s of silence before and after: "and uh when planet the
events becomes real, uh I'm gonna be up there with them"); peak or RMS normalisation did not
help, padding did. `ParakeetOnnxBackend.transcribe_chunks` now pads every chunk with 0.5 s of
silence on both sides and shifts word times back (`CHUNK_PAD_S`, unit test
`test_bench_asr_padding.py`). Same audio, same settings after the fix: **WER 26.1 %** (D 237 ->
149). The pre-fix JSON was overwritten by the re-run with the same file name; the numbers above
are from that run's console output. Meetings transcribed before this fix keep their transcript
until reprocessed from `asr`.

### Results

ASR only, 8-minute sample (`ami-es2002a-8min`), int8, CPU:

| Model (onnx-asr id) | WER | CER | S / D / I | Start within 100 / 250 ms (median error) | Terms before -> after glossary | ASR s (RTF) | Load avg | Peak RSS |
|---|---|---|---|---|---|---|---|---|
| `nemo-parakeet-tdt-0.6b-v3` (default) | **26.1 %** | 23.7 % | 30 / 149 / 35 | 61.8 % / 92.5 % (79 ms) | 9/10 -> 10/10 | 326.8 (0.68) | 4.8 -> 9.9 | 2469 MB |
| `nemo-parakeet-tdt-0.6b-v2` | **20.6 %** | 17.3 % | 30 / 80 / 59 | 71.4 % / 95.9 % (66 ms) | 8/10 -> 9/10 | 123.8 (0.26) | 2.1 -> 5.0 | 2841 MB |

WER after glossary correction: 25.8 % (v3), 20.3 % (v2): the only correction in both runs was
"kickoff meeting" -> "kick-off meeting" (an exact case/hyphen-insensitive fuzzy match, score
100); there were no false corrections. The single "false insertion" of PowerPoint is real speech
before the meeting starts (0-30 s, "you've already produced a PowerPoint presentation") that the
AMI annotators did not transcribe. v2 missed one of four "remote control" occurrences. ASR
model load: v3 22.8 s from the local cache; v2 185.7 s including its first download (631 MB
int8 from `istupakov/parakeet-tdt-0.6b-v2-onnx`, into `vendor/huggingface`). Earlier quiet-machine reference point (Phase 2, before the
padding fix): v3 ASR 83 s for the same 8 minutes (RTF 0.17).

ASR + diarization + alignment, 60-second fixture (`ami-es2002a-60s`), v3 int8, CPU, load average
2.3 -> 3.7:

| Metric | Value |
|---|---|
| WER / CER | 14.6 % / 12.7 % (S 5, D 13, I 1, N 130) |
| DER (collar 0.25 s, overlap scored) | **16.6 %** (false alarm 0.3 %, missed 0.9 %, confusion 15.3 %) |
| JER | 69.6 % |
| Speakers reference / found | 4 / 2 |
| Word start within 100 / 250 ms | 59.8 % / 91.1 % (median 83 ms) |
| Terms | 5/5 before and after glossary |
| Time (RTF) | ASR 16.8 s (0.28), diarization 169.1 s (2.82), alignment < 0.01 s; loads: ASR 17.1 s, pyannote 22.9 s |
| Peak RSS | 2800 MB |

On 60 s pyannote keeps two of the four voices apart: the two speakers with a single short
introduction each are absorbed into other clusters. DER stays low because they speak little, but
JER (an average over speakers) is high. Diarization on CPU runs at about 3x real time (Phase 2:
1627 s for the 8-minute sample), so it needs the GPU for daily use.

ASR only, whole meeting (`ami-es2002a-full`, 1272.6 s, 2416 normalised reference words), int8,
CPU:

| Model | WER | CER | S / D / I | Start within 100 / 250 ms (median error) | Terms before -> after glossary | ASR s (RTF) | Load avg | Peak RSS |
|---|---|---|---|---|---|---|---|---|
| v3 (default) | **26.3 %** (26.2 % after glossary) | 22.2 % | 112 / 403 / 120 | 64.3 % / 94.6 % (72 ms) | 26/27 (96.3 %) -> **27/27 (100 %)** | 129.1 (0.10) | 4.8 -> 4.0 | 2837 MB |
| v2 | **22.9 %** (22.8 % after glossary) | 18.6 % | 99 / 265 / 189 | 70.8 % / 96.0 % (64 ms) | 25/27 (92.6 %) -> **26/27 (96.3 %)** | 324.1 (0.25) | 0.3 -> 5.1 | 2810 MB |

v2 is more accurate than v3 on this English meeting in both samples (fewer deletions, more
insertions); v3 recognises the domain terms slightly better. Speed cannot be ranked from these
runs: on the 8-minute sample v2 was faster, on the whole meeting v3 was, each under different
background load. All runs fit in 2.9 GB peak RSS (ASR int8 model ~1.5 GB resident plus
activations for 60 s chunks).

### Finding: two false glossary corrections, fixed

The first scoring of the whole-meeting runs showed two wrong fuzzy corrections: "market in" ->
"marketing" (score 94, two real words joined) and "um remote controls" -> "remote control"
(score 90, the window already contained the correct term). The engine now (engine version 2)
never rewrites a window that already contains the correctly spelled term plus more, and joins
several words into a shorter term only when the letters match exactly ("Power Point" ->
"PowerPoint"; split-and-misspelled terms need an alias). The stored hypotheses of all reports
were rescored with `meetmind bench rescore` (no audio re-run): the false corrections are gone,
the correct ones ("kickoff meeting" -> "kick-off meeting") remain, and the numbers in this file
are the rescored ones. Across all five runs the glossary now made only that one correction and no
false correction; term false insertions are the same before and after the glossary.

### Plan targets

| Target | Measured | Status |
|---|---|---|
| WER < 10 % | 26.3 % (v3) / 22.9 % (v2) on the whole AMI ES2002a Mix-Headset meeting; 26.1 % / 20.6 % on 8 min; 14.6 % (v3) on the 60 s excerpt | **Not met** on this data. Long-form mixed meeting audio with overlapping speech and backchannels; most errors are deletions of overlapped or quiet speech. Needs re-measurement on the company's own recordings and with the GPU-only models below |
| Term accuracy > 95 % | Whole meeting (27 occurrences): v3 96.3 % -> 100 % after glossary, v2 92.6 % -> 96.3 %. 8 min (10): v3 90 % -> 100 %, v2 80 % -> 90 % | **Met after glossary correction** on the whole meeting for both models (v3 also before it); not met by v2 on the 8-minute sample. 27 occurrences of 12 scenario terms is a small sample; the company's own vocabulary and recordings are the real test |
| DER < 20 % | 16.6 % on the 60 s fixture (2 of 4 speakers found, JER 69.6 %) | **Met on 60 s only**; not measured on longer audio in Phase 8 (CPU diarization of 8 min takes about 27 min) |
| Word timestamps: 90 % within 100 ms | Whole meeting: 64.3 % (v3), 70.8 % (v2) within 100 ms, 94.6 % / 96.0 % within 250 ms; 8 min: 61.8 % / 71.4 %; 60 s: 59.8 % | **Not met** at 100 ms; met at 250 ms. AMI word times come from forced alignment, so part of the gap is reference precision; per-word timing from TDT frames is 80 ms granular |
| Search < 1 s | not measured by this harness (Phase 4 search) | **Not measurable here** |

### Not done yet (and why)

- **GPU size table** (RTX 3050 4 GB and larger cards): needs the NVIDIA Windows driver update
  (>= 570) on the dev PC, or a run on the production GPU server.
- **Cohere Transcribe 2.0 (Nano / 2B)**: needs a `cohere` extra with transformers >= 5.27 and an
  ASR backend; not installed (dependency installs were out of scope for this phase).
- **NeMo Parakeet + GPU phrase boosting**: needs the `worker-nemo` image and a working GPU.
  `meetmind glossary export-nemo -o phrases.txt` already writes the key-phrase file it would use.
- **Nemotron 3 diarization A/B**: needs NeMo 3.0 and a GPU.
- **Diarization on the 8-minute and full meeting** with DER: possible on CPU (about 3x real
  time) but not run during this phase because of the shared machine; run
  `meetmind bench run --dataset ami-es2002a-8min --diar` on a quiet machine or with the GPU.

### Reproduce

```
cd backend
uv run meetmind bench build-ami          # rebuild references from vendor/datasets/ami/*.zip
uv run meetmind bench list
uv run meetmind bench run --dataset ami-es2002a-8min                       # default model
uv run meetmind bench run --dataset ami-es2002a-8min --asr-model nemo-parakeet-tdt-0.6b-v2
uv run meetmind bench run --dataset ami-es2002a-60s --diar                 # needs HF_TOKEN
```

## Speaker identification

Model: WeSpeaker ResNet34 embedding bundled with `pyannote/speaker-diarization-community-1`
(256-d, loaded from the local snapshot in `vendor/huggingface`). Hardware: WSL2 on the dev PC,
CPU only (the RTX 3050 is unusable until the NVIDIA driver update, see DEVELOPMENT_PLAN Phase 0).

### Calibration (2026-12-13)

Command:

```
uv run meetmind speakers calibrate --meeting <id of the 8-minute AMI ES2002a meeting> --probe-s 10
uv run meetmind speakers calibrate --meeting <same> --probe-s 20 --json
```

Input: the stored normalized audio and pyannote diarization of the first 8 minutes of AMI
ES2002a (Mix-Headset, 4 participants; diarization found 4 clusters, see Phase 2). Exclusive
segments >= 1.5 s: SPEAKER_00 3 segments / 33.0 s, SPEAKER_01 12 / 57.3 s, SPEAKER_02 3 / 11.9 s,
SPEAKER_03 24 / 180.0 s.

Method: an "enrollment-like" probe (consecutive segments of one cluster adding up to `probe_s`
seconds, embedded and averaged like an enrollment sample) is compared with the centroid of the
rest of the same cluster (same speaker) and with the centroid of every other cluster (different
speaker). Labels come from the diarization, not from a human reference.

| Probe length | Same speaker (n, min / p50 / max) | Different speakers (n, min / p50 / p95 / max) | Gap same - best other (min) | EER |
|---|---|---|---|---|
| 10 s | 16, 0.771 / 0.903 / 0.950 | 48, -0.000 / 0.107 / 0.251 / 0.288 | 0.490 | 0.0 |
| 20 s | 7, 0.926 / 0.935 / 0.962 | 21, 0.026 / 0.073 / 0.144 / 0.186 | 0.749 | 0.0 |

The calibration command suggested a threshold of 0.53 (10 s probes) / 0.56 (20 s probes), the
middle of the gap between the classes, and a margin of 0.15 (capped). Chosen defaults:
`MM_SPEAKER_MATCH_THRESHOLD=0.55`, `MM_SPEAKER_MATCH_MARGIN=0.10`.

Why not higher: these are in-session numbers (probe and reference from the same recording,
microphone and room). An enrollment recorded on a laptop microphone and matched against meeting
audio scores lower for the same person; a threshold at 0.55 leaves room for that while staying
about 0.26 above the highest different-speaker score observed. The margin is smaller than
suggested for the same reason (cross-session gaps shrink). Re-run the calibration on your own
recordings (`--meeting <id>` on a processed meeting) once real enrollments exist; Phase 8 adds a
cross-session evaluation.

Run cost: 46 s wall time including the download of the audio from object storage; peak RSS
760 MB; model load 1-5 s on CPU.

Limitations: one meeting, four speakers, labels from diarization (diarization errors become
calibration noise), small number of probes for the 20 s setting.

### End-to-end run with the models (2026-12-13)

`uv run pytest tests/pipeline/test_speaker_identification.py -m models -s` (CPU, the machine was
also running the Phase 8 benchmark):

| Step | Result |
|---|---|
| Enrollment request (12 s WAV clip of the project manager, AMI ES2002a excerpt 14.5-26.5 s) | 15.7 s end to end (upload, ffmpeg decode, child process start, Silero VAD, embedding); 8.7 s of speech used; child process peak RSS 680 MB, model load 0.9 s |
| `identify_speakers` on the 60 s excerpt (pyannote found 2 clusters) | 9.0 s wall: model load 1.3 s, 2 cluster centroids in 8.8 s |
| Manager cluster vs profile | cosine 0.939, labelled with the enrolled user (`voiceprint`) |
| Other cluster vs profile | cosine 0.044, left anonymous |

The enrollment clip is cut from the same recording it is matched against, so the 0.939 is an
in-session score (consistent with the calibration's 0.77-0.95). Cross-session accuracy needs
enrollments recorded by real people on their own microphones and is not measured yet.
