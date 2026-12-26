"""A small web server, reachable only from this computer, that feeds the window."""

from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import wave
from collections.abc import Callable
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import numpy as np

from . import audio
from .rbxml import XmlError
from .session import Session

UI = Path(__file__).parent / "ui"
UI_TYPES = {"app.js": "text/javascript", "style.css": "text/css"}  # Windows can have these wrong in its registry
CONTENT_TYPES = {".aif": "audio/aiff", ".aiff": "audio/aiff", ".m4a": "audio/mp4", ".flac": "audio/flac"}

# The Windows web view cannot play AIFF, so it gets the same sound as WAV.
PLAY_AS_WAV = (".aif", ".aiff") if sys.platform == "win32" else ()

# Opens a system file dialog: "xml", "files", "folder" or "save". Returns the chosen paths.
Picker = Callable[[str], list[str]]


@lru_cache(maxsize=1)
def _as_wav(path: str) -> bytes:
    sound = np.clip(audio.load(path).T * 32767, -32768, 32767).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(2)
        file.setsampwidth(2)
        file.setframerate(audio.SAMPLE_RATE)
        file.writeframes(sound.tobytes())
    return out.getvalue()


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, session: Session, pick: Picker, port: int = 0) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.session = session
        self.pick = pick
        # Part of every address, so that web pages in a browser cannot reach the API.
        self.token = secrets.token_urlsafe(16)

    def handle_error(self, request: object, client_address: object) -> None:
        # The player drops its connection on every seek, which is not worth reporting.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/{self.token}/"


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: object) -> None:
        pass

    def _send(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: object, status: int = 200) -> None:
        self._send(json.dumps(data).encode(), "application/json", status)

    def _route(self) -> str | None:
        path = unquote(urlsplit(self.path).path)
        prefix = f"/{self.server.token}/"
        if not path.startswith(prefix):
            self._json({"error": "Not found"}, 404)
            return None
        return path[len(prefix) :]

    def do_GET(self) -> None:
        route = self._route()
        session = self.server.session
        if route is None:
            return
        try:
            if route == "":
                self._send((UI / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif route in UI_TYPES:
                self._send((UI / route).read_bytes(), UI_TYPES[route])
            elif route == "api/library":
                self._json(session.library())
            elif route == "api/status":
                self._json(session.status())
            elif route.startswith("api/track/"):
                self._json(session.track(route.removeprefix("api/track/")))
            elif route.startswith("audio/"):
                self._audio(session.tracks[route.removeprefix("audio/")].path)
            else:
                self._json({"error": "Not found"}, 404)
        except (KeyError, FileNotFoundError, audio.AudioError):
            self._json({"error": "Not found"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the player stopped listening, as it does on every seek

    def _audio(self, path: str) -> None:
        suffix = Path(path).suffix.lower()
        convert = suffix in PLAY_AS_WAV
        with io.BytesIO(_as_wav(path)) if convert else open(path, "rb") as file:
            size = file.seek(0, os.SEEK_END)
            start, end = 0, size - 1
            wanted = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if wanted and any(wanted.groups()):
                first, last = wanted.groups()
                if first:
                    start, end = int(first), min(int(last or end), end)
                else:
                    start = max(0, size - int(last))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206 if wanted else 200)
            found = CONTENT_TYPES.get(suffix) or mimetypes.guess_type(path)[0] or "audio/mpeg"
            self.send_header("Content-Type", "audio/wav" if convert else found)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if wanted:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            file.seek(start)
            left = end - start + 1
            while left > 0 and (chunk := file.read(min(left, 1 << 18))):
                self.wfile.write(chunk)
                left -= len(chunk)

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        route = self._route()
        if route is None:
            return
        try:
            self._json(self._act(route, json.loads(body or b"{}")))
        except (XmlError, ValueError, OSError) as exc:
            self._json({"error": str(exc)}, 400)
        except KeyError:
            self._json({"error": "That track is no longer open"}, 404)

    def _act(self, route: str, data: dict) -> dict:
        session, pick = self.server.session, self.server.pick
        if route == "api/open":
            if paths := pick("xml"):
                session.open_xml(paths[0])
            return {"opened": bool(paths)}
        if route == "api/add":
            paths = pick("folder" if data.get("folder") else "files")
            return {"picked": bool(paths), "added": session.add_files(paths) if paths else 0}
        if route == "api/analyze":
            session.start(data["ids"])
        elif route == "api/cancel":
            session.cancel()
        elif route == "api/settings":
            session.strict = bool(data["strict"])
            session.include_single_memory = bool(data["single"])
            session.mark_vocals = bool(data["vocals"])
            session.reset = bool(data["reset"])
        elif route == "api/privacy":
            if sys.platform == "darwin":
                page = "x-apple.systempreferences:com.apple.preference.security?Privacy_FilesAndFolders"
                subprocess.run(["open", page], check=False)
        elif route == "api/cues":
            session.set_cues(data["id"], data["cues"])
        elif route == "api/export":
            paths = pick("save")
            if not paths:
                return {"count": 0}
            count, backup = session.export(paths[0], data["ids"])
            return {"count": count, "path": paths[0], "backup": backup}
        else:
            raise ValueError("Unknown action")
        return {"ok": True}
