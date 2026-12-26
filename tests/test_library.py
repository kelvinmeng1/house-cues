import errno
import io
import json
import time
import urllib.error
import urllib.request
import wave
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from housecues import audio, rbxml, session
from housecues.cues import Cue
from housecues.server import Server

LIBRARY = """<?xml version="1.0" encoding="UTF-8"?>
<DJ_PLAYLISTS Version="1.0.0">
  <PRODUCT Name="rekordbox" Version="7.0.0" Company="AlphaTheta"/>
  <COLLECTION Entries="3">
    <TRACK TrackID="11" Name="Fresh &amp; New" Artist="Zoë" TotalTime="300" AverageBpm="124.00" Rating="204"
      Location="file://localhost/Users/me/My%20Music/Fresh%20%26%20New%20%231.mp3">
      <TEMPO Inizio="0.025" Bpm="124.00" Metro="4/4" Battito="1"/>
    </TRACK>
    <TRACK TrackID="12" Name="Cued" Artist="B" Location="file://localhost/C:/Music/b.mp3">
      <POSITION_MARK Name="" Type="0" Start="1.0" Num="0" Red="40" Green="226" Blue="20"/>
      <POSITION_MARK Name="" Type="0" Start="1.0" Num="-1"/>
    </TRACK>
    <TRACK TrackID="13" Name="Auto" Artist="C" Location="file://localhost/c.mp3">
      <TEMPO Inizio="0.1" Bpm="126.00" Metro="4/4" Battito="1"/>
      <POSITION_MARK Name="" Type="0" Start="0.1" Num="-1"/>
    </TRACK>
  </COLLECTION>
  <PLAYLISTS><NODE Type="0" Name="ROOT" Count="1"><NODE Type="0" Name="Sets" Count="1">
    <NODE Name="House" Type="1" KeyType="0" Entries="2"><TRACK Key="13"/><TRACK Key="11"/></NODE>
  </NODE></NODE></PLAYLISTS>
</DJ_PLAYLISTS>
"""
NEW = [Cue(0.025, 0, "First beat", "start"), Cue(0.025, -1, "Phrase 1", "phrase")]


@pytest.fixture
def opened(tmp_path):
    source = tmp_path / "library.xml"
    source.write_text(LIBRARY, encoding="utf-8")
    current = session.Session(cache=tmp_path / "cache")
    current.open_xml(str(source))
    return current


def test_library_marks_sounds_too_short_to_cue(opened):
    opened.tracks["13"].element.set("TotalTime", "0")
    # Track 12 has no length in the file, so it must not be mistaken for a short sound.
    assert {t["id"]: t["short"] for t in opened.library()["tracks"]} == {"11": False, "12": False, "13": True}


def test_aiff_plays_as_wav_on_windows(opened, tmp_path, monkeypatch):
    import threading

    song = tmp_path / "c.aiff"
    song.write_bytes(b"")
    monkeypatch.setattr(audio, "load", lambda path: np.array([[0.5, -2.0], [0.0, 1.0]], np.float32))
    monkeypatch.setattr("housecues.server.PLAY_AS_WAV", (".aiff",))
    opened.tracks["13"].path = str(song)
    server = Server(opened, lambda kind: [])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(server.url + "audio/13") as response:
            assert response.headers["Content-Type"] == "audio/wav"
            with wave.open(io.BytesIO(response.read())) as sound:
                assert (sound.getnchannels(), sound.getframerate(), sound.getnframes()) == (2, 44100, 2)
                assert np.frombuffer(sound.readframes(2), "<i2").tolist() == [16383, 0, -32768, 32767]
    finally:
        server.shutdown()
        server.server_close()


def result(cues, folder, reset=False):
    return {"cues": [c.to_dict() for c in cues], "file": str(folder / "result.json"), "reset": reset}


def test_reads_tracks_cues_and_playlists(opened):
    fresh, cued, auto = opened.tracks.values()
    assert fresh.path == "/Users/me/My Music/Fresh & New #1.mp3"
    assert cued.path == "C:/Music/b.mp3"
    assert (cued.hot_cues, cued.memory_cues) == (1, 1)
    assert opened.playlists == [("Sets / House", ["13", "11"])]
    assert [opened.skipped(t) for t in (fresh, cued, auto)] == [False, True, True]
    opened.include_single_memory = True
    assert [opened.skipped(t) for t in (fresh, cued, auto)] == [False, True, False]


@pytest.mark.parametrize("path", ["/Users/me/a b/ü #1 & 100%.mp3", "C:/Music/a b.mp3"])
def test_location_round_trip(path):
    assert rbxml.path_from_location(rbxml.location_from_path(path)) == path


def test_export_keeps_track_details_and_leaves_out_cued_tracks(opened, tmp_path):
    opened.results = {i: result(NEW, tmp_path) for i in ("11", "12")}
    out = tmp_path / "out.xml"
    assert opened.export(str(out), ["11", "12"]) == (1, "")
    root = ET.parse(out).getroot()
    (track,) = root.findall("COLLECTION/TRACK")
    assert root.find("COLLECTION").get("Entries") == "1"
    assert (track.get("Name"), track.get("Artist"), track.get("Rating")) == ("Fresh & New", "Zoë", "204")
    assert track.find("TEMPO").attrib == {"Inizio": "0.025", "Bpm": "124.00", "Metro": "4/4", "Battito": "1"}
    memory, hot = track.findall("POSITION_MARK")
    assert memory.attrib == {"Name": "Phrase 1", "Type": "0", "Start": "0.025", "Num": "-1"}
    assert (hot.get("Num"), hot.get("Green")) == ("0", "226")
    assert [t.get("Key") for t in root.findall(".//NODE[@Type='1']/TRACK")] == ["11"]
    # The open library is untouched, so exporting twice cannot double the cues.
    assert opened.tracks["11"].element.find("POSITION_MARK") is None


