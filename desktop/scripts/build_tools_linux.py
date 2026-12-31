"""Build the Linux (x86-64) Mosquitto broker and LGPL FFmpeg the desktop app
ships in bin.

    build_tools_linux.py [lock-dir] [out]
                               defaults: data/desktop desktop/build/tools-linux

Runs on x86-64 Linux with GCC, cmake, make, nasm, perl and pkg-config. Mosquitto,
OpenSSL and FFmpeg are the same sealed desktop snapshot exports the macOS tools
are built from, plus libvpx for the timelapse video. All are verified first. No
network. Both programs load only the C library: OpenSSL and libvpx are built in.
Build on Ubuntu 22.04 for programs that work with glibc 2.35 and newer. FFmpeg
is never --enable-gpl or --enable-nonfree. Writes out/bin, out/licenses and
nothing outside desktop/build or out. Never contacts a printer.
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
import build_runtime  # noqa: E402
import build_runtime_linux  # noqa: E402
import build_tools  # noqa: E402
from build_runtime import OPENSSL_PREFIX, clean_env, remove, run  # noqa: E402

LOCK = build_runtime.LOCK
ARCH = "x86_64"
LIBVPX = "webmproject/libvpx"
NEEDS = ("gcc", "g++", "cmake", "make", "nasm", "perl", "pkg-config", "strip")
MOSQUITTO_CMAKE = tuple(o for o in build_tools.MOSQUITTO_CMAKE if "OSX" not in o)
# As OPENSSL_PREFIX: libvpx keeps its configure line as text.
VPX_PREFIX = "/nonexistent/unanchored-libvpx"
# Only the VP9 encoder. libyuv and WebM serve its command-line tools.
VPX_CONFIGURE = ("--target=x86_64-linux-gcc", "--enable-pic", "--as=nasm", "--disable-vp8",
                 "--disable-vp9-decoder", "--disable-examples", "--disable-tools",
                 "--disable-docs", "--disable-unit-tests", "--disable-webm-io",
                 "--disable-libyuv", f"--prefix={VPX_PREFIX}")
# As on macOS, but the timelapse encoder is VP9: Linux has no H.264 encoder of
# its own, and libx264 is GPL. autodetect off also turns off threads, so they
# are named here.
FFMPEG_CONFIGURE = (*(o for o in build_tools.FFMPEG_CONFIGURE
                      if o not in ("--target-os=darwin", "--enable-videotoolbox")),
                    "--target-os=linux", "--enable-pthreads", "--enable-libvpx",
                    "--pkg-config-flags=--static")
RUNTIME_NOTE = """The Linux programs in bin are compiled with GCC.

They can contain parts of the GCC runtime library (libgcc), which is under
GPL-3.0-or-later with the GCC Runtime Library Exception 3.1. The exception
allows programs compiled with GCC to be distributed under their own licence:
https://www.gnu.org/licenses/gcc-exception-3.1.html

The C library (glibc) is loaded from the system and not shipped.
"""


def jobs():
    return f"-j{os.cpu_count() or 4}"


def build_openssl(source_tar, work):
    """Static OpenSSL with the same options as the macOS builds. No prefix maps:
    it keeps its compiler flags as text, and they would name the build folder."""
    src, dest = build_tools.extract(source_tar, work / "openssl-src"), work / "openssl"
    env = clean_env()
    run(["perl", "Configure", "linux-x86_64", "no-shared", "no-module", "no-tests", "no-docs",
         "no-apps", f"--prefix={OPENSSL_PREFIX}", f"--openssldir={OPENSSL_PREFIX}/ssl",
         "--libdir=lib"], cwd=src, env=env)
    run(["make", jobs(), "build_libs"], cwd=src, env=env)
    run(["make", "install_dev", f"DESTDIR={dest}"], cwd=src, env=env)
    return Path(str(dest) + OPENSSL_PREFIX)


def build_mosquitto(src, work, openssl, maps):
    build = work / "mosquitto-build"
    prefixes = " ".join(f"-ffile-prefix-map={old}={new}" for old, new in maps)
    configure = ["cmake", "-S", src, "-B", build, "-G", "Unix Makefiles", *MOSQUITTO_CMAKE,
                 "-DCMAKE_C_COMPILER=gcc", "-DCMAKE_CXX_COMPILER=g++",
                 f"-DOPENSSL_ROOT_DIR={openssl}",
                 f"-DOPENSSL_INCLUDE_DIR={openssl / 'include'}",
                 f"-DOPENSSL_CRYPTO_LIBRARY={openssl / 'lib/libcrypto.a'}",
                 f"-DOPENSSL_SSL_LIBRARY={openssl / 'lib/libssl.a'}",
                 f"-DCMAKE_C_FLAGS={prefixes}", "-DCMAKE_EXE_LINKER_FLAGS=-Wl,-z,relro,-z,now"]
    env = build_tools.build_env()
    run(configure, env=env)
    run(["cmake", "--build", build, "--target", "mosquitto", "--", jobs()], env=env)
    return build / "src/mosquitto", configure


def build_libvpx(source_tar, work):
    """Static libvpx, built in its source folder so no build folder is in __FILE__.
    Returns the folder its files are in, for pkg-config's sysroot."""
    src, dest = build_tools.extract(source_tar, work / "libvpx-src"), work / "libvpx"
    configure = ["./configure", *VPX_CONFIGURE]
    env = clean_env()
    run(configure, cwd=src, env=env)
    run(["make", jobs()], cwd=src, env=env)
    run(["make", "install", f"DESTDIR={dest}"], cwd=src, env=env)
    return dest, configure


