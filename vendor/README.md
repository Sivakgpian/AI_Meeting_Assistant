# vendor/: downloaded model weights

Every model MeetMind downloads is stored here instead of in user caches, so one folder holds
everything and deleting it frees all model disk space. The folder is git-ignored except for this
file; models are fetched again automatically on first use.

| Folder | What | Filled by |
|---|---|---|
| `huggingface/hub/models--istupakov--parakeet-tdt-0.6b-v3-onnx` | Parakeet TDT 0.6B v3 ASR, ONNX int8 (CC-BY-4.0) | worker, ASR stage (onnx-asr) |
| `huggingface/hub/models--istupakov--silero-vad-onnx` | Silero VAD (MIT) | worker, VAD stage (onnx-asr) |
| `huggingface/hub/models--pyannote--speaker-diarization-community-1` | pyannote community-1 diarization incl. segmentation and embedding models (CC-BY-4.0, gated: needs `HF_TOKEN`) | worker, diarize stage |
| `torch/` | torch hub cache (empty unless a backend uses torch hub) | worker |
| `ollama/` | local LLM weights (for example `qwen3.5:2b`) when Ollama runs on the Windows dev host | Ollama, via `OLLAMA_MODELS` (see `infra/scripts/windows-ollama-setup.ps1`) |

How the paths are set: the backend sets `HF_HOME=<vendor>/huggingface` and
`TORCH_HOME=<vendor>/torch` when it loads its settings (`meetmind/core/settings.py`). Override
the location with `MM_MODELS_DIR` (for example a fast local disk on a production server); explicit
`HF_HOME` / `TORCH_HOME` environment variables take precedence.

The Hugging Face cache stores files once under `huggingface/hub/blobs/` and links them from each
model's `snapshots/` folder, so sizes per model folder look small; the blobs hold the weights.
