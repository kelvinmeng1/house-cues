"""Find where the 16-measure phrases start."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .grid import Grid, onset_envelope

BEATS_PER_BAR = 4
PHRASE_BARS = 16

# House is built in 16s, so any other length has to be earned by a clear change in the music.
# Costs are in the same unit as novelty, where an obvious section change scores around 3 to 6.
LENGTH_COST = {16: 0.0, 8: 3.0, 24: 4.0, 4: 6.0, 12: 6.0, 20: 6.0}


@dataclass(frozen=True)
class Phrases:
    beats: list[int]  # beat index of each phrase start
    strength: list[float]  # how much the music changes there


def beat_features(spectrum: np.ndarray, grid: Grid, frame_rate: float, bin_hz: float) -> np.ndarray:
    """One row per beat: loudness in 24 log-spaced bands plus onset strength in three ranges."""
    edges = np.unique(np.rint(np.geomspace(35, 10000, 25) / bin_hz).astype(int))
    bands = [spectrum[:, a:b].mean(axis=1) for a, b in zip(edges[:-1], edges[1:], strict=True)]
    onsets = [
        onset_envelope(spectrum, int(lo / bin_hz), int(hi / bin_hz)) * 4
        for lo, hi in ((30, 160), (160, 2500), (2500, 10000))
    ]
    frames = np.stack([np.log1p(20 * b) for b in bands] + onsets, axis=1)
    marks = np.append(grid.times, 2 * grid.times[-1] - grid.times[-2])
    index = np.clip(np.rint(marks * frame_rate).astype(int), 0, len(frames))
    sums = np.vstack([np.zeros(frames.shape[1]), np.cumsum(frames, axis=0, dtype=np.float64)])
    lengths = np.maximum(1, np.diff(index))[:, None]
    return (sums[index[1:]] - sums[index[:-1]]) / lengths


def novelty(features: np.ndarray, spans: tuple[int, ...] = (4, 16, 32)) -> np.ndarray:
    """How different the music just after each beat is from just before it, in standard scores."""
    sums = np.vstack([np.zeros(features.shape[1]), np.cumsum(features, axis=0)])
    count = len(features)
    beats = np.arange(count)
    total = np.zeros(count)
    for span in spans:
        lo, hi = np.maximum(0, beats - span), np.minimum(count, beats + span)
        before = (sums[beats] - sums[lo]) / np.maximum(1, beats - lo)[:, None]
        after = (sums[hi] - sums[beats]) / np.maximum(1, hi - beats)[:, None]
        change = np.linalg.norm(after - before, axis=1)
        change[:span] *= np.arange(span) / span
        change[count - span :] *= np.arange(span, 0, -1) / span
        total += change
    middle = np.median(total)
    spread = 1.4826 * np.median(np.abs(total - middle)) + 1e-6
    return np.clip((total - middle) / spread, -1, 8)


def first_audible_beat(spectrum: np.ndarray, grid: Grid, frame_rate: float) -> int:
    """The first downbeat with music on it, skipping leading silence."""
    level = np.sqrt((spectrum**2).mean(axis=1))
    threshold = np.percentile(level, 90) * 0.02
    for beat in grid.downbeats:
        start = int(grid.times[beat] * frame_rate)
        window = level[start : start + max(1, int(0.3 * frame_rate))]
        if len(window) and window.max() > threshold:
            return int(beat)
    return int(grid.downbeats[0])


def find(score: np.ndarray, grid: Grid, first_beat: int, *, strict: bool = False) -> Phrases:
    """Choose phrase starts that land on real changes while staying in 16s.

    Dynamic programming over measures. With `strict`, every phrase is exactly 16 measures and
    only the starting offset is chosen.
    """
    bars = [int(b) for b in grid.downbeats if b >= first_beat]
    if not bars:
        return Phrases([first_beat], [0.0])
    gains = score[bars]
    count = len(bars)
    costs = {PHRASE_BARS: 0.0} if strict else LENGTH_COST

    best = np.full(count, -np.inf)
    previous = np.full(count, -1)
    for bar in range(count):
        if bar < PHRASE_BARS:
            # A short lead-in before the first full phrase is allowed, preferably of 4 or 8.
            best[bar] = 0.0 if bar == 0 else gains[bar] - (3.0 if bar % 8 == 0 else 5.0 if bar % 4 == 0 else 7.0)
        for length, cost in costs.items():
            if bar >= length and best[bar - length] + gains[bar] - cost > best[bar]:
                best[bar] = best[bar - length] + gains[bar] - cost
                previous[bar] = bar - length

    end = max(range(max(0, count - PHRASE_BARS), count), key=lambda b: best[b])
    chosen = []
    while end >= 0:
        chosen.append(end)
        end = int(previous[end])
    chosen.reverse()
    if chosen[0] != 0:
        chosen.insert(0, 0)
    # A "phrase" starting in the last couple of measures is just the ending ringing out.
    while len(chosen) > 1 and count - chosen[-1] < 4:
        chosen.pop()
    return Phrases([bars[c] for c in chosen], [float(gains[c]) for c in chosen])


def find_downbeat(
    score: np.ndarray,
    spectrum: np.ndarray,
    times: np.ndarray,
    frame_rate: float,
    bin_hz: float,
    start_hint: float | None = None,
) -> int:
    """For an estimated grid: which of the first four beats is beat 1.

    Sections change on beat 1, so the right offset is the one whose every-8-measures positions
    collect the most change. Claps on 2 and 4 settle odd against even. A track that starts
    abruptly most likely starts on beat 1.
    """
    clap = onset_envelope(spectrum, int(1500 / bin_hz), int(6000 / bin_hz))
    index = np.minimum(np.rint(times * frame_rate).astype(int), len(clap) - 2)
    on_beat = np.maximum(np.maximum(clap[index - 1], clap[index]), clap[index + 1])
    even, odd = on_beat[::2].mean(), on_beat[1::2].mean()
    clap_bias = np.clip((odd - even) / (odd + even + 1e-9) * 4, -1, 1)  # positive: claps on odd beats

    cycle = 8 * BEATS_PER_BAR
    peaks = np.maximum(score, 0)
    results = []
    for offset in range(4):
        sums = [peaks[offset + bar * 4 :: cycle].mean() for bar in range(8) if offset + bar * 4 < len(peaks)]
        starts_here = start_hint is not None and abs(times[offset] - start_hint) < 0.05
        results.append(max(sums) + (clap_bias if offset % 2 == 0 else -clap_bias) + (1.0 if starts_here else 0.0))
    return int(np.argmax(results))
