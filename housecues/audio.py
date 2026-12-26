"""Audio decoding. PyAV bundles its own decoders, so no ffmpeg install is needed."""

from __future__ import annotations

import errno
from pathlib import Path

import av
import numpy as np

SAMPLE_RATE = 44100
AUDIO_EXTENSIONS = {".mp3", ".wav", ".aif", ".aiff", ".flac", ".m4a", ".aac", ".ogg"}


class AudioError(Exception):
    """The file is missing, unreadable, or has no audio in it."""


class AccessError(AudioError):
    """The system did not let the app read the file."""


def _access_error(path: Path) -> AccessError:
    parts = path.parts
    if len(parts) > 2 and parts[1] == "Volumes":
        return AccessError(f"No access to the drive {parts[2]}")
    return AccessError("No access to this file")


def load(path: str | Path) -> np.ndarray:
    """Decode a file to float32 stereo at 44.1 kHz, shaped (2, samples)."""
    path = Path(path)
    if not path.is_file():
        raise AudioError("File not found")
    chunks: list[np.ndarray] = []
    try:
        with av.open(str(path)) as container:
            if not container.streams.audio:
                raise AudioError("No audio in this file")
            resampler = av.AudioResampler(format="fltp", layout="stereo", rate=SAMPLE_RATE)
            packets = container.demux(container.streams.audio[0])
            for packet in packets:
                try:
                    frames = packet.decode()
                except av.error.InvalidDataError:
                    continue  # one damaged packet should not lose the whole track
                for frame in frames:
                    chunks.extend(f.to_ndarray() for f in resampler.resample(frame))
            chunks.extend(f.to_ndarray() for f in resampler.resample(None))
    except (av.error.FFmpegError, OSError) as exc:
        if exc.errno in (errno.EPERM, errno.EACCES):
            raise _access_error(path) from exc
        raise AudioError("This file is damaged or not a supported format") from exc
    if not chunks:
        raise AudioError("No audio in this file")
    return np.concatenate(chunks, axis=1).astype(np.float32, copy=False)


def read_tags(path: str | Path) -> dict[str, str]:
    """Title, artist and similar tags, with lower-case keys. Empty on any failure."""
    try:
        with av.open(str(path)) as container:
            tags = dict(container.metadata)
            if container.streams.audio:
                tags = {**container.streams.audio[0].metadata, **tags}
            return {k.lower(): v for k, v in tags.items()}
    except (av.error.FFmpegError, OSError):
        return {}


def stft_magnitude(mono: np.ndarray, n_fft: int, hop: int, block: int = 2048) -> np.ndarray:
    """Magnitude spectrogram shaped (frames, n_fft // 2 + 1), frames centred on their time."""
    padded = np.pad(mono, (n_fft // 2, n_fft // 2 + hop))
    frames = np.lib.stride_tricks.sliding_window_view(padded, n_fft)[::hop]
    window = np.hanning(n_fft + 1)[:-1].astype(np.float32)
    out = np.empty((len(frames), n_fft // 2 + 1), dtype=np.float32)
    for i in range(0, len(frames), block):
        out[i : i + block] = np.abs(np.fft.rfft(frames[i : i + block] * window, axis=1))
    return out
