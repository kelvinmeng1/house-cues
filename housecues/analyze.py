"""Run the whole analysis on one track."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from . import audio, cues, grid, phrases, vocals

N_FFT, HOP = 2048, 512
MIN_SECONDS = 30  # shorter files are sampler sounds, not songs
WAVE_RATE = 50  # waveform points per second sent to the window


@dataclass
class Result:
    cues: list[cues.Cue]
    duration: float
    tempos: list[grid.Tempo]
    grid: grid.Grid
    estimated_grid: bool
    vocals: list[vocals.Section]
    waveform: list[list[int]]  # low, mid and high loudness, each 0 to 255


def _waveform(spectrum: np.ndarray, duration: float, bin_hz: float) -> list[list[int]]:
    points = max(1, int(duration * WAVE_RATE))
    index = np.minimum((np.arange(points) / WAVE_RATE * audio.SAMPLE_RATE / HOP).astype(int), len(spectrum) - 1)
    waves = []
    for low, high in ((20, 200), (200, 2500), (2500, 16000)):
        band = spectrum[:, int(low / bin_hz) + 1 : int(high / bin_hz)]
        level = np.sqrt((band**2).sum(axis=1))[index]
        waves.append(np.clip(level / (np.percentile(level, 99) + 1e-9) * 255, 0, 255).astype(int).tolist())
    return waves


def analyze(
    path: str,
    tempos: list[grid.Tempo],
    detector: vocals.VocalDetector | None,
    *,
    strict: bool = False,
    memory_slots: int = cues.MAX_MEMORY_CUES,
    progress: Callable[[float], None] = lambda _: None,
) -> Result:
    """Without a detector, vocals are left out, which is also much faster."""
    stereo = audio.load(path)
    duration = stereo.shape[1] / audio.SAMPLE_RATE
    if duration < MIN_SECONDS:
        raise audio.AudioError("Too short to have phrases")
    progress(0.1)
    mono = stereo.mean(axis=0)
    spectrum = audio.stft_magnitude(mono, N_FFT, HOP)
    frame_rate, bin_hz = audio.SAMPLE_RATE / HOP, audio.SAMPLE_RATE / N_FFT

    estimated = not tempos
    if estimated:
        hint = grid.abrupt_start(mono, audio.SAMPLE_RATE)
        bpm, start = grid.estimate_tempo(spectrum, frame_rate, bin_hz, hint)
        beats = grid.build([grid.Tempo(start, bpm)], duration)
        score = phrases.novelty(phrases.beat_features(spectrum, beats, frame_rate, bin_hz))
        offset = phrases.find_downbeat(score, spectrum, beats.times, frame_rate, bin_hz, hint)
        tempos = [grid.Tempo(round(start, 3), bpm, (4 - offset) % 4 + 1)]
    beats = grid.build(tempos, duration)
    features = phrases.beat_features(spectrum, beats, frame_rate, bin_hz)
    first = phrases.first_audible_beat(spectrum, beats, frame_rate)
    score = phrases.favour_drops(phrases.novelty(features), features, beats, first)
    found = phrases.find(score, beats, first, strict=strict)
    waveform = _waveform(spectrum, duration, bin_hz)
    del spectrum
    progress(0.25)

    sections: list[vocals.Section] = []
    sung = None
    if detector is not None:
        level, share = detector.activity(stereo, lambda done: progress(0.25 + 0.75 * done))
        bar_seconds = 4 * float(np.median(np.diff(beats.times)))
        sections = vocals.find_sections(level, share, bar_seconds)
        sung = vocals.lasting(sections, bar_seconds)
    return Result(
        cues=cues.plan(beats, found, sung, first, memory_slots, phrases_only=detector is None),
        duration=duration,
        tempos=tempos,
        grid=beats,
        estimated_grid=estimated,
        vocals=sections,
        waveform=waveform,
    )