def test_single_memory_cue_is_kept_and_counts_towards_the_limit(opened, tmp_path):
    opened.include_single_memory = True
    phrases = [Cue(float(i), -1, f"Phrase {i}", "phrase") for i in range(1, 11)]
    opened.results = {"13": result(phrases[:9], tmp_path)}
    assert opened.track("13")["memorySlots"] == 9
    with pytest.raises(ValueError, match="memory cues"):
        opened.set_cues("13", [c.to_dict() for c in phrases])
    opened.export(str(tmp_path / "out.xml"), ["13"])
    marks = ET.parse(tmp_path / "out.xml").getroot().findall(".//POSITION_MARK")
    assert len(marks) == 10
    assert marks[0].get("Start") == "0.1"


def test_edits_respect_the_pads(opened, tmp_path):
    opened.results = {"11": result(NEW, tmp_path)}
    with pytest.raises(ValueError, match="one hot cue"):
        opened.set_cues("11", [NEW[0].to_dict(), NEW[0].to_dict()])
    opened.set_cues("11", [NEW[1].to_dict()])
    assert len(opened.results["11"]["cues"]) == 1


def test_missing_file_is_reported_and_the_queue_finishes(opened):
    opened.start(["11", "12"])
    deadline = time.monotonic() + 5
    while opened.status()["done"] < 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert opened.errors == {"11": "File not found"}
    assert opened.status()["total"] == 1


@pytest.mark.parametrize("code", [errno.EPERM, errno.EACCES])
def test_blocked_drive_is_explained(opened, monkeypatch, code):
    def deny(path, *args):
        raise PermissionError(code, "Operation not permitted", path)

    monkeypatch.setattr(audio.av, "open", deny)
    monkeypatch.setattr(audio.Path, "is_file", lambda self: True)
    with pytest.raises(audio.AccessError, match="^No access to the drive MUSIC$"):
        audio.load("/Volumes/MUSIC/song.mp3")


def test_rejects_other_xml(opened, tmp_path):
    other = tmp_path / "other.xml"
    other.write_text("<plist/>")
    with pytest.raises(rbxml.XmlError):
        opened.open_xml(str(other))
    assert len(opened.tracks) == 3


def test_server_needs_its_token_and_serves_ranges(opened, tmp_path):
    import threading

    song = tmp_path / "c.mp3"
    song.write_bytes(bytes(range(100)))
    opened.tracks["13"].path = str(song)
    server = Server(opened, lambda kind: [])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}/"
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(base + "api/library")
        assert refused.value.code == 404
        request = urllib.request.Request(server.url + "audio/13", headers={"Range": "bytes=10-19"})
        with urllib.request.urlopen(request) as response:
            assert response.status == 206
            assert response.headers["Content-Range"] == "bytes 10-19/100"
            assert response.read() == bytes(range(10, 20))
    finally:
        server.shutdown()
        server.server_close()


def starts(path):
    root = ET.parse(path).getroot()
    return {
        t.get("TrackID"): [m.get("Start") for m in t.findall("POSITION_MARK")]
        for t in root.iter("TRACK")
        if t.get("TrackID")
    }


def test_reset_replaces_old_cues_and_backs_them_up(opened, tmp_path):
    opened.reset = True
    assert not any(opened.skipped(t) for t in opened.tracks.values())
    opened.results = {"11": result(NEW, tmp_path), "12": result([Cue(5.0, 0, "First beat", "start")], tmp_path, True)}
    assert opened.status()["replaces"] == ["12"]
    out = tmp_path / "out.xml"
    count, backup = opened.export(str(out), ["11", "12"])
    assert count == 2
    assert starts(out) == {"11": ["0.025", "0.025"], "12": ["5.000"]}
    assert starts(backup) == {"12": ["1.0", "1.0"]}
    assert len(opened.tracks["12"].element.findall("POSITION_MARK")) == 2


def test_turning_reset_off_again_leaves_cued_tracks_out(opened, tmp_path):
    opened.results = {"11": result(NEW, tmp_path), "12": result(NEW, tmp_path, True)}
    assert opened.status()["exports"] == ["11"]
    assert opened.export(str(tmp_path / "out.xml"), ["11", "12"]) == (1, "")
    assert opened.start(["12"]) is None and not opened.queue


def test_reset_track_has_room_for_ten_memory_cues(opened, tmp_path):
    opened.results = {"13": result([], tmp_path, True)}
    opened.set_cues("13", [Cue(float(i), -1, "Phrase", "phrase").to_dict() for i in range(10)])
    assert "reset" not in json.loads((tmp_path / "result.json").read_text())


def test_leaving_out_vocals_skips_the_model_and_has_its_own_results(opened, tmp_path, monkeypatch):
    song = tmp_path / "song.wav"
    rate = audio.SAMPLE_RATE
    with wave.open(str(song), "wb") as file:
        file.setparams((1, 2, rate, 0, "NONE", ""))
        beat = np.sin(np.arange(rate // 2) / 20) * np.exp(-np.arange(rate // 2) / 2000)
        file.writeframes((np.tile(beat, 80) * 20000).astype("<i2").tobytes())
    track = opened.tracks["11"]
    track.path = str(song)
    monkeypatch.setattr(session, "VocalDetector", lambda: pytest.fail("the vocal model was loaded"))
    opened.mark_vocals = False
    opened.start(["11"])
    deadline = time.monotonic() + 20
    while opened.status()["done"] < 1 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert opened.errors == {}
    assert opened.track("11")["vocals"] == []
    assert opened._cache_file(track, False, True, False) != opened._cache_file(track, False, False, False)
