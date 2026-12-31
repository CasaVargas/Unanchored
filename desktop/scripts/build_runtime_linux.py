"""Build the Linux (x86-64) Python runtime the desktop app ships.

    build_runtime_linux.py [--lock-dir DIR] [--out DIR]
                               defaults: data/desktop desktop/build/runtime

Runs on x86-64 Linux with GCC. Takes python-build-standalone from a sealed
desktop snapshot (verified first), installs desktop/requirements-linux.txt into
it and trims what the app never uses. Build on Ubuntu 22.04 for a runtime that
works with glibc 2.35 and newer.

Every Python package comes hash-checked from PyPI, the one network access. Two
have no wheel and are built here: tinyec, and crcmod with its C extension.
Writes only under desktop/build or out. Never contacts a printer.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from tools import preserve  # noqa: E402
import build_runtime  # noqa: E402
from build_runtime import clean_env, remove, run  # noqa: E402

LOCK = build_runtime.LOCK
REQUIREMENTS = ROOT / "desktop/requirements-linux.txt"
BUILD_REQUIREMENTS = ROOT / "desktop/requirements-linux-build.txt"
ASSET = "-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
MODULES = "lib/python3.12/lib-dynload"
# Removed besides what build_runtime.trim removes. bin/python3.12 has libpython
# built in, so the shared copies are spare. _dbm holds Berkeley DB, which is
# under the AGPL, and nothing here uses it. readline and curses are for
# terminals, and only they need libncursesw and the terminfo in share. _crypt
# needs libcrypt.so.1, which Fedora and Arch do not install by default.
UNUSED = ("lib/libpython3*.so*", "lib/python3.12/config-3.12-*", "share",
          "bin/2to3*", "bin/pydoc3*", f"{MODULES}/_dbm.*", f"{MODULES}/readline.*",
          f"{MODULES}/_curses*", f"{MODULES}/_crypt.*", "lib/libncursesw.so*",
          f"{MODULES}/_xxtestfuzz.*", f"{MODULES}/xxsubtype.*")
# The modules the app needs that hold native code, crcmod's own extension included.
CHECK = ("import _cffi_backend, crcmod._crcfunext, ctypes, sqlite3, ssl, Cryptodome.Cipher.AES, "
         "cryptography.hazmat.bindings._rust, flask, paho.mqtt.client, tinyec, tqdm")


def on_linux():
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise ValueError("Runs on x86-64 Linux only")


def tarball(lock_dir, lock):
    names = [n for n in lock["assets"] if n.endswith(ASSET)]
    if len(names) != 1:
        raise ValueError(f"Lock needs exactly one {ASSET} asset")
    return lock_dir / "releases" / names[0]


def install(python, work):
    tmp = work / "tmp"
    tmp.mkdir()
    env = clean_env()
    env.update({"PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_CACHE_DIR": "1",
                "SOURCE_DATE_EPOCH": "1700000000", "TMPDIR": str(tmp),
                # This Python was built with clang and would look for it. Without a
                # compiler, crcmod installs without its C extension and says nothing.
                "CC": "gcc", "LDSHARED": "gcc -pthread -shared",
                "CFLAGS": " ".join(f"-ffile-prefix-map={old}={new}" for old, new in
                                   build_runtime.path_maps(work, work / "cargo"))})
    before = set(os.listdir(python / "bin"))
    pip = [python / "bin/python3", "-s", "-m", "pip"]
    options = ["--require-hashes", "--no-deps", "--no-compile"]
    run([*pip, "install", *options, "-r", BUILD_REQUIREMENTS], env=env)
    run([*pip, "install", *options, "--no-build-isolation", "-r", REQUIREMENTS], env=env)
    run([*pip, "uninstall", "--yes", "setuptools"], env=env)
    for name in set(os.listdir(python / "bin")) - before:     # console scripts name this tree
        (python / "bin" / name).unlink()


def trim(python):
    build_runtime.trim(python)
    for pattern in UNUSED:
        for path in list(python.glob(pattern)):
            remove(path)


def build(lock_dir, out):
    lock_dir, out = Path(lock_dir).resolve(), Path(out).resolve()
    on_linux()
    if out.exists():
        raise ValueError(f"Output folder already exists: {out}")
    if not shutil.which("gcc"):
        raise ValueError("Needs gcc. On Ubuntu: apt install build-essential")
    lock = json.loads(LOCK.read_text())
    preserve.use_lock(LOCK)
    preserve.verify(lock_dir, lock)
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / f".{out.name}-work"
    remove(work)                    # a previous failed run of this script
    work.mkdir()
    staging = work / "out"
    staging.mkdir()
    # Not tarfile: Ubuntu 22.04's Python refuses this archive's links.
    run(["tar", "-xzf", tarball(lock_dir, lock), "-C", staging])
    python = staging / "python"
    install(python, work)
    trim(python)
    run([python / "bin/python3", "-B", "-E", "-s", "-c", CHECK], env=clean_env())
    staging.rename(out)
    shutil.rmtree(work)
    return out / "python"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lock-dir", type=Path, default=ROOT / "data/desktop")
    parser.add_argument("--out", type=Path, default=build_runtime.BUILD / "runtime")
    args = parser.parse_args(argv)
    try:
        python = build(args.lock_dir, args.out)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Cannot build the runtime: {error}")
    print(f"Wrote {python}")


if __name__ == "__main__":
    main()
