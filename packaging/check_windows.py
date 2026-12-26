"""Install the finished installer on a Windows PC, then check that the app finds cues and opens its window.

    python packaging/check_windows.py dist/House-Cues-Setup-0.1.4.exe

Leaves screenshot.png behind and uninstalls the app again. Meant for the build machine.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

from check_cues import find_cues

FOLDER = Path(os.environ["LOCALAPPDATA"]) / "Programs/House Cues"
SHORTCUT = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/House Cues.lnk"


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
    find_cues([str(FOLDER / "python/python.exe"), "-I", "-m", "housecues"], folder)
    open_window()
    # _?= makes the uninstaller finish before it returns. It then cannot delete itself.
    subprocess.run(f'"{FOLDER / "Uninstall.exe"}" /S _?={FOLDER}', check=True)
    assert not SHORTCUT.exists() and not (FOLDER / "python").exists(), "Uninstalling left files behind"
    print("Everything works")


if __name__ == "__main__":
    main()
