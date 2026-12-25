"""Build "House Cues.app" and a zip of it. Runs on macOS or Linux with Python 3.13.

    python packaging/build_mac.py --arch arm64

The app is a standalone Python, the packages in requirements-mac.txt and this project, laid out
as a Mac app bundle. Nothing is compiled, which is why it also builds on Linux.
"""

from __future__ import annotations

import argparse
import compileall
import hashlib
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "packaging"
PYTHON, RELEASE = "3.13.18", "20261215"
ARCHES = {
    "arm64": ("aarch64", "d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8"),
    "x86_64": ("x86_64", "f42a1c210e73a27dcbecb5bafc0ef6733b5d9f2606c73fc714ecef3e3428cfc0"),
}
MIN_MACOS = "14.0"
UNUSED = ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "site-packages", "turtle.py")

LAUNCHER = """#!/bin/sh
contents="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONHOME="$contents/Resources/python"
export PYTHONPATH="$contents/Resources/app"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
exec "$contents/MacOS/python" -P -m housecues "$@"
"""


def fetch_python(arch: str, work: Path) -> Path:
    name, digest = ARCHES[arch]
    file = f"cpython-{PYTHON}+{RELEASE}-{name}-apple-darwin-install_only_stripped.tar.gz"
    archive = work / file
    if not archive.exists():
        url = f"https://github.com/astral-sh/python-build-standalone/releases/download/{RELEASE}/{file}"
        urllib.request.urlretrieve(url, archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
        archive.unlink()
        sys.exit("The Python download does not match its checksum")
    target = work / f"python-{arch}"
    shutil.rmtree(target, ignore_errors=True)
    with tarfile.open(archive) as tar:
        tar.extractall(target, filter="data")
    return target / "python"


def install_packages(arch: str, work: Path, target: Path) -> None:
    wanted = []
    for line in (HERE / "requirements-mac.txt").read_text().splitlines():
        requirement, _, marker = line.split("#")[0].partition(";")
        only = re.search(r'"(.+)"', marker)
        if requirement.strip() and (not only or only[1] == arch):
            wanted.append(requirement.strip())
    # The one package published without a wheel. It is pure Python.
    wheels = work / "wheels"
    pip = [sys.executable, "-m", "pip", "--disable-pip-version-check", "-q"]
    subprocess.run([*pip, "wheel", "--no-deps", "-w", str(wheels), "proxy_tools==0.1.0"], check=True)
    platforms = [f"macosx_{v}_{a}" for v in ("14_0", "13_0", "12_0", "11_0") for a in (arch, "universal2")]
    platforms += ["macosx_10_13_universal2", "macosx_10_9_universal2"]
    command = [*pip, "install", "--no-deps", "--no-compile", "--only-binary=:all:", "--python-version", "3.13"]
    command += ["--find-links", str(wheels), "--target", str(target)]
    for platform in platforms:
        command += ["--platform", platform]
    subprocess.run([*command, *wanted], check=True)
    for extra in ("bin", "numpy/_core/tests", "numpy/tests", "onnxruntime/tools", "onnxruntime/transformers"):
        shutil.rmtree(target / extra, ignore_errors=True)


def build(arch: str, out: Path, version: str) -> Path:
    work = ROOT / "build"
    work.mkdir(exist_ok=True)
    app = out / arch / "House Cues.app"
    shutil.rmtree(app, ignore_errors=True)
    macos, resources = app / "Contents/MacOS", app / "Contents/Resources"
    macos.mkdir(parents=True)
    resources.mkdir()

    python = fetch_python(arch, work)
    library = python / "lib/python3.13"
    for name in UNUSED:
        path = library / name
        shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    (resources / "python/lib").mkdir(parents=True)
    shutil.copytree(library, resources / "python/lib/python3.13", symlinks=True)
    # Beside the launcher, macOS treats Python as part of this app, with its name and icon.
    shutil.copy2(python / "bin/python3.13", macos / "python")

    install_packages(arch, work, resources / "app")
    shutil.copytree(ROOT / "housecues", resources / "app/housecues", ignore=shutil.ignore_patterns("__pycache__"))
    compileall.compile_dir(resources, quiet=2, workers=0, stripdir=str(resources))

    launcher = macos / "House Cues"
    launcher.write_text(LAUNCHER)
    launcher.chmod(0o755)
    shutil.copy2(HERE / "icon.icns", resources / "icon.icns")
    shutil.copy2(ROOT / "LICENSE", resources)
    (app / "Contents/PkgInfo").write_text("APPL????")
    with open(app / "Contents/Info.plist", "wb") as file:
        plistlib.dump(
            {
                "CFBundleName": "House Cues",
                "CFBundleDisplayName": "House Cues",
                "CFBundleIdentifier": "io.github.house-cues",
                "CFBundleExecutable": "House Cues",
                "CFBundleIconFile": "icon",
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": version,
                "CFBundleVersion": version,
                "LSMinimumSystemVersion": MIN_MACOS,
                # The launcher is a script, so macOS cannot tell by itself that Rosetta is not needed.
                "LSArchitecturePriority": [arch],
                "LSRequiresNativeExecution": arch == "arm64",
                "LSApplicationCategoryType": "public.app-category.music",
                "NSHighResolutionCapable": True,
                "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
            },
            file,
        )
    if sys.platform == "darwin":
        # No developer certificate, but this seals the bundle so macOS does not call it damaged.
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)

    archive = out / f"House-Cues-{version}-{'apple-silicon' if arch == 'arm64' else 'intel'}.zip"
    archive.unlink(missing_ok=True)
    subprocess.run(["zip", "-qry", str(archive), app.name], cwd=app.parent, check=True)
    return archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arch", choices=ARCHES, default="arm64")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    arguments = parser.parse_args()
    if sys.version_info[:2] != (3, 13):
        sys.exit("Run this with Python 3.13, the version inside the app")
    found = re.search(r'__version__ = "(.+)"', (ROOT / "housecues/__init__.py").read_text())
    print(build(arguments.arch, arguments.out.resolve(), found[1]))
