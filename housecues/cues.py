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
    """Cues for `pads` pads, most important first, as (beat, name, kind).

    Where the vocals first start and where they leave for good come before anything else. Then
    come the breaks between sections, longest first, each marked where the voice stops and returns.
    """
    if not vocals:
        return []
    ordered = sorted(vocals, key=lambda s: s.start)
    begins = [max(first_beat, grid.at_or_before(s.start, tolerance=0.1)) for s in ordered]
    ends = [grid.at_or_after(s.end, tolerance=0.1) for s in ordered]
    cues = [(begins[0], "Vocals start", "vocal_in")]
    if ordered[-1].end <= grid.times[-1]:  # otherwise they last until the track does
        cues.append((ends[-1], "Vocals end", "vocal_out"))
    breaks = sorted(zip(ends[:-1], begins[1:], strict=True), key=lambda b: b[0] - b[1])
    for stop, back in breaks:
        cues += [(stop, "Vocals out", "vocal_out"), (back, "Vocals in", "vocal_in")]
    return cues[:pads]


def plan(
    grid: Grid,
    phrases: Phrases,
    vocals: Sequence[Section],
    first_beat: int,
    memory_slots: int = MAX_MEMORY_CUES,
) -> list[Cue]:
    """Cover every phrase first, then give vocals the pads that are left.

    Pad A marks the beginning, which is also phrase 1. The other phrases go on memory cues, and
    when those run out, the phrases where the music changes most move to pads.
    """
    numbered = enumerate(zip(phrases.beats, phrases.strength, strict=True), start=1)
    starts = [s for s in numbered if s[1][0] != first_beat]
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
