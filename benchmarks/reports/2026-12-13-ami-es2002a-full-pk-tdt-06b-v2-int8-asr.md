# Benchmark: ami-es2002a-full / nemo-parakeet-tdt-0.6b-v2 (int8)

- Started: 2026-12-13T11:00:02+00:00; glossary and scores recomputed 2026-12-13T11:12:39+00:00 (`bench rescore`)
- Audio: `benchmarks/datasets/samples/ES2002a.Mix-Headset.wav` (1272.6 s, 4 reference speakers, 2557 reference words)
- Device: cpu; CPU: 11th Gen Intel(R) Core(TM) i5-11320H @ 3.20GHz (8 threads); RAM visible: 4918 MB; 1-min load average 0.26 at start, 5.06 at end
- ASR: parakeet_onnx `nemo-parakeet-tdt-0.6b-v2` quantization int8, chunks <= 60 s, overlap 5 s
- Diarization: off
- Packages: onnx-asr 0.13.0, onnxruntime 1.32.0, torch 2.15.0+cpu, pyannote.audio 4.2.0, jiwer 4.0.0, pyannote.metrics 4.3.0

## Accuracy

| Metric | Value |
|---|---|
| WER | 22.9 % (S 99, D 265, I 189, N 2416) |
| CER | 18.6 % |
| WER after glossary correction | 22.8 % |
| Word start within 100 ms / 250 ms | 70.8 % / 96.0 % (2034 matched words, median error 64.0 ms) |
| Term accuracy | 92.6 % (25/27, 3 false insertions) |
| Term accuracy after glossary | 96.3 % (26/27, 3 false insertions) |

## Speed and memory (per stage)

| Stage | Seconds | RTF | Peak RSS (MB) | Details |
|---|---|---|---|---|
| preprocess | 0.86 | 0.0007 | 208.4 | duration_s=1272.64, source_sample_rate=16000 |
| vad_load | 0.42 | 0.0003 | 253.5 |  |
| vad | 6.52 | 0.0051 | 332.5 | regions=259, speech_s=828.02 |
| asr_load | 6.59 | 0.0052 | 1528.6 | device=cpu, device_reason=nvidia-smi not available |
| asr | 324.09 | 0.2547 | 2810.1 | chunks=62, words=2367, segments=192 |
| correct | 0.02 | 0.0000 | 2810.1 | corrections=1 |

RTF of processing stages (model loads excluded): 0.2605; including loads: 0.266. Process peak RSS: 2810.1 MB.

## Terms

| Term | In reference | Recognised | Recognised after glossary | False insertions (before / after) |
|---|---|---|---|---|
| remote control | 15 | 14 | 14 | 2 / 2 |
| user interface | 2 | 2 | 2 | 0 / 0 |
| industrial designer | 2 | 2 | 2 | 0 / 0 |
| project manager | 1 | 1 | 1 | 0 / 0 |
| marketing | 4 | 4 | 4 | 0 / 0 |
| PowerPoint | 0 | 0 | 0 | 1 / 1 |
| whiteboard | 1 | 1 | 1 | 0 / 0 |
| functional design | 1 | 1 | 1 | 0 / 0 |
| kick-off meeting | 1 | 0 | 1 | 0 / 0 |

## Glossary corrections

| Time | Original | Replacement | Score |
|---|---|---|---|
| 57.07 s | kickoff meeting | kick-off meeting | 100.0 |
