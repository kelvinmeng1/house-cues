"""Install the finished installer on a Windows PC, then check that the app finds cues and opens its window.

    python packaging/check_windows.py dist/House-Cues-Setup-0.1.4.exe

Leaves screenshot.png behind and uninstalls the app again. Meant for the build machine.
"""

from __future__ import annotations

import ctypes
import math
import os
import struct
import subprocess
import sys
import time
import wave
import xml.etree.ElementTree as ET
from pathlib import Path

FOLDER = Path(os.environ["LOCALAPPDATA"]) / "Programs/House Cues"
SHORTCUT = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/House Cues.lnk"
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


def find_cues(folder: Path) -> None:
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
    command = [str(FOLDER / "python/python.exe"), "-I", "-m", "housecues"]
    subprocess.run([*command, "--xml", str(folder / "in.xml"), "--out", str(folder / "out.xml")], check=True)
    marks = ET.parse(folder / "out.xml").getroot().findall(".//POSITION_MARK")
    print("Cues:", [(m.get("Num"), m.get("Name"), m.get("Start")) for m in marks])
    starts = {round(float(m.get("Start"))) for m in marks}
    assert {0, 32, 64, 96} <= starts, "The phrases are not where the music changes"


def open_window() -> None:
    app = subprocess.Popen([str(FOLDER / "python/pythonw.exe"), "-I", "-m", "housecues"], cwd=FOLDER)
    try:
        user32 = ctypes.windll.user32
        deadline = time.monotonic() + 60
        while not (window := user32.FindWindowW(None, "House Cues")) and time.monotonic() < deadline:
            assert app.poll() is None, f"The app closed by itself, with code {app.returncode}"
            time.sleep(0.5)
        assert window, "No window appeared"
        user32.SetForegroundWindow(window)
        time.sleep(12)
        assert app.poll() is None, "The app closed by itself"
        listing = subprocess.run(["tasklist", "/FI", "IMAGENAME eq msedgewebview2.exe"], capture_output=True, text=True)
        script = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
            "$b=[Windows.Forms.Screen]::PrimaryScreen.Bounds;$i=New-Object Drawing.Bitmap $b.Width,$b.Height;"
            "[Drawing.Graphics]::FromImage($i).CopyFromScreen(0,0,0,0,$i.Size);$i.Save('screenshot.png')"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True)
        assert "msedgewebview2.exe" in listing.stdout, "The window is not using Edge WebView2"
    finally:
        app.terminate()
        app.wait(20)
    time.sleep(3)


def main() -> None:
    installer = Path(sys.argv[1]).resolve()
    folder = Path(os.environ["TEMP"]) / "house-cues-check"
    folder.mkdir(exist_ok=True)
    subprocess.run([str(installer), "/S"], check=True)
    assert SHORTCUT.exists(), "No Start menu shortcut"
    find_cues(folder)
    open_window()
    # _?= makes the uninstaller finish before it returns. It then cannot delete itself.
    subprocess.run(f'"{FOLDER / "Uninstall.exe"}" /S _?={FOLDER}', check=True)
    assert not SHORTCUT.exists() and not (FOLDER / "python").exists(), "Uninstalling left files behind"
    print("Everything works")


if __name__ == "__main__":
    main()
