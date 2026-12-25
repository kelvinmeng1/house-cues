"""Decide which cues a track gets."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass

from .grid import Grid
from .phrases import Phrases
from .vocals import Section

MEMORY = -1  # rekordbox's Num for a memory cue; hot cues are 0 (A) to 7 (H)
MAX_MEMORY_CUES = 10  # rekordbox keeps no more than this per track
MAX_VOCAL_SECTIONS = 3  # A is the first beat, then three in/out pairs on B to G. H stays free.

COLORS = {"start": (40, 226, 20), "vocal_in": (222, 68, 207), "vocal_out": (48, 90, 255), "other": (224, 100, 27)}


@dataclass
class Cue:
    time: float
    number: int  # MEMORY, or 0 to 7
    name: str
    kind: str  # "phrase", "start", "vocal_in", "vocal_out" or "other"

    def to_dict(self) -> dict:
        return asdict(self)


def plan(grid: Grid, phrases: Phrases, vocals: Sequence[Section], first_beat: int) -> list[Cue]:
    """Memory cues on phrases, hot cues on the first beat and the main vocal sections."""
    cues = [Cue(float(grid.times[first_beat]), 0, "First beat", "start")]

    longest = sorted(vocals, key=lambda s: s.level, reverse=True)[:MAX_VOCAL_SECTIONS]
    pad = 1
    for section in sorted(longest, key=lambda s: s.start):
        begin = max(first_beat, grid.at_or_before(section.start, tolerance=0.1))
        end = max(begin + 1, grid.at_or_after(section.end, tolerance=0.1))
        cues.append(Cue(float(grid.times[begin]), pad, "Vocals in", "vocal_in"))
        if end < len(grid.times):
            cues.append(Cue(float(grid.times[end]), pad + 1, "Vocals out", "vocal_out"))
        pad += 2

    numbered = list(enumerate(zip(phrases.beats, phrases.strength, strict=True), start=1))
    if len(numbered) > MAX_MEMORY_CUES:
        # Keep the first phrase and the ones where the music changes most.
        rest = sorted(numbered[1:], key=lambda item: item[1][1], reverse=True)[: MAX_MEMORY_CUES - 1]
        numbered = sorted([numbered[0], *rest])
    cues += [Cue(float(grid.times[beat]), MEMORY, f"Phrase {n}", "phrase") for n, (beat, _) in numbered]
    return cues
