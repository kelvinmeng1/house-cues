"""Beatgrids: read from rekordbox, or estimated for files rekordbox has not analysed."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Tempo:
    """One rekordbox TEMPO entry: from `start`, beats come at `bpm`."""

    start: float  # seconds
    bpm: float
    beat: int = 1  # position in the bar of the beat at `start`, 1 to 4


@dataclass(frozen=True)
class Grid:
    times: np.ndarray  # seconds, one per beat
    positions: np.ndarray  # 1 to 4, position in the bar

    @property
    def downbeats(self) -> np.ndarray:
        """Beat indexes that start a full measure."""
        return np.flatnonzero(self.positions == 1)

    def nearest(self, seconds: float) -> int:
        return int(np.abs(self.times - seconds).argmin())

    def at_or_before(self, seconds: float, tolerance: float = 0.05) -> int:
        return max(0, int(np.searchsorted(self.times, seconds + tolerance, side="right")) - 1)

    def at_or_after(self, seconds: float, tolerance: float = 0.05) -> int:
        i = int(np.searchsorted(self.times, seconds - tolerance, side="left"))
        return min(i, len(self.times) - 1)


def build(tempos: list[Tempo], duration: float) -> Grid:
    """Expand TEMPO entries into individual beats up to `duration`."""
    tempos = sorted((t for t in tempos if t.bpm > 0), key=lambda t: t.start)
    if not tempos:
        raise ValueError("No beatgrid")
    times: list[np.ndarray] = []
    positions: list[np.ndarray] = []
    for i, tempo in enumerate(tempos):
        period = 60.0 / tempo.bpm
        end = tempos[i + 1].start if i + 1 < len(tempos) else duration
        # Stop half a beat early so the last beat is not doubled by the next entry.
        limit = end - period / 2 if i + 1 < len(tempos) else end
        count = max(0, int(np.ceil((limit - tempo.start) / period)))
        steps = np.arange(count)
        times.append(tempo.start + steps * period)
        positions.append((tempo.beat - 1 + steps) % 4 + 1)
    all_times = np.concatenate(times)
    keep = (all_times >= 0) & (all_times < duration)
    if keep.sum() < 8:
        raise ValueError("The beatgrid does not cover the track")
    return Grid(all_times[keep], np.concatenate(positions)[keep])


def onset_envelope(spectrum: np.ndarray, low: int, high: int) -> np.ndarray:
    """How much louder each frame is than the last, over the FFT bins low..high."""
    level = np.log1p(100 * spectrum[:, low:high])
    rise = np.maximum(0, np.diff(level, axis=0, prepend=level[:1])).mean(axis=1)
    return rise


def abrupt_start(mono: np.ndarray, rate: int) -> float | None:
    """When the music starts, if it starts at full tilt rather than fading in."""
    level = np.abs(mono[: rate * 5])
    peak = float(np.percentile(np.abs(mono[::97]), 99))
    loud = np.flatnonzero(level > peak * 0.3)
    audible = np.flatnonzero(level > peak * 0.02)
    if len(loud) and len(audible) and loud[0] - audible[0] < 0.03 * rate:
        return float(loud[0] / rate)
    return None


def _pulse(envelope: np.ndarray, frame_rate: float, bpm: float, offsets: np.ndarray) -> np.ndarray:
    """Mean envelope on the beats of a constant grid, for each starting offset (seconds)."""
    period = 60.0 / bpm
    count = int((len(envelope) / frame_rate - period) / period)
    positions = (offsets[:, None] + np.arange(count) * period) * frame_rate
    index = np.clip(np.rint(positions).astype(int), 0, len(envelope) - 1)
    return envelope[index].mean(axis=1)


def _best_pulse(envelope: np.ndarray, frame_rate: float, bpms: np.ndarray, steps: int) -> tuple[float, float, float]:
    """Best (score, bpm, offset) over some tempos and `steps` starting offsets within a beat."""
    best = (-1.0, 0.0, 0.0)
    for bpm in bpms:
        offsets = np.arange(steps) * (60.0 / bpm / steps)
        scores = _pulse(envelope, frame_rate, bpm, offsets)
        i = int(scores.argmax())
        if scores[i] > best[0]:
            best = (float(scores[i]), float(bpm), float(offsets[i]))
    return best


def estimate_tempo(
    spectrum: np.ndarray, frame_rate: float, bin_hz: float, start_hint: float | None = None
) -> tuple[float, float]:
    """Constant tempo (110 to 140) and the time of the first beat. Returns (bpm, start).

    `start_hint` is where the music abruptly begins. Most releases start right on a beat, so that
    settles which pulse is the beat when a syncopated bass line is as strong as the kick.
    """
    kick = onset_envelope(spectrum, 1, max(3, int(160 / bin_hz)))
    wide = onset_envelope(spectrum, 1, int(10000 / bin_hz))
    envelope = kick / (kick.mean() + 1e-9) + wide / (wide.mean() + 1e-9)
    envelope = np.convolve(envelope, [0.25, 0.5, 0.25], mode="same")

    # Coarse on one minute from the middle, where a small tempo error matters little.
    middle, half = len(envelope) // 2, int(30 * frame_rate)
    part = envelope[max(0, middle - half) : middle + half]
    coarse = _best_pulse(part, frame_rate, np.arange(110, 140, 0.25), 24)[1]
    score, bpm, start = _best_pulse(envelope, frame_rate, np.arange(coarse - 0.4, coarse + 0.4, 0.01), 48)
    # Produced music nearly always has a round tempo, so prefer one if it fits as well.
    for candidate in (round(bpm), round(bpm * 2) / 2):
        if abs(candidate - bpm) < 0.06:
            rounded = _best_pulse(envelope, frame_rate, np.array([float(candidate)]), 96)
            if rounded[0] > score * 0.97:
                score, bpm, start = rounded
                break

    if start_hint is not None:
        nearby = start_hint + np.linspace(-0.02, 0.03, 26)
        scores = _pulse(envelope, frame_rate, bpm, nearby)
        if scores.max() > score * 0.55:
            start = float(nearby[scores.argmax()])
    period = 60.0 / bpm
    while start >= period:
        start -= period
    return bpm, max(0.0, start)
