"""Find sung or spoken sections, using Deezer's Spleeter model to isolate the vocal."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .audio import SAMPLE_RATE

MODELS = Path(__file__).parent / "models"
N_FFT, HOP, BINS, FRAMES = 4096, 1024, 1024, 512  # fixed by how Spleeter was trained
FRAME_RATE = SAMPLE_RATE / HOP


@dataclass(frozen=True)
class Section:
    start: float
    end: float
    level: float = 1.0

    @property
    def length(self) -> float:
        return self.end - self.start


class VocalDetector:
    """Loads the model once and reuses it for every track."""

    def __init__(self) -> None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.log_severity_level = 3
        self._vocals, self._backing = (
            ort.InferenceSession(str(MODELS / f"{stem}.fp16.onnx"), options, providers=["CPUExecutionProvider"])
            for stem in ("vocals", "accompaniment")
        )

    def activity(
        self, stereo: np.ndarray, progress: Callable[[float], None] = lambda _: None
    ) -> tuple[np.ndarray, np.ndarray]:
        """Per frame: vocal level (RMS-like) and the vocal's share of the mix, 0 to 1."""
        count = stereo.shape[1] // HOP + 1
        padded = np.pad(stereo, ((0, 0), (N_FFT // 2, N_FFT + HOP)))
        window = np.hanning(N_FFT + 1)[:-1].astype(np.float32)
        views = np.lib.stride_tricks.sliding_window_view(padded, N_FFT, axis=1)[:, ::HOP]
        # The range that carries a voice. Kick, bass and hats outside it would swamp the ratio.
        lo, hi = int(200 * N_FFT / SAMPLE_RATE), int(5000 * N_FFT / SAMPLE_RATE)
        level, share = np.zeros(count, np.float32), np.zeros(count, np.float32)
        for start in range(0, count, FRAMES):
            stop = min(start + FRAMES, count)
            block = np.zeros((2, 1, FRAMES, BINS), np.float32)
            spectrum = np.abs(np.fft.rfft(views[:, start:stop] * window, axis=2))
            block[:, 0, : stop - start] = spectrum[:, :, :BINS]
            vocal = self._vocals.run(None, {"x": block})[0][:, 0, : stop - start, lo:hi]
            backing = self._backing.run(None, {"x": block})[0][:, 0, : stop - start, lo:hi]
            v, b = (vocal**2).sum(axis=(0, 2)), (backing**2).sum(axis=(0, 2))
            level[start:stop] = np.sqrt(v) / N_FFT
            share[start:stop] = v / (v + b + 1e-9)
            progress(stop / count)
        return level, share


def find_sections(level: np.ndarray, share: np.ndarray, bar_seconds: float) -> list[Section]:
    """Turn frame levels into vocal sections, joined across short breaths and gaps."""
    width = max(1, int(0.25 * FRAME_RATE))
    kernel = np.ones(width) / width
    level = np.convolve(level, kernel, mode="same")
    share = np.convolve(share, kernel, mode="same")
    reference = max(0.03, float(np.percentile(level, 95)) if level.size else 0.0)
    # A strong frame proves there is a voice. The weaker level then finds its true edges.
    strong = (level > 0.35 * reference) & (level > 0.02) & (share > 0.33)
    weak = (level > 0.12 * reference) & (level > 0.008) & (share > 0.12)

    runs: list[list[int]] = []
    edges = np.flatnonzero(np.diff(np.concatenate([[0], weak.astype(np.int8), [0]])))
    for start, stop in zip(edges[::2], edges[1::2], strict=True):
        if strong[start:stop].sum() < 0.2 * FRAME_RATE:
            continue
        if runs and start - runs[-1][1] < 2 * bar_seconds * FRAME_RATE:
            runs[-1][1] = int(stop)
        else:
            runs.append([int(start), int(stop)])

    sections = []
    for start, stop in runs:
        voiced = strong[start:stop].sum() / FRAME_RATE
        if (stop - start) / FRAME_RATE < bar_seconds or voiced < 0.5 * bar_seconds:
            continue  # a stray shout or a synth that sounded like a voice
        sections.append(Section(start / FRAME_RATE, stop / FRAME_RATE, float(voiced)))
    return sections
