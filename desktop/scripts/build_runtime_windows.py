"""Build the Windows (x86-64) Python runtime the desktop app ships.

    build_runtime_windows.py [--lock-dir DIR] [--out DIR]
                               defaults: data/desktop desktop/build/runtime

Runs on Windows with Visual Studio's C++ tools. Takes python-build-standalone
from a sealed desktop snapshot (verified first), installs
desktop/requirements-windows.txt into it and trims what the app never uses.

Every Python package comes hash-checked from PyPI, the one network access. Two
have no wheel and are built here: tinyec, and crcmod with its C extension.
Writes only under desktop/build or out. Never contacts a printer.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from tools import preserve  # noqa: E402
import build_runtime  # noqa: E402
from build_runtime import clean_env, remove, run  # noqa: E402

LOCK = build_runtime.LOCK
REQUIREMENTS = ROOT / "desktop/requirements-windows.txt"
BUILD_REQUIREMENTS = ROOT / "desktop/requirements-windows-build.txt"
ASSET = "-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
# Removed after the build, as on macOS: Tcl/Tk, headers, import libraries, pip,
# the test suite and the interpreter's own test modules.
UNUSED = (*(f"Lib/{name}" for name in build_runtime.STDLIB_UNUSED),
          "tcl", "include", "libs", "Scripts", "pythonw.exe",
          "DLLs/_tkinter.pyd", "DLLs/tcl*.dll", "DLLs/tk*.dll", "DLLs/zlib1.dll",
          "DLLs/_test*.pyd", "DLLs/_ctypes_test.pyd", "DLLs/_msi.pyd",
          "Lib/site-packages/pip", "Lib/site-packages/pip-*.dist-info",
          # True only for the wheel as it was downloaded; see build_runtime.trim.
          "Lib/site-packages/*.dist-info/RECORD", "Lib/site-packages/*.dist-info/WHEEL",
          "Lib/site-packages/*.dist-info/sboms")
# The modules the app needs that hold native code, crcmod's own extension included.
CHECK = ("import _cffi_backend, crcmod._crcfunext, ctypes, sqlite3, ssl, Cryptodome.Cipher.AES, "
         "cryptography.hazmat.bindings._rust, flask, paho.mqtt.client, tinyec, tqdm")


def tarball(lock_dir, lock):
    names = [n for n in lock["assets"] if n.endswith(ASSET)]
    if len(names) != 1:
        raise ValueError(f"Lock needs exactly one {ASSET} asset")
    return lock_dir / "releases" / names[0]


def install(python):
    env = clean_env()
    env.update({"PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_CACHE_DIR": "1",
                "SOURCE_DATE_EPOCH": "1700000000"})
    pip = [python / "python.exe", "-s", "-m", "pip"]
    options = ["--require-hashes", "--no-deps", "--no-compile"]
    run([*pip, "install", *options, "-r", BUILD_REQUIREMENTS], env=env)
    run([*pip, "install", *options, "--no-build-isolation", "-r", REQUIREMENTS], env=env)
    run([*pip, "uninstall", "--yes", "setuptools"], env=env)


def trim(python):
    for pattern in UNUSED:
        for path in list(python.glob(pattern)):
            remove(path)
    for path in sorted(python.rglob("__pycache__"), reverse=True):
        remove(path)


def build(lock_dir, out):
    lock_dir, out = Path(lock_dir).resolve(), Path(out).resolve()
    if sys.platform != "win32":
        raise ValueError("Runs on Windows only")
    if out.exists():
        raise ValueError(f"Output folder already exists: {out}")
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    preserve.use_lock(LOCK)
    preserve.verify(lock_dir, lock)
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / f".{out.name}-work"
    remove(work)                    # a previous failed run of this script
    work.mkdir()
    with tarfile.open(tarball(lock_dir, lock)) as archive:
        archive.extractall(work, filter="data")
    python = work / "python"
    install(python)
    trim(python)
    run([python / "python.exe", "-B", "-E", "-s", "-c", CHECK], env=clean_env())
    work.rename(out)
    return out / "python"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lock-dir", type=Path, default=ROOT / "data/desktop")
    parser.add_argument("--out", type=Path, default=build_runtime.BUILD / "runtime")
    args = parser.parse_args(argv)
    try:
        python = build(args.lock_dir, args.out)
    except (ValueError, OSError, tarfile.TarError, subprocess.CalledProcessError) as error:
        sys.exit(f"Cannot build the runtime: {error}")
    print(f"Wrote {python}")


if __name__ == "__main__":
    main()
