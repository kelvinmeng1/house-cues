"""Read and write rekordbox's XML collection format.

Format notes: https://pyrekordbox.readthedocs.io/en/stable/formats/xml.html
"""

from __future__ import annotations

import copy
import os
import xml.etree.ElementTree as ET
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from urllib.parse import quote, unquote

from . import __version__
from .audio import read_tags
from .cues import COLORS, MEMORY, Cue
from .grid import Tempo

KINDS = {
    ".mp3": "MP3 File",
    ".wav": "WAV File",
    ".aif": "AIFF File",
    ".aiff": "AIFF File",
    ".flac": "FLAC File",
    ".m4a": "M4A File",
    ".aac": "AAC File",
}


class XmlError(Exception):
    """Not a rekordbox XML file."""


@dataclass
class Track:
    path: str
    title: str
    artist: str = ""
    bpm: float = 0.0
    duration: float = 0.0
    tempos: list[Tempo] = field(default_factory=list)
    hot_cues: int = 0
    memory_cues: int = 0
    element: ET.Element | None = None  # the original entry, when it came from rekordbox

    @property
    def has_cues(self) -> bool:
        return bool(self.hot_cues or self.memory_cues)

    @property
    def only_one_memory_cue(self) -> bool:
        """rekordbox can add a single memory cue by itself, so this may not be a hand-set cue."""
        return self.memory_cues == 1 and self.hot_cues == 0

    @property
    def has_length(self) -> bool:
        """Whether the length is known. rekordbox lists sounds under a second as 0 seconds long."""
        return self.duration > 0 or (self.element is not None and "TotalTime" in self.element.attrib)


@dataclass
class Library:
    tracks: dict[str, Track]  # keyed by rekordbox TrackID
    playlists: list[tuple[str, list[str]]]  # "Folder / Name" and its track IDs


def path_from_location(location: str) -> str:
    path = unquote(location)
    for prefix in ("file://localhost", "file://"):
        if path.startswith(prefix):
            path = path[len(prefix) :]
            break
    if len(path) > 2 and path[0] == "/" and path[2] == ":":
        path = path[1:]  # /C:/Music on Windows
    return path


def location_from_path(path: str) -> str:
    if PureWindowsPath(path).drive:
        path = "/" + PureWindowsPath(path).as_posix()
    return "file://localhost" + quote(path, safe="/:!$&'()*+,;=@~")


def _number(text: str | None) -> float:
    try:
        return float(text or 0)
    except ValueError:
        return 0.0


def _read_track(element: ET.Element) -> Track:
    marks = element.findall("POSITION_MARK")
    hot = sum(int(_number(m.get("Num", "-1"))) >= 0 for m in marks)
    return Track(
        path=path_from_location(element.get("Location", "")),
        title=element.get("Name", ""),
        artist=element.get("Artist", ""),
        bpm=_number(element.get("AverageBpm")),
        duration=_number(element.get("TotalTime")),
        tempos=[
            Tempo(_number(t.get("Inizio")), _number(t.get("Bpm")), int(_number(t.get("Battito"))) or 1)
            for t in element.findall("TEMPO")
        ],
        hot_cues=hot,
        memory_cues=len(marks) - hot,
        element=element,
    )


def read(path: str | Path) -> Library:
    try:
        root = ET.parse(path).getroot()
    except PermissionError as exc:
        raise XmlError("The system did not let House Cues read this file") from exc
    except (ET.ParseError, OSError, UnicodeDecodeError) as exc:
        raise XmlError("This file could not be read as XML") from exc
    collection = root.find("COLLECTION")
    if root.tag != "DJ_PLAYLISTS" or collection is None:
        raise XmlError("This XML file is not a rekordbox collection")

    tracks = {}
    by_location = {}
    for element in collection.findall("TRACK"):
        track_id = element.get("TrackID", "")
        tracks[track_id] = _read_track(element)
        by_location[element.get("Location", "")] = track_id

    playlists: list[tuple[str, list[str]]] = []

    def walk(node: ET.Element, trail: tuple[str, ...]) -> None:
        for child in node.findall("NODE"):
            names = (*trail, child.get("Name", ""))
            if child.get("Type") == "1":
                keys = [t.get("Key", "") for t in child.findall("TRACK")]
                if child.get("KeyType") == "1":
                    keys = [by_location.get(k, "") for k in keys]
                playlists.append((" / ".join(names), [k for k in keys if k in tracks]))
            else:
                walk(child, names)

    top = root.find("PLAYLISTS/NODE")
    if top is not None:
        walk(top, ())
    return Library(tracks, playlists)


