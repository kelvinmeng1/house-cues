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
    features = phrases.beat_features(spectrum, beats, rate, bin_hz)
    score = phrases.favour_drops(phrases.novelty(features), features, beats, first)
    found = phrases.find(score, beats, first, strict=strict)
    return first, [(b - first) / 4 for b in found.beats]


FULL = "kick clap hat bass pad"


def test_regular_track_gets_a_phrase_every_16_measures():
    mono = house([(16, "kick"), (16, "kick hat"), (16, FULL), (16, "pad"), (16, FULL), (16, "kick hat")])
    assert phrase_bars(mono, grid.Tempo(0.0, 124.0))[1] == [0, 16, 32, 48, 64, 80]


def test_short_section_realigns_the_phrases_after_it():
    mono = house([(16, "kick hat"), (16, FULL), (8, "pad"), (16, FULL), (16, "kick")])
    assert phrase_bars(mono, grid.Tempo(0.0, 124.0))[1] == [0, 16, 32, 40, 56]


def test_fill_before_a_drop_does_not_start_a_phrase():
    # The bass leaves at measure 16 and the drop comes at 20, as in a 20-measure intro.
    mono = house([(12, "kick hat"), (4, "kick hat bass"), (4, "hat pad"), (16, FULL), (16, "kick hat"), (16, FULL)])
    assert phrase_bars(mono, grid.Tempo(0.0, 124.0))[1] == [0, 20, 36, 52]


def test_short_intro_comes_before_straight_16s():
    mono = house([(8, "hat"), (16, "kick hat"), (16, FULL), (16, "pad"), (16, FULL)])
    assert phrase_bars(mono, grid.Tempo(0.0, 124.0))[1] == [0, 8, 24, 40, 56]


def test_dropout_inside_a_phrase_does_not_split_it():
    mono = house([(16, "kick hat"), (12, FULL), (4, "hat pad"), (16, FULL), (16, "kick hat"), (16, FULL)])
    assert phrase_bars(mono, grid.Tempo(0.0, 124.0))[1] == [0, 16, 32, 48, 64]


@pytest.mark.parametrize("longer", [20, 24])
def test_longer_phrase_moves_the_count_after_it(longer):
    mono = house([(16, "kick hat"), (16, FULL), (longer, "pad"), (16, FULL), (16, "kick hat"), (16, FULL)])
    expected = [0, 16, 32, 32 + longer, 48 + longer, 64 + longer]
    assert phrase_bars(mono, grid.Tempo(0.0, 124.0))[1] == expected


def bass_changes(levels):
    """The scores after favour_drops, from the bass level of each measure and a score of 3 everywhere."""
    beats = grid.build([grid.Tempo(0.0, 120.0)], len(levels) * 2.0)
    features = np.repeat(np.array(levels, dtype=float), 4)[: len(beats.times), None] * np.ones(24)
    return phrases.favour_drops(np.full(len(features), 3.0), features, beats, 0)[::4]


def test_pads_in_a_breakdown_are_not_taken_for_the_bass_coming_back():
    scores = bass_changes([1.0] * 16 + [0.7, 0.7, 0.8, 0.8, 0.8, 0.8] + [0.7] * 10 + [1.0] * 16)
    assert scores[16] == 3  # the breakdown keeps its score
    assert scores[18] == 3  # and the pads are not a drop
    assert scores[32] == 5


def test_bass_leaving_just_before_a_drop_loses_its_score():
    scores = bass_changes([1.0] * 16 + [0.5] * 4 + [1.0] * 28)
    assert (scores[16], scores[20]) == (0, 5)


def first_starts(changes):
    beats = grid.build([grid.Tempo(0.0, 120.0)], 100 * 2.0)
    score = np.full(len(beats.times), -0.5)
    for bar, change in changes.items():
        score[bar * 4] = change
    return [b / 4 for b in phrases.find(score, beats, 0).beats][:4]


def test_first_phrase_starts_on_its_own_change_when_it_is_not_16_long():
    later = {34: 2.0, 50: 4.0, 66: 4.0, 82: 3.0}
    assert first_starts({22: 5.5, **later}) == [0, 22, 34, 50]
    assert first_starts({22: 1.0, **later}) == [0, 18, 34, 50]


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


def lasting(*spans):
    found = vocals.lasting([vocals.Section(start, end) for start, end in spans], bar_seconds=2.0)
    return found and (found.start, found.end)


def test_vocals_run_from_where_they_first_begin_to_where_they_end_for_good():
    assert lasting((20, 40), (80, 95), (200, 230)) == (20, 230)


def test_stray_voice_far_from_the_rest_does_not_move_the_start_or_end():
    assert lasting((3, 5), (40, 60), (100, 130), (170, 172)) == (40, 130)


