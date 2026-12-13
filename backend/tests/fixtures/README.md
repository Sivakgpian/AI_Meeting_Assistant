# Test fixtures

| File | Source | License | Use |
|---|---|---|---|
| `librispeech_1.flac` … `librispeech_4.flac` | LibriSpeech ASR corpus (dev-clean, read audiobook speech) | CC BY 4.0 | Phase 1 upload-to-transcript pipeline test (`librispeech_1.flac`); spare clips |
| `ami_es2002a_4spk_60s.flac` | AMI Meeting Corpus, meeting ES2002a, `Mix-Headset` track, 76.5 s to 136.5 s, re-encoded 16 kHz mono FLAC | CC BY 4.0 (AMI Consortium) | Phase 2 diarization test: four participants introduce themselves (designer, project manager, marketing, user interface) |

The AMI excerpt was cut with:

```
ffmpeg -ss 76.5 -t 60 -i ES2002a.Mix-Headset.wav -ac 1 -ar 16000 -c:a flac ami_es2002a_4spk_60s.flac
```

Tests marked `models` download the ASR and diarization weights on first run and need a valid
`HF_TOKEN` for pyannote; CI runs `pytest -m "not models"`.
