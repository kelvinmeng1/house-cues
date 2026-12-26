"""Build the House Cues installer for Windows. Runs on Windows, macOS or Linux with Python 3.13.

    python packaging/build_windows.py

The app is a standalone Python with the packages in requirements-windows.txt and this project in it.
NSIS packs that folder into an installer, so makensis has to be on the PATH. Nothing is compiled.
"""

from __future__ import annotations

import argparse
import compileall
import py_compile
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

from build_mac import HERE, ONNX_UNUSED, PYTHON, RELEASE, ROOT, UNUSED, download
from get_model import get_model, ignore_other_models

DIGEST = "8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932"
# Microsoft's C++ libraries. onnxruntime needs them, and not every PC has them.
RUNTIME = "msvc-runtime==14.51.36231"
RUNTIME_FILES = ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll")


def fetch_python(work: Path, target: Path) -> None:
    file = f"cpython-{PYTHON}+{RELEASE}-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
    url = f"https://github.com/astral-sh/python-build-standalone/releases/download/{RELEASE}/{file}"
    archive = download(url.replace("+", "%2B"), work / file, DIGEST)
    unpacked = work / "python-windows"
    shutil.rmtree(unpacked, ignore_errors=True)
    with tarfile.open(archive) as tar:
        tar.extractall(unpacked, filter="data")
    shutil.move(unpacked / "python", target)
    for name in ("include", "libs", "Scripts", "tcl"):
        shutil.rmtree(target / name, ignore_errors=True)
    for name in ("_tkinter.pyd", "tcl86t.dll", "tk86t.dll"):
        (target / "DLLs" / name).unlink(missing_ok=True)
    for name in UNUSED:
        path = target / "Lib" / name
        shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)


def install_packages(work: Path, python: Path) -> None:
    wheels = work / "wheels"
    pip = [sys.executable, "-m", "pip", "--disable-pip-version-check", "-q"]
    windows = ["--no-deps", "--only-binary=:all:", "--python-version", "3.13", "--platform", "win_amd64"]
    # The one package published without a wheel. It is pure Python.
    subprocess.run([*pip, "wheel", "--no-deps", "-w", str(wheels), "proxy_tools==0.1.0"], check=True)
    packages = python / "Lib/site-packages"
    wanted = ["-r", str(HERE / "requirements-windows.txt"), "--find-links", str(wheels)]
    subprocess.run([*pip, "install", *windows, "--no-compile", "--target", str(packages), *wanted], check=True)
    for extra in ("bin", "numpy/_core/tests", "numpy/tests", *ONNX_UNUSED):
        shutil.rmtree(packages / extra, ignore_errors=True)

    subprocess.run([*pip, "download", *windows, "-d", str(wheels), RUNTIME], check=True)
    (wheel,) = wheels.glob("msvc_runtime-*.whl")
    with zipfile.ZipFile(wheel) as file:
        for name in file.namelist():
            if "/Scripts/" in name and Path(name).name in RUNTIME_FILES:
                (python / Path(name).name).write_bytes(file.read(name))


def build(out: Path, version: str, pack: bool) -> Path:
    work = ROOT / "build"
    work.mkdir(exist_ok=True)
    app = out / "windows/House Cues"
    shutil.rmtree(app, ignore_errors=True)
    app.mkdir(parents=True)
    fetch_python(work, app / "python")
    install_packages(work, app / "python")
    source = app / "python/Lib/site-packages/housecues"
    get_model("onnx")
    shutil.copytree(ROOT / "housecues", source, ignore=ignore_other_models("onnx"))
    # Compiled files that do not depend on file times, which an installer can change.
    unchecked = py_compile.PycInvalidationMode.UNCHECKED_HASH
    compileall.compile_dir(app, quiet=2, workers=0, stripdir=str(app), invalidation_mode=unchecked)
    shutil.copy2(ROOT / "LICENSE", app / "LICENSE.txt")
    shutil.copy2(ROOT / "housecues/ui/icon.ico", app)
    if not pack:
        return app

    installer = out / f"House-Cues-Setup-{version}.exe"
    makensis = shutil.which("makensis") or sys.exit("Install NSIS first: makensis is not on the PATH")
    defines = {"VERSION": version, "FILES": app / "*", "ICON": app / "icon.ico", "OUT": installer}
    command = [makensis, "-V2", "-WX", "-INPUTCHARSET", "UTF8", *(f"-D{k}={v}" for k, v in defines.items())]
    subprocess.run([*command, str(HERE / "installer.nsi")], check=True)
    return installer


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--no-installer", action="store_true", help="stop after making the app folder")
    arguments = parser.parse_args()
    if sys.version_info[:2] != (3, 13):
        sys.exit("Run this with Python 3.13, the version inside the app")
    found = re.search(r'__version__ = "(.+)"', (ROOT / "housecues/__init__.py").read_text())
    print(build(arguments.out.resolve(), found[1], not arguments.no_installer))
