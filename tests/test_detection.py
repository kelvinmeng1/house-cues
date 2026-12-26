import numpy as np
import pytest

from housecues import audio, cues, grid, phrases, vocals

RATE = audio.SAMPLE_RATE


def house(sections, bpm=124.0, lead=0.0, seed=1):
    """A synthetic house track. `sections` is a list of (measures, layers)."""
    rng = np.random.default_rng(seed)
    beat = 60 / bpm
    total = sum(bars for bars, _ in sections) * 4 * beat + lead + 0.5
    out = np.zeros(int(total * RATE), np.float32)
    t = np.arange(int(0.2 * RATE)) / RATE
    sounds = {
        "kick": np.sin(2 * np.pi * (50 * t + 6 * (1 - np.exp(-t * 30)))) * np.exp(-t * 18) * 0.9,
        "clap": rng.normal(size=t.size) * np.exp(-t * 30) * 0.3,
        "hat": np.diff(rng.normal(size=t.size), prepend=0) * np.exp(-t * 60) * 0.12,
        "bass": np.sign(np.sin(2 * np.pi * 65 * t)) * 0.15,
        "pad": np.sin(2 * np.pi * 440 * t) * 0.1 + np.sin(2 * np.pi * 554 * t) * 0.1,
    }
    offsets = {
        "kick": (0, 1, 2, 3),
        "clap": (1, 3),
        "hat": (0.5, 1.5, 2.5, 3.5),
        "bass": (0.5, 1.25, 2.5),
        "pad": (0, 2),
    }
    bar = 0
    for length, layers in sections:
        for _ in range(length):
            for layer in layers.split():
                for offset in offsets[layer]:
                    i = int((lead + (bar * 4 + offset) * beat) * RATE)
                    out[i : i + t.size] += sounds[layer][: max(0, out.size - i)]
            bar += 1
    return out


def phrase_bars(mono, tempo, strict=False):
    spectrum = audio.stft_magnitude(mono, 2048, 512)
    beats = grid.build([tempo], len(mono) / RATE)
    rate, bin_hz = RATE / 512, RATE / 2048
    first = phrases.first_audible_beat(spectrum, beats, rate)
    score = phrases.novelty(phrases.beat_features(spectrum, beats, rate, bin_hz))
    found = phrases.find(score, beats, first, strict=strict)
    return first, [(b - first) / 4 for b in found.beats]


FULL = "kick clap hat bass pad"


def test_regular_track_gets_a_phrase_every_16_measures():
    mono = house([(16, "kick"), (16, "kick hat"), (16, FULL), (16, "pad"), (16, FULL), (16, "kick hat")])
    assert phrase_bars(mono, grid.Tempo(0.0, 124.0))[1] == [0, 16, 32, 48, 64, 80]


def test_short_section_realigns_the_phrases_after_it():
    mono = house([(16, "kick hat"), (16, FULL), (8, "pad"), (16, FULL), (16, "kick")])
    assert phrase_bars(mono, grid.Tempo(0.0, 124.0))[1] == [0, 16, 32, 40, 56]


def test_strict_mode_only_uses_16s():
    mono = house([(16, "kick hat"), (16, FULL), (8, "pad"), (16, FULL), (16, "kick")])
    bars = phrase_bars(mono, grid.Tempo(0.0, 124.0), strict=True)[1]
    assert {b - a for a, b in zip(bars[1:-1], bars[2:], strict=True)} == {16}


def test_leading_silence_is_skipped():
    beat = 60 / 124
    mono = house([(16, "kick hat"), (16, FULL), (16, "pad")], lead=8 * beat)
    first, bars = phrase_bars(mono, grid.Tempo(0.0, 124.0))
    assert first == 8
    assert bars == [0, 16, 32]


@pytest.mark.parametrize("bpm", [120.0, 124.0, 127.5])
def test_tempo_and_downbeat_without_a_rekordbox_grid(bpm):
    lead = 0.31
    mono = house([(16, "kick"), (16, "kick clap hat"), (16, FULL), (16, "pad"), (16, FULL)], bpm=bpm, lead=lead)
    spectrum = audio.stft_magnitude(mono, 2048, 512)
    rate, bin_hz = RATE / 512, RATE / 2048
    hint = grid.abrupt_start(mono, RATE)
    found, start = grid.estimate_tempo(spectrum, rate, bin_hz, hint)
    assert found == pytest.approx(bpm, abs=0.02)
    assert start == pytest.approx(lead, abs=0.02)
    beats = grid.build([grid.Tempo(start, found)], len(mono) / RATE)
    score = phrases.novelty(phrases.beat_features(spectrum, beats, rate, bin_hz))
    assert phrases.find_downbeat(score, spectrum, beats.times, rate, bin_hz, hint) == 0


