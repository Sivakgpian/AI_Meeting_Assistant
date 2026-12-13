# Benchmark: ami-es2002a-60s / nemo-parakeet-tdt-0.6b-v3 (int8)

- Started: 2026-12-13T10:52:53+00:00; glossary and scores recomputed 2026-12-13T11:12:38+00:00 (`bench rescore`)
- Audio: `backend/tests/fixtures/ami_es2002a_4spk_60s.flac` (60.0 s, 4 reference speakers, 143 reference words)
- Device: cpu; CPU: 11th Gen Intel(R) Core(TM) i5-11320H @ 3.20GHz (8 threads); RAM visible: 4918 MB; 1-min load average 2.31 at start, 3.69 at end
- ASR: parakeet_onnx `nemo-parakeet-tdt-0.6b-v3` quantization int8, chunks <= 60 s, overlap 5 s
- Diarization: pyannote_community1
- Packages: onnx-asr 0.13.0, onnxruntime 1.32.0, torch 2.15.0+cpu, pyannote.audio 4.2.0, jiwer 4.0.0, pyannote.metrics 4.3.0

## Accuracy

| Metric | Value |
|---|---|
| WER | 14.6 % (S 5, D 13, I 1, N 130) |
| CER | 12.7 % |
| WER after glossary correction | 14.6 % |
| Word start within 100 ms / 250 ms | 59.8 % / 91.1 % (112 matched words, median error 83.0 ms) |
| Term accuracy | 100.0 % (5/5, 0 false insertions) |
| Term accuracy after glossary | 100.0 % (5/5, 0 false insertions) |
| DER (collar 0.25 s, overlap scored) | 16.6 % (FA 0.3 %, miss 0.9 %, confusion 15.3 %) |
| JER | 69.6 % |
| Speakers (reference / found) | 4 / 2 |

## Speed and memory (per stage)

| Stage | Seconds | RTF | Peak RSS (MB) | Details |
|---|---|---|---|---|
| preprocess | 0.34 | 0.0057 | 133.2 | duration_s=60.0, source_sample_rate=16000 |
| vad_load | 0.45 | 0.0075 | 179.1 |  |
| vad | 0.69 | 0.0115 | 184.0 | regions=13, speech_s=48.58 |
| asr_load | 17.12 | 0.2854 | 1472.2 | device=cpu, device_reason=nvidia-smi not available |
| asr | 16.77 | 0.2796 | 1870.0 | chunks=3, words=120, segments=14 |
| diarize_load | 22.85 | 0.3808 | 1870.0 | device=cpu, device_reason=torch has no CUDA device (CPU build or driver too old) |
| diarize | 169.12 | 2.8186 | 2799.6 | speakers=2 |
| align | 0.00 | 0.0001 | 2799.6 | turns=7, overlap_words=1, unknown_words=0 |
| correct | 0.01 | 0.0001 | 2799.6 | corrections=0 |

RTF of processing stages (model loads excluded): 3.1157; including loads: 3.7894. Process peak RSS: 2799.6 MB.

## Terms

| Term | In reference | Recognised | Recognised after glossary | False insertions (before / after) |
|---|---|---|---|---|
| remote control | 2 | 2 | 2 | 0 / 0 |
| user interface | 1 | 1 | 1 | 0 / 0 |
| industrial designer | 1 | 1 | 1 | 0 / 0 |
| marketing | 1 | 1 | 1 | 0 / 0 |
