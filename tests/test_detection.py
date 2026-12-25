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


def test_cue_plan():
    beats = grid.build([grid.Tempo(0.0, 120)], 600)
    starts = list(range(0, 1200, 64))
    strength = [float(i) for i in range(len(starts))]
    sections = [vocals.Section(s, s + n, n) for s, n in ((40.2, 10), (100, 3), (200, 20), (300, 15))]
    planned = cues.plan(beats, phrases.Phrases(starts, strength), sections, 0)
    hot = [c for c in planned if c.number != cues.MEMORY]
    memory = [c for c in planned if c.number == cues.MEMORY]
    # The three longest vocals, in track order, each cue on a beat outside the vocal itself.
    assert [(c.number, c.kind, c.time) for c in hot] == [
        (0, "start", 0.0),
        (1, "vocal_in", 40.0),
        (2, "vocal_out", 50.5),
        (3, "vocal_in", 200.0),
        (4, "vocal_out", 220.0),
        (5, "vocal_in", 300.0),
        (6, "vocal_out", 315.0),
    ]
    assert len(memory) == cues.MAX_MEMORY_CUES
    assert memory[0].name == "Phrase 1"
    assert memory[1].name == "Phrase 11"
