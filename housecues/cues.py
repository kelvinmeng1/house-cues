"""Decide which cues a track gets."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass

from .grid import Grid
from .phrases import Phrases
from .vocals import Section

MEMORY = -1  # rekordbox's Num for a memory cue; hot cues are 0 (A) to 7 (H)
MAX_MEMORY_CUES = 10  # rekordbox keeps no more than this per track
PADS = 8
MAX_VOCAL_SECTIONS = 3

COLORS = {
    "start": (40, 226, 20),
    "phrase": (230, 40, 40),
    "vocal_in": (222, 68, 207),
    "vocal_out": (48, 90, 255),
    "other": (224, 100, 27),
}


@dataclass
class Cue:
    time: float
    number: int  # MEMORY, or 0 to 7
    name: str
    kind: str  # "phrase", "start", "vocal_in", "vocal_out" or "other"

    def to_dict(self) -> dict:
        return asdict(self)


def _vocal_cues(grid: Grid, vocals: Sequence[Section], first_beat: int, pads: int) -> list[tuple[int, str, str]]:
    """In and out cues for the longest sections that fit on `pads`, as (beat, name, kind)."""
    cues: list[tuple[int, str, str]] = []
    for section in sorted(vocals, key=lambda s: s.level, reverse=True)[:MAX_VOCAL_SECTIONS]:
        begin = max(first_beat, grid.at_or_before(section.start, tolerance=0.1))
        end = max(begin + 1, grid.at_or_after(section.end, tolerance=0.1))
        cues.append((begin, "Vocals in", "vocal_in"))
        if end < len(grid.times):
            cues.append((end, "Vocals out", "vocal_out"))
    return cues[:pads]  # with an odd pad left, the last section gets only its start


def plan(
    grid: Grid,
    phrases: Phrases,
    vocals: Sequence[Section],
    first_beat: int,
    memory_slots: int = MAX_MEMORY_CUES,
) -> list[Cue]:
    """Cover every phrase first, then give vocals the pads that are left.

    Phrases go on memory cues. When there are more phrases than memory cues, pad A already covers
    phrase 1, and the phrases where the music changes most move to pads.
    """
    starts = list(enumerate(zip(phrases.beats, phrases.strength, strict=True), start=1))
    if len(starts) > memory_slots:
        starts = [s for s in starts if s[1][0] != first_beat]
    pads = PADS - 1
    if len(starts) > memory_slots + pads:
        # More phrases than rekordbox has room for, about 9 minutes of music. Keep the clearest.
        starts = sorted(sorted(starts, key=lambda s: s[1][1], reverse=True)[: memory_slots + pads])
    overflow = max(0, len(starts) - memory_slots)

    vocal = _vocal_cues(grid, vocals, first_beat, pads - overflow)
    taken = {beat for beat, _, _ in vocal}
    # A phrase that shares its beat with a vocal cue stays a memory cue, so no two pads match.
    ranked = sorted(starts, key=lambda s: (s[1][0] in taken, -s[1][1]))
    on_pads = {number for number, _ in ranked[:overflow]}

    hot = vocal + [(beat, f"Phrase {n}", "phrase") for n, (beat, _) in starts if n in on_pads]
    cues = [Cue(float(grid.times[first_beat]), 0, "First beat", "start")]
    cues += [Cue(float(grid.times[beat]), pad, name, kind) for pad, (beat, name, kind) in enumerate(sorted(hot), 1)]
    cues += [Cue(float(grid.times[b]), MEMORY, f"Phrase {n}", "phrase") for n, (b, _) in starts if n not in on_pads]
    return cues