def from_audio_file(path: str) -> Track:
    tags = read_tags(path)
    return Track(path=path, title=tags.get("title") or Path(path).stem, artist=tags.get("artist", ""))


def _new_element(track: Track) -> ET.Element:
    return ET.Element(
        "TRACK",
        {
            "Name": track.title,
            "Artist": track.artist,
            "Kind": KINDS.get(Path(track.path).suffix.lower(), ""),
            "TotalTime": str(int(track.duration)),
            "AverageBpm": f"{track.tempos[0].bpm:.2f}" if track.tempos else "0.00",
            "Location": location_from_path(track.path),
        },
    )


def _mark(cue: Cue) -> ET.Element:
    attributes = {"Name": cue.name, "Type": "0", "Start": f"{cue.time:.3f}", "Num": str(cue.number)}
    if cue.number != MEMORY:
        red, green, blue = COLORS.get(cue.kind, COLORS["other"])
        attributes |= {"Red": str(red), "Green": str(green), "Blue": str(blue)}
    return ET.Element("POSITION_MARK", attributes)


def write(
    path: str | Path,
    items: Iterable[tuple[Track, list[Cue]]],
    playlist: str = "House Cues",
    replace: Collection[Track] = (),
) -> int:
    """Write the tracks and their new cues, plus a playlist holding them. Returns the count.

    A track that came from rekordbox keeps every field and its beatgrid exactly as exported. It
    also keeps the cues it had, unless it is in `replace`.
    """
    root = ET.Element("DJ_PLAYLISTS", {"Version": "1.0.0"})
    ET.SubElement(root, "PRODUCT", {"Name": "House Cues", "Version": __version__, "Company": ""})
    collection = ET.SubElement(root, "COLLECTION")
    ids: list[str] = []
    items = list(items)
    used = {t.element.get("TrackID") for t, _ in items if t.element is not None}
    next_id = 1
    for track, cues in items:
        if track.element is not None:
            element = copy.deepcopy(track.element)
            if any(track is t for t in replace):
                for mark in element.findall("POSITION_MARK"):
                    element.remove(mark)
            track_id = element.get("TrackID", "")
        else:
            element = _new_element(track)
            while str(next_id) in used:
                next_id += 1
            track_id = str(next_id)
            next_id += 1
            element.set("TrackID", track_id)
            for tempo in track.tempos:
                ET.SubElement(
                    element,
                    "TEMPO",
                    {
                        "Inizio": f"{tempo.start:.3f}",
                        "Bpm": f"{tempo.bpm:.2f}",
                        "Metro": "4/4",
                        "Battito": str(tempo.beat),
                    },
                )
        element.extend(_mark(c) for c in sorted(cues, key=lambda c: (c.number != MEMORY, c.number, c.time)))
        collection.append(element)
        ids.append(track_id)
    collection.set("Entries", str(len(ids)))

    playlists = ET.SubElement(root, "PLAYLISTS")
    top = ET.SubElement(playlists, "NODE", {"Type": "0", "Name": "ROOT", "Count": "1"})
    node = ET.SubElement(top, "NODE", {"Name": playlist, "Type": "1", "KeyType": "0", "Entries": str(len(ids))})
    for track_id in ids:
        ET.SubElement(node, "TRACK", {"Key": track_id})

    ET.indent(root)
    # Write beside the target, then swap, so a failure never leaves half a file for rekordbox.
    target = Path(path)
    partial = target.with_name(target.name + ".partial")
    ET.ElementTree(root).write(partial, encoding="UTF-8", xml_declaration=True)
    os.replace(partial, target)
    return len(ids)
