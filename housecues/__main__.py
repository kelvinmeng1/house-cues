"""Start the window, or with --xml, process a playlist without one."""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

from . import __version__
from .server import Server
from .session import Session


def run_window(session: Session) -> None:
    import webview

    icon = None
    if sys.platform == "win32":
        import ctypes

        # Otherwise the taskbar shows the icon of Python, which runs the app.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("io.github.housecues")
        icon = str(Path(__file__).parent / "ui" / "icon.ico")

    window: webview.Window | None = None

    def pick(kind: str) -> list[str]:
        audio = ("Audio files (*.mp3;*.wav;*.aif;*.aiff;*.flac;*.m4a;*.aac)",)
        options = {
            "xml": {"dialog_type": webview.FileDialog.OPEN, "file_types": ("rekordbox XML (*.xml)",)},
            "files": {"dialog_type": webview.FileDialog.OPEN, "allow_multiple": True, "file_types": audio},
            "folder": {"dialog_type": webview.FileDialog.FOLDER},
            "save": {"dialog_type": webview.FileDialog.SAVE, "save_filename": "House Cues.xml"},
        }[kind]
        chosen = window.create_file_dialog(**options)
        if not chosen:
            return []
        return [chosen] if isinstance(chosen, str) else list(chosen)

    server = Server(session, pick)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    window = webview.create_window(
        "House Cues", server.url, width=1240, height=780, min_size=(960, 620), background_color="#1b1c1e"
    )
    webview.start(icon=icon)
    session.cancel()


def run_command(session: Session, args: argparse.Namespace) -> int:
    session.open_xml(args.xml)
    ids = list(session.tracks)
    if args.playlist:
        matches = [ids for name, ids in session.playlists if name == args.playlist]
        if not matches:
            print(f"No playlist called {args.playlist!r}. Found:", *(n for n, _ in session.playlists), sep="\n  ")
            return 1
        ids = matches[0]
    skipped = [i for i in ids if session.skipped(session.tracks[i])]
    if skipped:
        print(f"Skipping {len(skipped)} tracks that already have cues")
    session.start(ids)
    shown = 0
    while (status := session.status())["queue"] or status["current"] or status["done"] < status["total"]:
        if status["done"] != shown:
            shown = status["done"]
            print(f"{shown} of {status['total']}")
        time.sleep(0.2)
    for track_id, error in session.errors.items():
        print(f"Not cued: {session.tracks[track_id].title}: {error}")
    count, backup = session.export(args.out, ids)
    if backup:
        print(f"Saved the replaced cues to {backup}")
    print(f"Wrote {count} tracks to {args.out}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="housecues", description="Automatic cues for house music in rekordbox")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--xml", help="rekordbox XML to read; runs without a window")
    parser.add_argument("--playlist", help='only this playlist, e.g. "Folder / Name"')
    parser.add_argument("--out", default="House Cues.xml", help="XML to write (default: %(default)s)")
    parser.add_argument("--no-vocals", action="store_true", help="leave out vocal cues, which is also faster")
    parser.add_argument("--reset", action="store_true", help="replace the cues of tracks that already have some")
    parser.add_argument("--strict", action="store_true", help="make every phrase exactly 16 measures")
    args, _ = parser.parse_known_args()  # macOS can add its own arguments when launching an app
    session = Session()
    session.strict = args.strict
    session.mark_vocals = not args.no_vocals
    session.reset = args.reset
    if args.xml:
        if Path(args.out).resolve() == Path(args.xml).resolve():
            parser.error("--out would overwrite the file being read")
        return run_command(session, args)
    run_window(session)
    return 0


if __name__ == "__main__":
    sys.exit(main())
