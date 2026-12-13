# Benchmark: ami-es2002a-full / nemo-parakeet-tdt-0.6b-v3 (int8)

- Started: 2026-12-13T11:06:36+00:00; glossary and scores recomputed 2026-12-13T11:12:39+00:00 (`bench rescore`)
- Audio: `benchmarks/datasets/samples/ES2002a.Mix-Headset.wav` (1272.6 s, 4 reference speakers, 2557 reference words)
- Device: cpu; CPU: 11th Gen Intel(R) Core(TM) i5-11320H @ 3.20GHz (8 threads); RAM visible: 4918 MB; 1-min load average 4.82 at start, 4.02 at end
- ASR: parakeet_onnx `nemo-parakeet-tdt-0.6b-v3` quantization int8, chunks <= 60 s, overlap 5 s
- Diarization: off
- Packages: onnx-asr 0.13.0, onnxruntime 1.32.0, torch 2.15.0+cpu, pyannote.audio 4.2.0, jiwer 4.0.0, pyannote.metrics 4.3.0

## Accuracy

| Metric | Value |
|---|---|
| WER | 26.3 % (S 112, D 403, I 120, N 2416) |
| CER | 22.2 % |
| WER after glossary correction | 26.2 % |
| Word start within 100 ms / 250 ms | 64.3 % / 94.6 % (1885 matched words, median error 72.0 ms) |
| Term accuracy | 96.3 % (26/27, 3 false insertions) |
| Term accuracy after glossary | 100.0 % (27/27, 3 false insertions) |

## Speed and memory (per stage)

| Stage | Seconds | RTF | Peak RSS (MB) | Details |
|---|---|---|---|---|
| preprocess | 1.41 | 0.0011 | 207.9 | duration_s=1272.64, source_sample_rate=16000 |
| vad_load | 0.48 | 0.0004 | 253.2 |  |
| vad | 6.97 | 0.0055 | 332.4 | regions=259, speech_s=828.02 |
| asr_load | 8.89 | 0.0070 | 1560.4 | device=cpu, device_reason=nvidia-smi not available |
| asr | 129.09 | 0.1014 | 2836.8 | chunks=62, words=2212, segments=188 |
| correct | 0.03 | 0.0000 | 2836.8 | corrections=1 |

RTF of processing stages (model loads excluded): 0.108; including loads: 0.1154. Process peak RSS: 2836.8 MB.

## Terms

| Term | In reference | Recognised | Recognised after glossary | False insertions (before / after) |
|---|---|---|---|---|
| remote control | 15 | 15 | 15 | 2 / 2 |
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
| 56.99 s | kickoff meeting | kick-off meeting | 100.0 |
