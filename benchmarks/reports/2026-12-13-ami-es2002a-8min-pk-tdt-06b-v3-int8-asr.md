# Benchmark: ami-es2002a-8min / nemo-parakeet-tdt-0.6b-v3 (int8)

- Started: 2026-12-13T10:41:41+00:00; glossary and scores recomputed 2026-12-13T11:12:38+00:00 (`bench rescore`)
- Audio: `benchmarks/datasets/samples/ami_ES2002a_first8min.wav` (480.0 s, 4 reference speakers, 878 reference words)
- Device: cpu; CPU: 11th Gen Intel(R) Core(TM) i5-11320H @ 3.20GHz (8 threads); RAM visible: 4918 MB; 1-min load average 4.8 at start, 9.93 at end
- ASR: parakeet_onnx `nemo-parakeet-tdt-0.6b-v3` quantization int8, chunks <= 60 s, overlap 5 s
- Diarization: off
- Packages: onnx-asr 0.13.0, onnxruntime 1.32.0, torch 2.15.0+cpu, pyannote.audio 4.2.0, jiwer 4.0.0, pyannote.metrics 4.3.0

## Accuracy

| Metric | Value |
|---|---|
| WER | 26.1 % (S 30, D 149, I 35, N 821) |
| CER | 23.7 % |
| WER after glossary correction | 25.8 % |
| Word start within 100 ms / 250 ms | 61.8 % / 92.5 % (636 matched words, median error 79.0 ms) |
| Term accuracy | 90.0 % (9/10, 1 false insertions) |
| Term accuracy after glossary | 100.0 % (10/10, 1 false insertions) |

## Speed and memory (per stage)

| Stage | Seconds | RTF | Peak RSS (MB) | Details |
|---|---|---|---|---|
| preprocess | 2.36 | 0.0049 | 158.8 | duration_s=480.0, source_sample_rate=16000 |
| vad_load | 0.97 | 0.0020 | 204.2 |  |
| vad | 7.63 | 0.0159 | 234.8 | regions=120, speech_s=295.9 |
| asr_load | 22.79 | 0.0475 | 1632.7 | device=cpu, device_reason=nvidia-smi not available |
| asr | 326.75 | 0.6807 | 2469.2 | chunks=33, words=742, segments=84 |
| correct | 0.06 | 0.0001 | 2469.2 | corrections=1 |

RTF of processing stages (model loads excluded): 0.7017; including loads: 0.7512. Process peak RSS: 2469.2 MB.

## Terms

| Term | In reference | Recognised | Recognised after glossary | False insertions (before / after) |
|---|---|---|---|---|
| remote control | 4 | 4 | 4 | 0 / 0 |
| user interface | 1 | 1 | 1 | 0 / 0 |
| industrial designer | 1 | 1 | 1 | 0 / 0 |
| project manager | 1 | 1 | 1 | 0 / 0 |
| marketing | 1 | 1 | 1 | 0 / 0 |
| PowerPoint | 0 | 0 | 0 | 1 / 1 |
| whiteboard | 1 | 1 | 1 | 0 / 0 |
| kick-off meeting | 1 | 0 | 1 | 0 / 0 |

## Glossary corrections

| Time | Original | Replacement | Score |
|---|---|---|---|
| 56.99 s | kickoff meeting | kick-off meeting | 100.0 |
