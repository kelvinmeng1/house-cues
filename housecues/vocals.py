"""Find sung or spoken sections, using Meta's Demucs model to isolate the vocal."""

from __future__ import annotations

import importlib.util
import os
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .audio import SAMPLE_RATE

MODELS = Path(__file__).parent / "models"
N_FFT, HOP = 4096, 1024
FRAME_RATE = SAMPLE_RATE / HOP
CHUNK = 343980  # samples Demucs takes at once, 7.8 seconds, fixed by how it was trained
OVERLAP = CHUNK // 4
VOCALS = 3  # its outputs are drums, bass, other and vocals


@dataclass(frozen=True)
class Section:
    start: float
    end: float
    level: float = 1.0

    @property
    def length(self) -> float:
        return self.end - self.start


def _on_apple_silicon() -> Callable[[np.ndarray], np.ndarray]:
    """Runs on the graphics chip, and on the processor for any chunk that the graphics chip fails twice."""
    import mlx.core as mx
    from demucs_mlx import Separator

    # The package leaves a note beside the model it loads. Inside the app that would break the app's signature.
    with tempfile.TemporaryDirectory() as folder:
        for file in MODELS.glob("htdemucs*"):
            (Path(folder) / file.name).symlink_to(file)
        os.environ.update(DEMUCS_MLX_CACHE_DIR=folder, DEMUCS_MLX_NO_DOWNLOAD="1")
        model = Separator("htdemucs").model
    model = getattr(model, "models", [model])[0]
    mx.set_cache_limit(1 << 29)  # otherwise it holds on to gigabytes between chunks
    graphics = mx.default_device()

    def run(chunk: np.ndarray) -> np.ndarray:
        # macOS stops work on the graphics chip when it takes too long, as it can while other apps are busy.
        for device in (graphics, graphics, mx.cpu):
            mx.set_default_device(device)
            try:
                return np.array(model(mx.array(chunk[None]))[0, VOCALS])
            except RuntimeError:
                if device == mx.cpu:
                    raise
            finally:
                mx.set_default_device(graphics)
        raise AssertionError("unreachable")

    return run


def _on_processor() -> Callable[[np.ndarray], np.ndarray]:
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.log_severity_level = 3
    session = ort.InferenceSession(str(MODELS / "htdemucs.onnx"), options, providers=["CPUExecutionProvider"])
    return lambda chunk: session.run(["stems"], {"mix": chunk[None]})[0][0, VOCALS]


def _power(stereo: np.ndarray) -> np.ndarray:
    """Per frame: energy in the range that carries a voice. Kick, bass and hats outside it would swamp the ratio."""
    lo, hi = int(200 * N_FFT / SAMPLE_RATE), int(5000 * N_FFT / SAMPLE_RATE)
    window = np.hanning(N_FFT + 1)[:-1].astype(np.float32)
    padded = np.pad(stereo, ((0, 0), (N_FFT // 2, N_FFT + HOP)))
    views = np.lib.stride_tricks.sliding_window_view(padded, N_FFT, axis=1)[:, ::HOP]
    power = np.zeros(stereo.shape[1] // HOP + 1, np.float32)
    for start in range(0, len(power), 512):
        part = views[:, start : min(start + 512, len(power))]
        spectrum = np.fft.rfft(part * window, axis=2)[:, :, lo:hi]
        power[start : start + part.shape[1]] = (np.abs(spectrum) ** 2).sum(axis=(0, 2))
    return power


class VocalDetector:
    """Loads the model once and reuses it for every track."""

    def __init__(self, separate: Callable[[np.ndarray], np.ndarray] | None = None) -> None:
        if separate is None:
            separate = _on_apple_silicon() if importlib.util.find_spec("demucs_mlx") else _on_processor()
        self._separate = separate

    def isolate(self, stereo: np.ndarray, progress: Callable[[float], None] = lambda _: None) -> np.ndarray:
        """The vocal on its own. Neighbouring chunks fade into each other."""
        total = stereo.shape[1]
        fade = np.linspace(0, 1, OVERLAP + 1, dtype=np.float32)[1:]
        weights = np.ones(CHUNK, np.float32)
        weights[:OVERLAP], weights[-OVERLAP:] = fade, fade[::-1]
        vocal, weight = np.zeros_like(stereo), np.zeros(total, np.float32)
        for start in range(0, total, CHUNK - OVERLAP):
            chunk = stereo[:, start : start + CHUNK]
            size = chunk.shape[1]
            found = self._separate(np.pad(chunk, ((0, 0), (0, CHUNK - size))))
            vocal[:, start : start + size] += found[:, :size] * weights[:size]
            weight[start : start + size] += weights[:size]
            progress(min(1.0, (start + size) / total))
        return vocal / weight

    def activity(
        self, stereo: np.ndarray, progress: Callable[[float], None] = lambda _: None
    ) -> tuple[np.ndarray, np.ndarray]:
        """Per frame: vocal level (RMS-like) and the vocal's share of the mix, 0 to 1."""
        vocal = self.isolate(stereo, progress)
        voice, backing = _power(vocal), _power(stereo - vocal)
        return np.sqrt(voice) / N_FFT, voice / (voice + backing + 1e-9)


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


def lasting(sections: Sequence[Section], bar_seconds: float) -> Section | None:
    """From where the vocals first begin to where they end for good.

    A few seconds of voice far from any other, such as a tag in the outro or a sound that fooled
    the model, would move the whole beginning or end. So vocals within 8 measures of each other
    count as one group, and the first and last groups need 4 measures of voice.
    """
    groups: list[list[Section]] = []
    for section in sorted(sections, key=lambda s: s.start):
        if groups and section.start - groups[-1][-1].end < 8 * bar_seconds:
            groups[-1].append(section)
        else:
            groups.append([section])
    # With nothing but short bits, those are the vocals.
    clear = [g for g in groups if sum(s.length for s in g) >= 4 * bar_seconds] or groups
    return Section(clear[0][0].start, clear[-1][-1].end) if clear else None