def test_chopped_vocals_close_together_count():
    assert lasting((10, 13), (18, 21), (26, 29), (60, 90)) == (10, 90)


def test_only_short_vocals_are_still_vocals():
    assert lasting((50, 53), (100, 102)) == (50, 102)
    assert lasting() is None


def test_isolating_the_vocal_joins_chunks_without_seams():
    song = np.random.default_rng(1).normal(size=(2, vocals.CHUNK * 2 + 1234)).astype(np.float32)
    seen = []
    half = vocals.VocalDetector(lambda chunk: chunk / 2)
    assert np.allclose(half.isolate(song, seen.append), song / 2, atol=1e-5)
    assert seen == sorted(seen) and seen[-1] == 1.0
    level, share = half.activity(song)
    assert len(level) == len(share) == song.shape[1] // vocals.HOP + 1
    assert np.allclose(share, 0.5, atol=1e-3)


VOCALS = vocals.Section(40.2, 315)  # from beat 80 to beat 630


def planned(count, sung=VOCALS, **options):
    """Phrases every 16 measures at 120 BPM, each changing more than the one before."""
    beats = grid.build([grid.Tempo(0.0, 120)], 1200)
    starts = [i * 64 for i in range(count)]
    made = cues.plan(beats, phrases.Phrases(starts, [float(i) for i in range(count)]), sung, 0, **options)
    pads = {"ABCDEFGH"[c.number]: (c.name, c.time) for c in made if c.number != cues.MEMORY}
    memory = [c.name for c in made if c.number == cues.MEMORY]
    assert len(pads) + len(memory) == len(made)
    assert pads["A"] == ("First beat", 0.0)
    return pads, memory


def test_vocals_get_b_and_c_and_phrases_get_memory_cues():
    pads, memory = planned(10)
    assert pads == {"A": ("First beat", 0.0), "B": ("Vocals start", 40.0), "C": ("Vocals end", 315.0)}
    assert memory == [f"Phrase {n}" for n in range(2, 11)]


def test_b_and_c_stay_empty_without_vocals():
    pads, memory = planned(13, None)
    assert list(pads) == ["A", "D", "E"]
    assert len(memory) == 10


@pytest.mark.parametrize(("count", "extra"), [(11, ""), (12, "D"), (13, "DE"), (16, "DEFGH")])
def test_phrases_past_the_memory_cues_go_on_pads_from_d(count, extra):
    pads, memory = planned(count)
    assert "".join(pads) == "ABC" + extra
    names = [name for name, _ in pads.values() if name.startswith("Phrase")]
    assert sorted(names + memory) == sorted(f"Phrase {n}" for n in range(2, count + 1))
    times = [pads[pad][1] for pad in extra]
    assert times == sorted(times)


@pytest.mark.parametrize("count", [3, 8, 12, 18])
def test_without_vocal_cues_the_phrases_go_on_the_pads_in_order(count):
    pads, memory = planned(count, None, phrases_only=True)
    assert "".join(pads) == "ABCDEFGH"[:count]
    assert [name for name, _ in pads.values()][1:] == [f"Phrase {n}" for n in range(2, min(count, 8) + 1)]
    assert memory == [f"Phrase {n}" for n in range(9, count + 1)]


def test_very_long_track_fills_every_slot():
    pads, memory = planned(25)
    assert (len(pads), len(memory)) == (8, 10)


@pytest.mark.parametrize("off", [-0.5, 0, 0.3])
def test_phrase_where_the_vocals_begin_has_no_cue_of_its_own(off):
    pads, memory = planned(6, vocals.Section(64 + off, 90))  # phrase 3 starts at 64 seconds
    assert pads["B"] == ("Vocals start", 64.0)
    assert memory == ["Phrase 2", "Phrase 4", "Phrase 5", "Phrase 6"]


def test_phrase_where_the_vocals_end_has_no_cue_of_its_own():
    pads, memory = planned(6, vocals.Section(40, 96.4))
    assert pads["C"] == ("Vocals end", 96.0)
    assert memory == ["Phrase 2", "Phrase 3", "Phrase 5", "Phrase 6"]


def test_vocal_on_a_phrase_makes_room_before_any_phrase_moves_to_a_pad():
    pads, memory = planned(13, vocals.Section(64, 160))
    assert list(pads) == ["A", "B", "C"]
    assert len(memory) == 10


def test_vocals_until_the_end_of_the_track_have_no_end_cue():
    pads, _ = planned(4, vocals.Section(40, 1200))
    assert list(pads) == ["A", "B"]


def test_existing_memory_cue_moves_a_phrase_to_a_pad():
    pads, memory = planned(11, memory_slots=9)
    assert (list(pads), len(memory)) == (["A", "B", "C", "D"], 9)
