"""Decide which cues a track gets."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .grid import Grid
from .phrases import Phrases
from .vocals import Section

MEMORY = -1  # rekordbox's Num for a memory cue; hot cues are 0 (A) to 7 (H)
MAX_MEMORY_CUES = 10  # rekordbox keeps no more than this per track
PADS = 8
FIRST_PHRASE_PAD = 3  # D, because A is the beginning and B and C are for vocals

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


def _vocal_cues(grid: Grid, phrases: Phrases, vocals: Section, first_beat: int) -> list[tuple[int, Cue]]:
    """Pad B where the vocals begin and pad C where they end, each with its beat."""

    def on_phrase(beat: int) -> int:
        """A voice that comes in a beat early, or rings out a beat late, still goes with the phrase."""
        return next((b for b in phrases.beats if abs(b - beat) <= 1), beat)

    begin = max(first_beat, on_phrase(grid.at_or_before(vocals.start, tolerance=0.1)))
    cues = [(begin, Cue(float(grid.times[begin]), 1, "Vocals start", "vocal_in"))]
    if vocals.end <= grid.times[-1]:  # otherwise they last until the track does
        end = on_phrase(grid.at_or_after(vocals.end, tolerance=0.1))
        cues.append((end, Cue(float(grid.times[end]), 2, "Vocals end", "vocal_out")))
    return cues


def plan(
    grid: Grid,
    phrases: Phrases,
    vocals: Section | None,
    first_beat: int,
    memory_slots: int = MAX_MEMORY_CUES,
    *,
    phrases_only: bool = False,
) -> list[Cue]:
    """Pad A marks the beginning, which is also phrase 1. B and C are for vocals only.

    The other phrases go on memory cues, except where a vocal cue already marks the beat. When
    memory cues run out, the phrases where the music changes most move to pads D to H.

    With `phrases_only`, there are no vocal cues to keep pads for: the phrases go on A to H in
    order, and the ones after that on memory cues.
    """
    first_pad = 1 if phrases_only else FIRST_PHRASE_PAD
    vocal = _vocal_cues(grid, phrases, vocals, first_beat) if vocals else []
    taken = {first_beat} | {beat for beat, _ in vocal}
    numbered = enumerate(zip(phrases.beats, phrases.strength, strict=True), start=1)
    starts = [s for s in numbered if s[1][0] not in taken]
    ranked = sorted(starts, key=lambda s: s[1][1], reverse=True)
    room = memory_slots + PADS - first_pad
    if len(starts) > room:  # more than about 8 minutes of music: keep the clearest phrases
        ranked = ranked[:room]
        starts = sorted(ranked)
    on_pads = starts[: PADS - first_pad] if phrases_only else sorted(ranked[: max(0, len(starts) - memory_slots)])

    cues = [Cue(float(grid.times[first_beat]), 0, "First beat", "start"), *(cue for _, cue in vocal)]
    cues += [
        Cue(float(grid.times[b]), pad, f"Phrase {n}", "phrase") for pad, (n, (b, _)) in enumerate(on_pads, first_pad)
    ]
    cues += [Cue(float(grid.times[s[1][0]]), MEMORY, f"Phrase {s[0]}", "phrase") for s in starts if s not in on_pads]
    return cues
