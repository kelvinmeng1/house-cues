"""Find where the 16-measure phrases start."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .grid import Grid, onset_envelope

BEATS_PER_BAR = 4
PHRASE_BARS = 16

# House is built in 16s, so any other length has to be earned by a clear change in the music.
# Costs are in the same unit as novelty, where an obvious section change scores around 3 to 6.
# A 24 costs no more than an 8, or every longer phrase would be split into 8 and 16 where nothing changes.
LENGTH_COST = {16: 0.0, 8: 4.0, 24: 4.0, 12: 7.0, 20: 7.0}
SHORTEST = min(LENGTH_COST)
# The music before the first full phrase, by how many measures it is past a multiple of 16.
LEAD_COST = {0: 0.0, 8: 2.0, 4: 4.0, 12: 4.0}
OTHER_LEAD_COST = 7.0
# Straight 16s are kept unless other lengths fit the music better by this much in total.
MISFIT = 6.0
# The first full phrase may start off the count of 16 if the music changes this much more there.
FIRST_MISFIT = 5.0

BASS_BANDS = 5  # of the 24 loudness bands: up to about 110 Hz, which is the kick and the bass line
DROP_BONUS = 2.0
BASS_IN = 0.75  # of the usual level when the bass is playing; pads and bass-heavy vocals can reach this
BASS_FULL = 0.88  # the kick and bass are really back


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


def favour_drops(score: np.ndarray, features: np.ndarray, grid: Grid, first_beat: int) -> np.ndarray:
    """Raise the score where the bass comes back, and lower it where the bass leaves just before that.

    A fill or build changes the music as much as the drop it leads into, but the phrase starts
    on the drop.
    """
    bars = np.array([int(b) for b in grid.downbeats if b >= first_beat])
    if len(bars) < 2 * SHORTEST:
        return score
    level = features[:, :BASS_BANDS].mean(axis=1)
    level = np.array([level[b : b + BEATS_PER_BAR].mean() for b in bars])
    usual = np.percentile(level, 75)
    bass = level > BASS_IN * usual
    full = level > BASS_FULL * usual
    score = score.copy()
    for bar in range(4, len(bars) - 4):
        if bass[bar : bar + 4].all() and not bass[bar - 2 : bar].any():
            if full[bar]:
                score[bars[bar]] += DROP_BONUS
        elif bass[bar - 4 : bar].all() and not bass[bar]:
            soon = range(bar + 1, bar + SHORTEST)
            if any(full[b : b + 2].all() for b in soon):
                score[bars[bar]] = min(score[bars[bar]], 0.0)
    return score


def _best_starts(gains: np.ndarray, costs: dict[int, float]) -> tuple[list[int], float]:
    """The measures where phrases start, and how well they fit. Measure 0 always starts one."""
    count = len(gains)
    best = np.full(count, -np.inf)
    previous = np.zeros(count, dtype=int)
    best[0] = 0.0
    for bar in range(SHORTEST, count):
        if bar < SHORTEST + PHRASE_BARS:
            best[bar] = gains[bar] - LEAD_COST.get(bar % PHRASE_BARS, OTHER_LEAD_COST)
        for length, cost in costs.items():
            if bar - length >= SHORTEST and best[bar - length] + gains[bar] - cost > best[bar]:
                best[bar] = best[bar - length] + gains[bar] - cost
                previous[bar] = bar - length

    end = max(range(max(0, count - PHRASE_BARS), count), key=lambda b: best[b])
    fit = float(best[end])
    starts = [end]
    while starts[-1] > 0:
        starts.append(int(previous[starts[-1]]))
    return starts[::-1], fit


def _settle_first(chosen: list[int], gains: np.ndarray) -> list[int]:
    """Move the first full phrase onto the change it belongs to, leaving the later count alone.

    Counting 16s back from the rest of the song can land where nothing happens, when the first
    phrase is itself longer or shorter than 16. A start on a multiple of 4 is a normal intro.
    """
    if len(chosen) < 3 or chosen[1] % 4 == 0:
        return chosen
    first, second = chosen[1:3]
    options = [second - n for n in LENGTH_COST if SHORTEST <= second - n < SHORTEST + PHRASE_BARS]
    better = max(options, key=lambda bar: gains[bar], default=first)
    return [0, better, *chosen[2:]] if gains[better] - gains[first] >= FIRST_MISFIT else chosen


def find(score: np.ndarray, grid: Grid, first_beat: int, *, strict: bool = False) -> Phrases:
    """Choose phrase starts that land on real changes.

    Every phrase is 16 measures, after a first one of 8 to 23 that takes in any short intro. Only
    when the music clearly does not fit that are other lengths used, and never with `strict`.
    """
    bars = [int(b) for b in grid.downbeats if b >= first_beat]
    if not bars:
        return Phrases([first_beat], [0.0])
    gains = score[bars]
    chosen, fit = _best_starts(gains, {PHRASE_BARS: 0.0})
    if not strict:
        other, other_fit = _best_starts(gains, LENGTH_COST)
        if other_fit - fit >= MISFIT:
            chosen = other
        chosen = _settle_first(chosen, gains)
    # A "phrase" starting in the last couple of measures is just the ending ringing out.
    while len(chosen) > 1 and len(bars) - chosen[-1] < 4:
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