def test_grid_follows_tempo_changes_and_bar_position():
    beats = grid.build([grid.Tempo(0.5, 120, 3), grid.Tempo(4.5, 60, 3)], 12)
    assert beats.positions[:4].tolist() == [3, 4, 1, 2]
    assert beats.times[7:10].tolist() == [4.0, 4.5, 5.5]


def activity(duration, voiced):
    count = int(duration * vocals.FRAME_RATE)
    level, share = np.full(count, 0.001), np.full(count, 0.05)
    for start, end in voiced:
        part = slice(int(start * vocals.FRAME_RATE), int(end * vocals.FRAME_RATE))
        level[part], share[part] = 0.08, 0.6
    return level, share


def test_vocal_sections_join_breaths_and_drop_stray_sounds():
    found = vocals.find_sections(*activity(120, [(20, 26), (28, 40), (60, 60.5), (80, 95)]), bar_seconds=2.0)
    assert [(round(s.start), round(s.end)) for s in found] == [(20, 40), (80, 95)]


def test_no_vocals_gives_no_sections():
    assert vocals.find_sections(*activity(60, []), bar_seconds=2.0) == []


VOCALS = [vocals.Section(s, s + n, n) for s, n in ((40.2, 10), (100, 3), (200, 20), (300, 15))]


def planned(count, sections=VOCALS, **options):
    beats = grid.build([grid.Tempo(0.0, 120)], 1200)
    starts = [i * 64 for i in range(count)]
    made = cues.plan(beats, phrases.Phrases(starts, [float(i) for i in range(count)]), sections, 0, **options)
    pads = [c for c in made if c.number != cues.MEMORY]
    memory = [c for c in made if c.number == cues.MEMORY]
    assert [c.number for c in pads] == list(range(len(pads)))
    assert [c.time for c in pads] == sorted(c.time for c in pads)
    covered = {c.time for c in memory} | {c.time for c in pads if c.kind in ("phrase", "start")}
    return pads, memory, len(covered)


def test_short_track_has_phrases_on_memory_cues_and_vocals_on_pads():
    pads, memory, covered = planned(10)
    # The whole vocal from start to end, then the two longest of its three breaks and part of the last.
    assert [(c.name, c.time) for c in pads] == [
        ("First beat", 0.0),
        ("Vocals start", 40.0),
        ("Vocals out", 50.5),
        ("Vocals out", 103.0),
        ("Vocals in", 200.0),
        ("Vocals out", 220.0),
        ("Vocals in", 300.0),
        ("Vocals end", 315.0),
    ]
    # The beginning is pad A only, so memory cues start at phrase 2.
    assert [c.name for c in memory] == [f"Phrase {n}" for n in range(2, 11)]
    assert covered == 10


@pytest.mark.parametrize(
    ("count", "phrase_pads", "vocals_on_pads"),
    [
        (11, 0, ["start", "out", "out", "in", "out", "in", "end"]),
        (13, 2, ["start", "out", "in", "out", "end"]),
        (14, 3, ["start", "out", "in", "end"]),
        (16, 5, ["start", "end"]),
        (17, 6, ["start"]),
        (18, 7, []),
    ],
)
def test_every_phrase_is_covered_before_vocals(count, phrase_pads, vocals_on_pads):
    pads, memory, covered = planned(count)
    assert covered == count
    assert len(memory) == 10
    assert sum(c.kind == "phrase" for c in pads) == phrase_pads
    assert [c.name.removeprefix("Vocals ") for c in pads if c.kind.startswith("vocal")] == vocals_on_pads


def test_vocals_until_the_end_of_the_track_have_no_end_cue():
    pads, _, _ = planned(4, [vocals.Section(40, 1200, 900)])
    assert [c.name for c in pads] == ["First beat", "Vocals start"]


def test_very_long_track_fills_every_slot():
    assert planned(25)[2] == 18


def test_existing_memory_cue_moves_a_phrase_to_a_pad():
    pads, memory, covered = planned(11, memory_slots=9)
    assert (len(memory), covered) == (9, 11)


def test_phrase_and_vocal_on_the_same_beat_do_not_use_two_pads():
    pads, _, covered = planned(12, [vocals.Section(352, 370, 18)])  # phrase 12, the strongest
    assert covered == 12
    assert len({c.time for c in pads}) == len(pads)
