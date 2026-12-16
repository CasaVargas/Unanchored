"""Build the universal (arm64 + x86_64) Python runtime the desktop app ships.

Takes python-build-standalone from a sealed desktop snapshot (verified first),
installs desktop/requirements-macos.txt into each architecture's interpreter,
trims what the app never uses and joins the two trees into out/python.

Every Python file comes hash-checked from PyPI: the runtime set and the build
backends (requirements-macos-build.txt), which the sdists use without build
isolation. Building cryptography also fetches Rust crates from crates.io under
the sdist's checksummed Cargo.lock (cargo --locked); that is the one other
network access. Both slices build cryptography against one static OpenSSL from
the sealed snapshot. Writes only under desktop/build/. Never contacts a printer.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from tools import preserve  # noqa: E402
import universal  # noqa: E402

LOCK = ROOT / "desktop.lock.json"
REQUIREMENTS = ROOT / "desktop/requirements-macos.txt"
BUILD_REQUIREMENTS = ROOT / "desktop/requirements-macos-build.txt"
# Installed from BUILD_REQUIREMENTS for the sdist builds, removed afterwards.
# (cffi and pycparser stay: the runtime needs them.)
BUILD_ONLY_PACKAGES = ("maturin", "setuptools")
BUILD = ROOT / "desktop/build"
DEPLOYMENT_TARGET = "12.0"
# Architecture -> (python-build-standalone triple prefix, command prefix).
# The x86_64 interpreter runs under Rosetta so pip sees a real Intel Python.
ARCHES = {"arm64": ("aarch64", []), "x86_64": ("x86_64", ["arch", "-x86_64"])}
# OpenSSL's built-in default paths. Fixed strings that exist nowhere, so the
# binaries name no build folder and never read a config from disk.
OPENSSL_PREFIX = "/nonexistent/unanchored-openssl"
# Inherited compiler settings that would change what the sdists build.
FLAG_VARIABLES = ("CFLAGS", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "RUSTFLAGS",
                  "CARGO_ENCODED_RUSTFLAGS", "CARGO_BUILD_RUSTFLAGS", "CARGO_BUILD_TARGET",
                  "CC", "CXX", "SDKROOT", "OPENSSL_DIR", "OPENSSL_LIB_DIR", "OPENSSL_INCLUDE_DIR")
STDLIB_UNUSED = ("test", "idlelib", "tkinter", "turtledemo", "ensurepip")
# Tcl/Tk only serves tkinter. This release names them libtcl9*, tcl9.0, tk9.0, ...
LIB_UNUSED = ("libtcl*", "libtk*", "tcl*", "tk*", "itcl*", "thread*")
# Files that only describe how each interpreter was built (headers, the
# static-link kit, pkg-config) or pip itself. They differ by architecture and
# the app never compiles or installs anything.
BUILD_ONLY = ("include", "lib/pkgconfig", "lib/python3.12/config-3.12-darwin",
              "bin/python3-config", "bin/python3.12-config", "bin/idle3", "bin/idle3.12",
              "bin/pip", "bin/pip3", "bin/pip3.12")
SYSCONFIG = "lib/python3.12/_sysconfigdata__darwin_darwin.py"


def run(cmd, **kwargs):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kwargs)


def tarball(lock_dir, lock, triple):
    suffix = f"-{triple}-apple-darwin-install_only_stripped.tar.gz"
    names = [n for n in lock["assets"] if n.endswith(suffix)]
    if len(names) != 1:
        raise ValueError(f"Lock needs exactly one {suffix} asset")
    return lock_dir / "releases" / names[0]


def openssl_export(lock_dir, lock):
    names = [n for n in lock.get("exports", {}) if n.startswith("openssl/openssl@")]
    if len(names) != 1:
        raise ValueError("Lock needs exactly one openssl/openssl export")
    return preserve.export_path(lock_dir, names[0])


def build_openssl(source_tar, work, arch):
    """Static OpenSSL for one architecture. Returns the folder to build against.
    no-module builds the legacy provider into libcrypto, as cryptography's
    own wheels have it; otherwise every start warns that it failed to load.
    The prefix is a fixed fake path; DESTDIR puts the files in work."""
    src, dest = work / f"openssl-src-{arch}", work / f"openssl-{arch}"
    src.mkdir()
    run(["tar", "-xf", source_tar, "-C", src])
    target = {"arm64": "darwin64-arm64-cc", "x86_64": "darwin64-x86_64-cc"}[arch]
    run(["perl", "Configure", target, "no-shared", "no-module", "no-tests", "no-docs",
         f"-mmacosx-version-min={DEPLOYMENT_TARGET}", f"--prefix={OPENSSL_PREFIX}",
         f"--openssldir={OPENSSL_PREFIX}/ssl", "--libdir=lib"], cwd=src, env=clean_env())
    run(["make", f"-j{os.cpu_count() or 4}", "build_libs"], cwd=src, env=clean_env())
    run(["make", "install_dev", f"DESTDIR={dest}"], cwd=src, env=clean_env())
    return Path(str(dest) + OPENSSL_PREFIX)


def clean_env():
    drop = ("PYTHON", "PIP_", "VIRTUAL_ENV")
    return {k: v for k, v in os.environ.items()
            if not k.startswith(drop) and k not in FLAG_VARIABLES}


def cargo_dir():
    """The Rust toolchain with both apple-darwin targets. Without cargo on
    PATH, maturin quietly downloads its own host-only Rust, which cannot build
    for Intel."""
    found = shutil.which("cargo")
    if not found and shutil.which("rustup"):
        found = subprocess.run(["rustup", "which", "cargo"], capture_output=True,
                               text=True).stdout.strip()
    if not found:
        raise ValueError("Needs Rust (cargo) with the x86_64-apple-darwin target")
    return str(Path(found).parent)


def path_maps(work, cargo_home):
    """Old=new prefix pairs so no binary names the build folder or $HOME.
    Most specific last: rustc applies the last matching mapping."""
    return [(str(Path.home()), "/home"), (str(work), "/build"), (str(cargo_home), "/cargo")]


def install(python, arch, work, openssl):
    """pip install the pinned set into one architecture's interpreter."""
    tmp, cargo_home = work / f"tmp-{arch}", work / "cargo"
    tmp.mkdir()
    maps = path_maps(work, cargo_home)
    env = clean_env()
    env.update({
        "MACOSX_DEPLOYMENT_TARGET": DEPLOYMENT_TARGET,
        "ARCHFLAGS": f"-arch {arch}",
        "TMPDIR": str(tmp),
        "CARGO_HOME": str(cargo_home),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_CACHE_DIR": "1",
        "SOURCE_DATE_EPOCH": "1700000000",
        "OPENSSL_DIR": str(openssl),
        "OPENSSL_STATIC": "1",
        # The interpreter's bin holds maturin while the sdists build.
        "PATH": os.pathsep.join([str(python / "bin"), cargo_dir(), env.get("PATH", "")]),
        # ld -S leaves out the debug map (OSO stabs), which names each rlib
        # under ~/.rustup; remapping only covers rustc's own paths.
        "RUSTFLAGS": " ".join(["-C", "link-arg=-Wl,-S",
                               *(f"--remap-path-prefix={old}={new}" for old, new in maps)]),
        "CFLAGS": " ".join(f"-ffile-prefix-map={old}={new}" for old, new in maps),
    })
    before = set(os.listdir(python / "bin"))
    pip = [*ARCHES[arch][1], python / "bin/python3", "-s", "-m", "pip"]
    run([*pip, "install", "--require-hashes", "--no-deps", "--no-compile",
         "-r", BUILD_REQUIREMENTS], env=env)
    run([*pip, "install", "--require-hashes", "--no-deps", "--no-compile",
         "--no-build-isolation", "-r", REQUIREMENTS], env=env)
    run([*pip, "uninstall", "--yes", *BUILD_ONLY_PACKAGES], env=env)
    for name in set(os.listdir(python / "bin")) - before:     # console scripts name this tree
        (python / "bin" / name).unlink()


def remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


def trim(python):
    stdlib = python / "lib/python3.12"
    for name in STDLIB_UNUSED:
        remove(stdlib / name)
    for pattern in LIB_UNUSED:
        for path in (python / "lib").glob(pattern):
            remove(path)
    for path in (stdlib / "lib-dynload").glob("_tkinter*"):
        remove(path)
    for name in BUILD_ONLY:
        remove(python / name)
    site = stdlib / "site-packages"
    for path in [site / "pip", *site.glob("pip-*.dist-info")]:
        remove(path)
    # RECORD lists one architecture's file hashes, WHEEL names one platform tag
    # and sboms/ describes one build. None is true for the joined tree, and
    # nothing installs into it. Licences stay.
    for path in [*site.glob("*.dist-info/RECORD"), *site.glob("*.dist-info/WHEEL"),
                 *site.glob("*.dist-info/sboms")]:
        remove(path)
    for path in sorted(python.rglob("__pycache__"), reverse=True):
        remove(path)


def universal_sysconfig(arm, intel):
    """One build description for both, as python.org's universal2 build does."""
    text = (arm / SYSCONFIG).read_text()
    if "-arch arm64" not in text or "-arch x86_64" in text:
        raise ValueError(f"Unexpected {SYSCONFIG}: no single -arch arm64")
    text = text.replace("-arch arm64", "-arch arm64 -arch x86_64")
    for tree in (arm, intel):
        (tree / SYSCONFIG).write_text(text)


def build(lock_dir, out):
    lock_dir, out = Path(lock_dir).resolve(), Path(out).resolve()
    if out.exists():
        raise ValueError(f"Output folder already exists: {out}")
    lock = json.loads(LOCK.read_text())
    preserve.use_lock(LOCK)
    preserve.verify(lock_dir, lock)
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / f".{out.name}-work"
    remove(work)                    # a previous failed run of this script
    work.mkdir()
    trees = {}
    for arch, (triple, _) in ARCHES.items():
        dest = work / arch
        dest.mkdir()
        run(["tar", "-xzf", tarball(lock_dir, lock, triple), "-C", dest])
        openssl = build_openssl(openssl_export(lock_dir, lock), work, arch)
        install(dest / "python", arch, work, openssl)
        trim(dest / "python")
        trees[arch] = dest / "python"
    universal_sysconfig(trees["arm64"], trees["x86_64"])
    staging = work / "out"
    staging.mkdir()
    universal.merge(trees["arm64"], trees["x86_64"], staging / "python")
    staging.rename(out)
    shutil.rmtree(work)
    return out / "python"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock-dir", type=Path, default=ROOT / "data/desktop")
    parser.add_argument("--out", type=Path, default=BUILD / "runtime")
    args = parser.parse_args(argv)
    try:
        python = build(args.lock_dir, args.out)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Cannot build the runtime: {error}")
    print(f"Wrote {python}")


if __name__ == "__main__":
    main()
