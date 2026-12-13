# Benchmark: ami-es2002a-8min / nemo-parakeet-tdt-0.6b-v2 (int8)

- Started: 2026-12-13T10:35:41+00:00; glossary and scores recomputed 2026-12-13T11:12:38+00:00 (`bench rescore`)
- Audio: `benchmarks/datasets/samples/ami_ES2002a_first8min.wav` (480.0 s, 4 reference speakers, 878 reference words)
- Device: cpu; CPU: 11th Gen Intel(R) Core(TM) i5-11320H @ 3.20GHz (8 threads); RAM visible: 4918 MB; 1-min load average 2.12 at start, 5.01 at end
- ASR: parakeet_onnx `nemo-parakeet-tdt-0.6b-v2` quantization int8, chunks <= 60 s, overlap 5 s
- Diarization: off
- Packages: onnx-asr 0.13.0, onnxruntime 1.32.0, torch 2.15.0+cpu, pyannote.audio 4.2.0, jiwer 4.0.0, pyannote.metrics 4.3.0

## Accuracy

| Metric | Value |
|---|---|
| WER | 20.6 % (S 30, D 80, I 59, N 821) |
| CER | 17.3 % |
| WER after glossary correction | 20.3 % |
| Word start within 100 ms / 250 ms | 71.4 % / 95.9 % (705 matched words, median error 66.0 ms) |
| Term accuracy | 80.0 % (8/10, 1 false insertions) |
| Term accuracy after glossary | 90.0 % (9/10, 1 false insertions) |

## Speed and memory (per stage)

| Stage | Seconds | RTF | Peak RSS (MB) | Details |
|---|---|---|---|---|
| preprocess | 0.93 | 0.0019 | 159.1 | duration_s=480.0, source_sample_rate=16000 |
| vad_load | 1.10 | 0.0023 | 204.6 |  |
| vad | 4.32 | 0.0090 | 235.0 | regions=120, speech_s=295.9 |
| asr_load | 185.73 | 0.3869 | 1677.1 | device=cpu, device_reason=nvidia-smi not available |
| asr | 123.78 | 0.2579 | 2841.0 | chunks=33, words=816, segments=90 |
| correct | 0.01 | 0.0000 | 2841.0 | corrections=1 |

RTF of processing stages (model loads excluded): 0.2688; including loads: 0.6581. Process peak RSS: 2841.0 MB.

## Terms

| Term | In reference | Recognised | Recognised after glossary | False insertions (before / after) |
|---|---|---|---|---|
| remote control | 4 | 3 | 3 | 0 / 0 |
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
| 57.07 s | kickoff meeting | kick-off meeting | 100.0 |
