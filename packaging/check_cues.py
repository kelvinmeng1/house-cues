"""Check that a built app finds the right cues in a made-up song, and see how long it takes.

python packaging/check_cues.py "House Cues.app/Contents/MacOS/House Cues"
"""

from __future__ import annotations

import math
import struct
import subprocess
import sys
import tempfile
import time
import wave
import xml.etree.ElementTree as ET
from pathlib import Path

BPM, SECONDS = 120, 128


def make_song(path: Path) -> None:
    """64 measures: a kick, with a tone in every other 16 measures."""
    rate = 11025
    samples = []
    for i in range(SECONDS * rate):
        t = i / rate
        beat = t % (60 / BPM)
        value = 0.6 * math.sin(2 * math.pi * 55 * beat) * math.exp(-beat * 18)
        if int(t / 32) % 2:
            value += 0.2 * math.sin(2 * math.pi * 440 * t)
        samples.append(int(value * 32767))
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, rate, 0, "NONE", ""))
        file.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def find_cues(command: list[str], folder: Path) -> None:
    song = folder / "Söng #1.wav"  # a name that breaks if paths are handled wrongly
    make_song(song)
    location = "file://localhost/" + song.as_posix().replace("#", "%23").replace(" ", "%20").replace("ö", "%C3%B6")
    root = ET.Element("DJ_PLAYLISTS", Version="1.0.0")
    collection = ET.SubElement(root, "COLLECTION", Entries="1")
    track = ET.SubElement(
        collection, "TRACK", TrackID="1", Name="Söng", TotalTime=str(SECONDS), AverageBpm="120.00", Location=location
    )
    ET.SubElement(track, "TEMPO", Inizio="0.000", Bpm="120.00", Metro="4/4", Battito="1")
    ET.ElementTree(root).write(folder / "in.xml", encoding="UTF-8", xml_declaration=True)
    began = time.monotonic()
    subprocess.run([*command, "--xml", str(folder / "in.xml"), "--out", str(folder / "out.xml")], check=True)
    print(f"Took {time.monotonic() - began:.0f} seconds for {SECONDS} seconds of music")
    marks = ET.parse(folder / "out.xml").getroot().findall(".//POSITION_MARK")
    print("Cues:", [(m.get("Num"), m.get("Name"), m.get("Start")) for m in marks])
    starts = {round(float(m.get("Start"))) for m in marks}
    assert {0, 32, 64, 96} <= starts, "The phrases are not where the music changes"
    assert not {m.get("Num") for m in marks} & {"1", "2"}, "A plain tone was taken for vocals"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        find_cues(sys.argv[1:], Path(folder))
