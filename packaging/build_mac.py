"""Build "House Cues.app" and a zip of it. Runs on macOS or Linux with Python 3.13.

    python packaging/build_mac.py --arch arm64

The app is a standalone Python, the packages in requirements-mac.txt and this project, laid out
as a Mac app bundle. Only the small launcher is compiled. On Linux, first pip install ziglang.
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

from get_model import get_model, ignore_other_models

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "packaging"
PYTHON, RELEASE = "3.13.18", "20261215"
ARCHES = {
    "arm64": ("aarch64", "d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8"),
    "x86_64": ("x86_64", "f42a1c210e73a27dcbecb5bafc0ef6733b5d9f2606c73fc714ecef3e3428cfc0"),
}
MIN_MACOS = "14.0"
ONNX_UNUSED = ("onnxruntime/tools", "onnxruntime/transformers")
UNUSED = ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "site-packages", "turtle.py")

# macOS shows these when it asks whether the app may read a protected place.
MUSIC = "House Cues reads your music files to find phrases and vocals."
PROTECTED = ("RemovableVolumes", "NetworkVolumes", "DesktopFolder", "DocumentsFolder", "DownloadsFolder")
# Signs Mac apps on Linux.
RCODESIGN = "apple-codesign-0.29.0-x86_64-unknown-linux-musl"
RCODESIGN_SHA256 = "dbe85cedd8ee4217b64e9a0e4c2aef92ab8bcaaa41f20bde99781ff02e600002"


def download(url: str, target: Path, digest: str) -> Path:
    if not target.exists():
        urllib.request.urlretrieve(url, target)
    if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        target.unlink()
        sys.exit(f"{target.name} does not match its checksum")
    return target


def compile_launcher(arch: str, target: Path) -> None:
    """Uses Apple's compiler on a Mac, and Zig (pip install ziglang) elsewhere."""
    if sys.platform == "darwin":
        command = ["cc", "-arch", arch, f"-mmacosx-version-min={MIN_MACOS}"]
    else:
        cpu = "aarch64" if arch == "arm64" else arch
        command = [sys.executable, "-m", "ziglang", "cc", "-target", f"{cpu}-macos.{MIN_MACOS}"]
    subprocess.run([*command, "-O2", "-Wall", "-o", str(target), str(HERE / "launcher.c")], check=True)


def sign(app: Path, work: Path) -> None:
    """Ad-hoc signature: no developer certificate, but macOS can tell which app is asking for access."""
    if sys.platform == "darwin":
        subprocess.run(
            ["codesign", "--force", "--sign", "-", str(app / "Contents/Frameworks/libpython3.13.dylib")], check=True
        )
        subprocess.run(["codesign", "--force", "--sign", "-", str(app)], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
        return
    base = "https://github.com/indygreg/apple-platform-rs/releases/download/apple-codesign%2F0.29.0"
    archive = download(f"{base}/{RCODESIGN}.tar.gz", work / f"{RCODESIGN}.tar.gz", RCODESIGN_SHA256)
    if not (work / RCODESIGN).exists():
        with tarfile.open(archive) as tar:
            tar.extractall(work, filter="data")
    subprocess.run([str(work / RCODESIGN / "rcodesign"), "sign", str(app)], check=True, capture_output=True)


def fetch_python(arch: str, work: Path) -> Path:
    name, digest = ARCHES[arch]
    file = f"cpython-{PYTHON}+{RELEASE}-{name}-apple-darwin-install_only_stripped.tar.gz"
    url = f"https://github.com/astral-sh/python-build-standalone/releases/download/{RELEASE}/{file}"
    archive = download(url, work / file, digest)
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
    for extra in ("bin", "share", "mlx/include", "numpy/_core/tests", "numpy/tests", *ONNX_UNUSED):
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
    (app / "Contents/Frameworks").mkdir()
    shutil.copy2(python / "lib/libpython3.13.dylib", app / "Contents/Frameworks")

    install_packages(arch, work, resources / "app")
    kind = "mlx" if arch == "arm64" else "onnx"
    get_model(kind)
    shutil.copytree(ROOT / "housecues", resources / "app/housecues", ignore=ignore_other_models(kind))
    compileall.compile_dir(resources, quiet=2, workers=0, stripdir=str(resources))

    compile_launcher(arch, macos / "House Cues")
    shutil.copy2(HERE / "icon.icns", resources / "icon.icns")
    shutil.copy2(ROOT / "LICENSE", resources)
    (app / "Contents/PkgInfo").write_text("APPL????")
    with open(app / "Contents/Info.plist", "wb") as file:
        plistlib.dump(
            {
                "CFBundleName": "House Cues",
                "CFBundleDisplayName": "House Cues",
                "CFBundleIdentifier": "io.github.housecues",
                "CFBundleExecutable": "House Cues",
                "CFBundleIconFile": "icon",
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": version,
                "CFBundleVersion": version,
                "LSMinimumSystemVersion": MIN_MACOS,
                "LSApplicationCategoryType": "public.app-category.music",
                "NSHighResolutionCapable": True,
                "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
                **{f"NS{place}UsageDescription": MUSIC for place in PROTECTED},
            },
            file,
        )
    sign(app, work)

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