def build_ffmpeg(src_tar, sha, work, vpx):
    """In-tree build with a VERSION file, for the reasons in build_tools.build_ffmpeg."""
    src = build_tools.extract(src_tar, work / "ffmpeg-src")
    release = (src / "RELEASE").read_text().strip()
    (src / "VERSION").write_text(f"{release}-{sha[:7]}\n")
    configure = ["./configure", *FFMPEG_CONFIGURE, f"--arch={ARCH}", "--cc=gcc",
                 "--extra-ldflags=-Wl,-z,relro,-z,now"]
    env = build_tools.build_env()
    # Only our libvpx, and no path to it in FFmpeg's own record of its options.
    env.update({"PKG_CONFIG_LIBDIR": f"{vpx}{VPX_PREFIX}/lib/pkgconfig",
                "PKG_CONFIG_SYSROOT_DIR": str(vpx)})
    run(configure, cwd=src, env=env)
    run(["make", jobs(), "ffmpeg"], cwd=src, env=env)
    return src / "ffmpeg", configure


def build(lock_dir, out):
    lock_dir, out = Path(lock_dir).resolve(), Path(out).resolve()
    build_runtime_linux.on_linux()
    if out.exists():
        raise ValueError(f"Output folder already exists: {out}")
    for tool in NEEDS:
        if not shutil.which(tool):
            raise ValueError(f"Needs {tool}. On Ubuntu: apt install build-essential cmake nasm "
                             "perl pkg-config")
    lock = json.loads(LOCK.read_text())
    preserve.use_lock(LOCK)
    preserve.verify(lock_dir, lock)
    tars = {key: preserve.export_path(lock_dir, build_tools.export_name(lock, key))
            for key in ("mosquitto", "openssl", "ffmpeg", "libvpx")}
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / f".{out.name}-work"
    remove(work)                    # a previous failed run of this script
    work.mkdir()
    maps = build_runtime.path_maps(work, work / "cargo")
    openssl = build_openssl(tars["openssl"], work)
    mosquitto_src = build_tools.extract(tars["mosquitto"], work / "mosquitto-src")
    vpx, vpx_configure = build_libvpx(tars["libvpx"], work)
    ffmpeg_sha = build_tools.export_name(lock, "ffmpeg").rsplit("@", 1)[1]
    staging = work / "out"
    (staging / "bin").mkdir(parents=True)
    notes = {}
    for key, (binary, configure) in {
            "mosquitto": build_mosquitto(mosquitto_src, work, openssl, maps),
            "ffmpeg": build_ffmpeg(tars["ffmpeg"], ffmpeg_sha, work, vpx)}.items():
        shutil.copy2(binary, staging / "bin" / key)
        run(["strip", staging / "bin" / key])
        notes[key] = {f"linux {ARCH}": build_tools.shown(configure, maps)}
    sources = {"mosquitto": mosquitto_src, "openssl": work / "openssl-src",
               "ffmpeg": work / "ffmpeg-src"}
    licenses = staging / "licenses"
    build_tools.write_licenses(licenses, sources, lock, notes)
    for name in ("LICENSE", "PATENTS"):
        shutil.copyfile(work / "libvpx-src" / name, licenses / f"libvpx-{name}")
    (licenses / "libvpx-SOURCE.txt").write_text(build_tools.source_note(
        LIBVPX, build_tools.export_name(lock, "libvpx").rsplit("@", 1)[1],
        "License: BSD-3-Clause (static, linked into ffmpeg)",
        {f"linux {ARCH}": build_tools.shown(vpx_configure, maps)}))
    (licenses / "gcc-NOTICE.txt").write_text(RUNTIME_NOTE)
    staging.rename(out)
    shutil.rmtree(work)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lock_dir", type=Path, nargs="?", default=ROOT / "data/desktop")
    parser.add_argument("out", type=Path, nargs="?", default=build_runtime.BUILD / "tools-linux")
    args = parser.parse_args(argv)
    try:
        out = build(args.lock_dir, args.out)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Cannot build the tools: {error}")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
