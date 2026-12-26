"""Download the Demucs model that finds vocals. Too big for the repository, so builds fetch it.

    python packaging/get_model.py

This gets the version for the computer it runs on, for running House Cues from source.
"""

from __future__ import annotations

import hashlib
import platform
import shutil
import sys
import urllib.request
from pathlib import Path

MODELS = Path(__file__).resolve().parent.parent / "housecues/models"
HUB = "https://huggingface.co"
MLX = f"{HUB}/ssmall256/demucs-mlx/resolve/35ecb1a906ec420b1a28069db575ad070d35860e"
ONNX = f"{HUB}/StemSplitio/htdemucs-onnx/resolve/d54ed9eb60e258ea82131c6ee14578628816456a"
# For the graphics chip of Apple silicon Macs, and for the processor of any other computer.
FILES = {
    "mlx": {
        "htdemucs.safetensors": (
            f"{MLX}/htdemucs.safetensors",
            "339d267a7a6983a11eedbdc00413c602a65e9b9103f695fb5c2b2a481cd9d297",
        ),
        "htdemucs_config.json": (
            f"{MLX}/htdemucs_config.json",
            "23657b19db14771aecf366ceedbf846c1386836c10043c97f4569acf05526b78",
        ),
    },
    "onnx": {
        "htdemucs.onnx": (
            f"{ONNX}/htdemucs_fp16weights.onnx",
            "d05c269d0178d2a72ad484b10b11dd370193fc923201c3b27a99f848745db70a",
        ),
    },
}


def get_model(kind: str) -> list[Path]:
    """The model's files, downloading those that are missing."""
    found = []
    for name, (url, digest) in FILES[kind].items():
        target = MODELS / name
        if not target.exists():
            print(f"Downloading {name}", flush=True)
            part = target.with_suffix(".part")
            with urllib.request.urlopen(url, timeout=60) as response, open(part, "wb") as file:
                shutil.copyfileobj(response, file)
            part.replace(target)
        with open(target, "rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != digest:
                target.unlink()
                sys.exit(f"{name} does not match its checksum")
        found.append(target)
    return found


def ignore_other_models(kind: str):
    """For copying the housecues folder into an app: leave out the model for other computers."""
    return shutil.ignore_patterns(
        "__pycache__", "*.part", "*.verified.json", *(n for k, files in FILES.items() if k != kind for n in files)
    )


if __name__ == "__main__":
    get_model("mlx" if (sys.platform, platform.machine()) == ("darwin", "arm64") else "onnx")
