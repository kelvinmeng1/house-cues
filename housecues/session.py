"""Everything the window shows: the open library, the analysis queue and the results."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from . import rbxml
from .analyze import MIN_SECONDS, analyze
from .audio import AUDIO_EXTENSIONS, AccessError, AudioError
from .cues import MAX_MEMORY_CUES, MEMORY, Cue
from .grid import Tempo
from .vocals import VocalDetector

CACHE_VERSION = 6


def data_folder() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "House Cues"


class Session:
    def __init__(self, cache: Path | None = None) -> None:
        self.cache = cache or data_folder() / "analysis"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.tracks: dict[str, rbxml.Track] = {}
        self.playlists: list[tuple[str, list[str]]] = []
        self.source = ""
        self.version = 0  # goes up when the track list changes, so the window knows to reload it
        self.results: dict[str, dict] = {}
        self.errors: dict[str, str] = {}
        self.blocked = ""  # why files could not be read, when the system denied access in this run
        self.queue: list[str] = []
        self.current: str | None = None
        self.progress = 0.0
        self.done = self.total = 0
        self.strict = False
        self.mark_vocals = True
        self.include_single_memory = False
        self.reset = False  # find new cues for tracks that have some, to replace them
        self._cancel = False
        self._worker: threading.Thread | None = None
        self._detector: VocalDetector | None = None

    # Library

    def open_xml(self, path: str) -> None:
        library = rbxml.read(path)
        with self.lock:
            self.cancel()
            self.tracks, self.playlists = library.tracks, library.playlists
            self.source = Path(path).name
            self.results, self.errors = {}, {}
            self.version += 1

    def add_files(self, paths: list[str]) -> int:
        """Add audio files, looking inside folders. Returns how many were new."""
        found: list[str] = []
        for path in map(Path, paths):
            inside = sorted(path.rglob("*")) if path.is_dir() else [path]
            found += [str(p) for p in inside if p.suffix.lower() in AUDIO_EXTENSIONS and not p.name.startswith("._")]
        added = 0
        for path in found:
            with self.lock:
                if any(t.path == path for t in self.tracks.values()):
                    continue
            track = rbxml.from_audio_file(path)
            with self.lock:
                self.tracks["file-" + hashlib.sha1(path.encode()).hexdigest()[:16]] = track
                self.version += 1
            added += 1
        return added

    def skipped(self, track: rbxml.Track) -> bool:
        """Tracks that already have cues are left alone, unless their cues are to be reset."""
        if self.reset:
            return False
        if track.only_one_memory_cue and self.include_single_memory:
            return False
        return track.has_cues

    @staticmethod
    def _memory_slots(track: rbxml.Track, reset: bool) -> int:
        """Memory cues there is room for, after any the track keeps."""
        return MAX_MEMORY_CUES if reset else max(0, MAX_MEMORY_CUES - track.memory_cues)

    # Analysis

    def _cache_file(self, track: rbxml.Track, strict: bool, mark_vocals: bool, reset: bool) -> Path:
        info = os.stat(track.path)
        source = [tuple(asdict(t).values()) for t in track.tempos] if track.element is not None else "estimated"
        slots = self._memory_slots(track, reset)
        parts = [CACHE_VERSION, track.path, info.st_mtime_ns, info.st_size, source, strict, slots]
        if not mark_vocals:
            parts.append("no vocals")  # added only when set, so earlier results and edits stay valid
        key = json.dumps(parts)
        return self.cache / (hashlib.sha1(key.encode()).hexdigest() + ".json")

    def _analyze(self, track: rbxml.Track, strict: bool, mark_vocals: bool, reset: bool) -> dict:
        try:
            cached = self._cache_file(track, strict, mark_vocals, reset)
        except OSError as exc:
            raise AudioError("File not found") from exc
        if cached.exists():
            try:
                data = json.loads(cached.read_text())
            except ValueError:
                cached.unlink()
            else:
                data["file"] = str(cached)
                return data
        if mark_vocals and self._detector is None:
            self._detector = VocalDetector()

        def report(value: float) -> None:
            self.progress = value
            if self._cancel:
                raise InterruptedError

        # An estimated grid is stored on the track later, so never feed one back in as if it were real.
        tempos = track.tempos if track.element is not None else []
        result = analyze(
            track.path,
            tempos,
            self._detector if mark_vocals else None,
            strict=strict,
            memory_slots=self._memory_slots(track, reset),
            progress=report,
        )
        found = [c.to_dict() for c in result.cues]
        data = {
            "cues": found,
            "original": found,  # untouched by edits, so they can be undone
            "duration": result.duration,
            "tempos": [asdict(t) for t in result.tempos],
            "estimated": result.estimated_grid,
            "beats": [round(float(t), 4) for t in result.grid.times],
            "positions": result.grid.positions.tolist(),
            "vocals": [[round(s.start, 2), round(s.end, 2)] for s in result.vocals],
            "waveform": result.waveform,
        }
        cached.write_text(json.dumps(data))
        data["file"] = str(cached)
        return data

    def start(self, ids: list[str]) -> None:
        with self.lock:
            waiting = [
                i
                for i in ids
                if i in self.tracks and i not in self.queue and i != self.current and not self.skipped(self.tracks[i])
            ]
            if not waiting:
                return
            busy = self._worker is not None and self._worker.is_alive() and not self._cancel
            if not busy:
                self.done = self.total = 0
                self.blocked = ""
                self.queue = []
            self.queue += waiting
            self.total += len(waiting)
            if not busy:
                previous = self._worker
                self._worker = threading.Thread(target=self._run, args=(previous,), daemon=True)
                self._worker.start()

    def cancel(self) -> None:
        with self.lock:
            self._cancel = True
            self.queue = []

    def _run(self, previous: threading.Thread | None) -> None:
        if previous is not None:
            previous.join()
        self._cancel = False
        while True:
            with self.lock:
                if not self.queue or self._cancel:
                    self.current = None
                    self._worker = None  # under the lock, so start() never adds to a finished run
                    return
                track_id = self.queue.pop(0)
                track = self.tracks[track_id]
                if self.skipped(track):  # the reset setting was turned off while this track waited
                    self.done += 1
                    continue
                strict, mark_vocals, reset = self.strict, self.mark_vocals, self.reset and track.has_cues
                self.current, self.progress = track_id, 0.0
                self.errors.pop(track_id, None)
            try:
                data = self._analyze(track, strict, mark_vocals, reset)
            except InterruptedError:
                continue
            except (AudioError, ValueError) as exc:
                error, data = str(exc), None
                if isinstance(exc, AccessError) and sys.platform == "darwin":  # its help is about macOS
                    self.blocked = error
            except Exception as exc:  # one bad track must not stop the rest
                error, data = f"Analysis failed ({type(exc).__name__}: {exc})", None
            with self.lock:
                self.done += 1
                if self.tracks.get(track_id) is not track:
                    continue  # another library was opened meanwhile
                if data is None:
                    self.errors[track_id] = error
                    continue
                self.results[track_id] = data | {"reset": reset}
                if track.element is None:
                    track.tempos = [Tempo(**t) for t in data["tempos"]]
                    track.duration = data["duration"]
                    track.bpm = track.tempos[0].bpm
                    self.version += 1

    # Results

    def set_cues(self, track_id: str, cues: list[dict]) -> None:
        """Replace a track's cues with the edited ones, and remember them."""
        parsed = [Cue(float(c["time"]), int(c["number"]), str(c["name"]), str(c["kind"])) for c in cues]
        pads = [c.number for c in parsed if c.number != MEMORY]
        if len(pads) != len(set(pads)) or any(not 0 <= p <= 7 for p in pads):
            raise ValueError("Each pad from A to H can hold one hot cue")
        with self.lock:
            if len(parsed) - len(pads) > self._memory_slots(self.tracks[track_id], self.results[track_id]["reset"]):
                raise ValueError(f"rekordbox keeps up to {MAX_MEMORY_CUES} memory cues per track")
            data = self.results[track_id]
            data["cues"] = [c.to_dict() for c in parsed]
            Path(data["file"]).write_text(json.dumps({k: v for k, v in data.items() if k not in ("file", "reset")}))

    def _exportable(self, track_id: str) -> bool:
        """Found cues are exported only while the settings still allow it, so turning reset off is safe."""
        if track_id not in self.results or self.skipped(self.tracks[track_id]):
            return False
        return self.reset or not self.results[track_id]["reset"]

    def export(self, path: str, ids: list[str]) -> tuple[int, str]:
        """Write the new cues. Returns the track count and the backup of replaced cues, if there is one."""
        with self.lock:
            ids = [i for i in ids if self._exportable(i)]
            if not ids:
                raise ValueError("No tracks with new cues to export")
            replaced = [self.tracks[i] for i in ids if self.results[i]["reset"]]
            backup = ""
            if replaced:
                # Its own name every time, so a later export cannot overwrite the only copy of the old cues.
                stamp = datetime.now().strftime("%Y-%m-%d %H.%M.%S")
                target = Path(path)
                backup = str(target.with_name(f"{target.stem} - old cues {stamp}.xml"))
                rbxml.write(backup, [(t, []) for t in replaced], "House Cues - old cues")
            items = [(self.tracks[i], [Cue(**c) for c in self.results[i]["cues"]]) for i in ids]
            return rbxml.write(path, items, replace=replaced), backup

    # What the window reads

    def library(self) -> dict:
        with self.lock:
            return {
                "version": self.version,
                "source": self.source,
                "playlists": [{"name": n, "ids": ids} for n, ids in self.playlists],
                "tracks": [
                    {
                        "id": i,
                        "title": t.title,
                        "artist": t.artist,
                        "bpm": t.bpm,
                        "hot": t.hot_cues,
                        "memory": t.memory_cues,
                        "single": t.only_one_memory_cue,
                        "short": t.has_length and t.duration < MIN_SECONDS,
                    }
                    for i, t in self.tracks.items()
                ],
            }

    def status(self) -> dict:
        with self.lock:
            return {
                "version": self.version,
                "ready": list(self.results),
                "exports": [i for i in self.results if self._exportable(i)],
                "replaces": [i for i, r in self.results.items() if r["reset"] and self._exportable(i)],
                "errors": self.errors,
                "blocked": self.blocked,
                "queue": self.queue,
                "current": self.current,
                "progress": self.progress,
                "done": self.done,
                "total": self.total,
                "strict": self.strict,
                "single": self.include_single_memory,
                "vocals": self.mark_vocals,
                "reset": self.reset,
            }

    def track(self, track_id: str) -> dict:
        with self.lock:
            data = {k: v for k, v in self.results[track_id].items() if k != "file"}
            return data | {"memorySlots": self._memory_slots(self.tracks[track_id], data["reset"])}
