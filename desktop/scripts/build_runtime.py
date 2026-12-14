"""Build the universal (arm64 + x86_64) Python runtime the desktop app ships.

Takes python-build-standalone from a sealed desktop snapshot (verified first),
installs desktop/requirements-macos.txt into each architecture's interpreter,
trims what the app never uses and joins the two trees into out/python.

Writes only under desktop/build/. pip downloads the pinned files from PyPI and
the build tools for the sdists. Never contacts a printer.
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
BUILD = ROOT / "desktop/build"
DEPLOYMENT_TARGET = "12.0"
# Architecture -> (python-build-standalone triple prefix, command prefix).
# The x86_64 interpreter runs under Rosetta so pip sees a real Intel Python.
ARCHES = {"arm64": ("aarch64", []), "x86_64": ("x86_64", ["arch", "-x86_64"])}
# cryptography 51 has no x86_64 macOS wheel. The Intel build compiles it from
# its sdist against a static OpenSSL built from the sealed snapshot's export.
OPENSSL_FOR = ("x86_64",)
# Build backends pip fetches for the sdists (crcmod, tinyec, cryptography).
BUILD_CONSTRAINTS = ("setuptools==84.2.1", "maturin==1.16.0", "cffi==2.1.1", "pycparser==3.12")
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
    """Static OpenSSL for one architecture. Returns its install prefix.
    no-module builds the legacy provider into libcrypto, as cryptography's
    own wheels have it; otherwise every start warns that it failed to load."""
    src, prefix = work / f"openssl-src-{arch}", work / f"openssl-{arch}"
    src.mkdir()
    run(["tar", "-xf", source_tar, "-C", src])
    target = {"arm64": "darwin64-arm64-cc", "x86_64": "darwin64-x86_64-cc"}[arch]
    run(["perl", "Configure", target, "no-shared", "no-module", "no-tests", "no-docs",
         f"-mmacosx-version-min={DEPLOYMENT_TARGET}", f"--prefix={prefix}", "--libdir=lib"], cwd=src)
    run(["make", f"-j{os.cpu_count() or 4}", "build_libs"], cwd=src)
    run(["make", "install_dev"], cwd=src)
    return prefix


def cargo_dir():
    """The Rust toolchain with the x86_64-apple-darwin target. Without cargo on
    PATH, maturin quietly downloads its own host-only Rust, which cannot build
    for Intel."""
    found = shutil.which("cargo")
    if not found and shutil.which("rustup"):
        found = subprocess.run(["rustup", "which", "cargo"], capture_output=True,
                               text=True).stdout.strip()
    if not found:
        raise ValueError("Needs Rust (cargo) with the x86_64-apple-darwin target")
    return str(Path(found).parent)


def install(python, arch, work, openssl):
    """pip install the pinned set into one architecture's interpreter."""
    constraints = work / "build-constraints.txt"
    constraints.write_text("".join(c + "\n" for c in BUILD_CONSTRAINTS))
    tmp = work / f"tmp-{arch}"
    tmp.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "PIP_", "VIRTUAL_ENV"))}
    env.update({
        "MACOSX_DEPLOYMENT_TARGET": DEPLOYMENT_TARGET,
        "ARCHFLAGS": f"-arch {arch}",
        "TMPDIR": str(tmp),
        "CARGO_HOME": str(work / "cargo"),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_CACHE_DIR": "1",
        "SOURCE_DATE_EPOCH": "1700000000",
    })
    if openssl:
        env.update({"OPENSSL_DIR": str(openssl), "OPENSSL_STATIC": "1",
                    "PATH": cargo_dir() + os.pathsep + env.get("PATH", "")})
    before = set(os.listdir(python / "bin"))
    run([*ARCHES[arch][1], python / "bin/python3", "-s", "-m", "pip", "install",
         "--require-hashes", "--no-deps", "--no-compile", "--build-constraint", constraints,
         "-r", REQUIREMENTS], env=env)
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
    text = (arm / SYSCONFIG).read_text().replace("-arch arm64", "-arch arm64 -arch x86_64")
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
        openssl = build_openssl(openssl_export(lock_dir, lock), work, arch) if arch in OPENSSL_FOR else None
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
