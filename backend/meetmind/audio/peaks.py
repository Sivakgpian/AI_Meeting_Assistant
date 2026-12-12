"""Waveform peaks for the player: min/max per bucket, 8-bit, from a 16 kHz mono WAV."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf


def compute_peaks(
    wav_path: Path, *, pixels_per_second: float = 20.0, max_points: int = 60_000
) -> dict:
    with sf.SoundFile(str(wav_path)) as snd:
        sr = snd.samplerate
        frames = snd.frames
        duration = frames / sr if sr else 0.0
        n_points = int(min(max_points, max(1, round(duration * pixels_per_second))))
        samples_per_point = max(1, frames // n_points)
        mins: list[int] = []
        maxs: list[int] = []
        block = samples_per_point * 256
        carry = np.zeros(0, dtype=np.float32)
        while True:
            data = snd.read(block, dtype="float32", always_2d=True)
            if len(data) == 0:
                break
            mono = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
            if carry.size:
                mono = np.concatenate([carry, mono])
            usable = (len(mono) // samples_per_point) * samples_per_point
            chunk = mono[:usable].reshape(-1, samples_per_point)
            carry = mono[usable:]
            if len(chunk):
                mins.extend((np.clip(chunk.min(axis=1), -1, 1) * 127).astype(np.int8).tolist())
                maxs.extend((np.clip(chunk.max(axis=1), -1, 1) * 127).astype(np.int8).tolist())
        if carry.size:
            mins.append(int(np.clip(carry.min(), -1, 1) * 127))
            maxs.append(int(np.clip(carry.max(), -1, 1) * 127))
    return {
        "version": 1,
        "sample_rate": sr,
        "duration_s": duration,
        "samples_per_point": samples_per_point,
        "length": len(mins),
        "min": mins,
        "max": maxs,
    }
