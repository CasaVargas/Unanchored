"""Cross-compile the Windows (x86-64) Mosquitto broker and LGPL FFmpeg the
desktop app ships in bin.

    build_tools_windows.py [lock-dir] [out]
                               defaults: data/desktop desktop/build/tools-windows

Runs on Linux with mingw-w64, cmake, make, nasm and perl. The sources are the
same sealed desktop snapshot exports the macOS tools are built from, verified
first. No network. Both programs are statically linked, so they load only DLLs
that are part of Windows. FFmpeg is never --enable-gpl or --enable-nonfree.
Writes out/bin, out/licenses and nothing outside desktop/build or out. Never
contacts a printer.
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
import build_tools  # noqa: E402
from build_runtime import OPENSSL_PREFIX, clean_env, remove, run  # noqa: E402

LOCK = build_runtime.LOCK
ARCH = "x86_64"
PREFIX = "x86_64-w64-mingw32-"
# GCC with Windows' own threads, so nothing needs libwinpthread.
CC = PREFIX + "gcc-win32"
# Windows 10, the oldest version the app supports.
WINDOWS_10 = "-D_WIN32_WINNT=0x0A00"
MOSQUITTO_CMAKE = (*(o for o in build_tools.MOSQUITTO_CMAKE if "OSX" not in o),
                   "-DCMAKE_SYSTEM_NAME=Windows", "-DCMAKE_SYSTEM_PROCESSOR=AMD64",
                   # Only the client library uses threads. On Windows it wants pthreads.
                   "-DWITH_THREADING=OFF")
# As on macOS, but the timelapse encoder is Windows' own H.264 (Media
# Foundation, h264_mf), because libx264 is GPL. autodetect off also turns off
# threads, so Windows threads are named here.
FFMPEG_CONFIGURE = (*(o for o in build_tools.FFMPEG_CONFIGURE
                      if o not in ("--target-os=darwin", "--enable-videotoolbox")),
                    "--target-os=mingw32", "--enable-w32threads", "--enable-mediafoundation")
RUNTIME_NOTE = """The Windows programs in bin are compiled with GCC and mingw-w64.

They contain parts of the GCC runtime library (libgcc), which is under
GPL-3.0-or-later with the GCC Runtime Library Exception 3.1. The exception
allows programs compiled with GCC to be distributed under their own licence:
https://www.gnu.org/licenses/gcc-exception-3.1.html

They also contain start-up code and import libraries from mingw-w64, which is
in the public domain or under the Zope Public License 2.1:
https://www.mingw-w64.org/
"""


def jobs():
    return f"-j{os.cpu_count() or 4}"


def prefix_maps(maps):
    return " ".join(f"-ffile-prefix-map={old}={new}" for old, new in maps)


def build_openssl(source_tar, work):
    """Static OpenSSL with the same options as the macOS builds. No prefix maps:
    it keeps its compiler flags as text, and they would name the build folder."""
    src, dest = build_tools.extract(source_tar, work / "openssl-src"), work / "openssl"
    env = clean_env()
    run(["perl", "Configure", "mingw64", f"--cross-compile-prefix={PREFIX}", "no-shared",
         "no-module", "no-tests", "no-docs", "no-apps", f"--prefix={OPENSSL_PREFIX}",
         f"--openssldir={OPENSSL_PREFIX}/ssl", "--libdir=lib", WINDOWS_10],
        cwd=src, env=env)
    run(["make", jobs(), "build_libs"], cwd=src, env=env)
    run(["make", "install_dev", f"DESTDIR={dest}"], cwd=src, env=env)
    return Path(str(dest) + OPENSSL_PREFIX)


def build_mosquitto(src, work, openssl, maps):
    build = work / "mosquitto-build"
    configure = ["cmake", "-S", src, "-B", build, "-G", "Unix Makefiles", *MOSQUITTO_CMAKE,
                 f"-DCMAKE_C_COMPILER={CC}", f"-DCMAKE_CXX_COMPILER={PREFIX}g++-win32",
                 f"-DCMAKE_RC_COMPILER={PREFIX}windres",
                 f"-DOPENSSL_ROOT_DIR={openssl}",
                 f"-DOPENSSL_INCLUDE_DIR={openssl / 'include'}",
                 f"-DOPENSSL_CRYPTO_LIBRARY={openssl / 'lib/libcrypto.a'}",
                 f"-DOPENSSL_SSL_LIBRARY={openssl / 'lib/libssl.a'}",
                 f"-DCMAKE_C_FLAGS={WINDOWS_10} {prefix_maps(maps)}",
                 "-DCMAKE_EXE_LINKER_FLAGS=-static -s",
                 # After libcrypto: the Windows libraries a static OpenSSL needs.
                 "-DCMAKE_C_STANDARD_LIBRARIES=-lws2_32 -lgdi32 -lcrypt32 -ladvapi32 -luser32"]
    env = build_tools.build_env()
    run(configure, env=env)
    run(["cmake", "--build", build, "--target", "mosquitto", "--", jobs()], env=env)
    return build / "src/mosquitto.exe", configure


def build_ffmpeg(src_tar, sha, work):
    """In-tree build with a VERSION file, for the reasons in build_tools.build_ffmpeg."""
    src = build_tools.extract(src_tar, work / "ffmpeg-src")
    release = (src / "RELEASE").read_text().strip()
    (src / "VERSION").write_text(f"{release}-{sha[:7]}\n")
    configure = ["./configure", *FFMPEG_CONFIGURE, f"--arch={ARCH}", "--enable-cross-compile",
                 f"--cross-prefix={PREFIX}", f"--cc={CC}", f"--extra-cflags={WINDOWS_10}",
                 "--extra-ldflags=-static"]
    env = build_tools.build_env()
    run(configure, cwd=src, env=env)
    run(["make", jobs(), "ffmpeg.exe"], cwd=src, env=env)
    return src / "ffmpeg.exe", configure


def build(lock_dir, out):
    lock_dir, out = Path(lock_dir).resolve(), Path(out).resolve()
    if out.exists():
        raise ValueError(f"Output folder already exists: {out}")
    for tool in (CC, "cmake", "make", "nasm", "perl"):
        if not shutil.which(tool):
            raise ValueError(f"Needs {tool}. On Ubuntu: apt install mingw-w64 cmake make nasm perl")
    lock = json.loads(LOCK.read_text())
    preserve.use_lock(LOCK)
    preserve.verify(lock_dir, lock)
    tars = {key: preserve.export_path(lock_dir, build_tools.export_name(lock, key))
            for key in build_tools.REPOS}
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / f".{out.name}-work"
    remove(work)                    # a previous failed run of this script
    work.mkdir()
    maps = build_runtime.path_maps(work, work / "cargo")
    openssl = build_openssl(tars["openssl"], work)
    mosquitto_src = build_tools.extract(tars["mosquitto"], work / "mosquitto-src")
    ffmpeg_sha = build_tools.export_name(lock, "ffmpeg").rsplit("@", 1)[1]
    staging = work / "out"
    (staging / "bin").mkdir(parents=True)
    notes = {}
    for key, (binary, configure) in {
            "mosquitto": build_mosquitto(mosquitto_src, work, openssl, maps),
            "ffmpeg": build_ffmpeg(tars["ffmpeg"], ffmpeg_sha, work)}.items():
        shutil.copyfile(binary, staging / "bin" / f"{key}.exe")
        notes[key] = {f"windows {ARCH}": build_tools.shown(configure, maps)}
    sources = {"mosquitto": mosquitto_src, "openssl": work / "openssl-src",
               "ffmpeg": work / "ffmpeg-src"}
    build_tools.write_licenses(staging / "licenses", sources, lock, notes)
    (staging / "licenses/mingw-w64-NOTICE.txt").write_text(RUNTIME_NOTE)
    staging.rename(out)
    shutil.rmtree(work)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lock_dir", type=Path, nargs="?", default=ROOT / "data/desktop")
    parser.add_argument("out", type=Path, nargs="?", default=build_runtime.BUILD / "tools-windows")
    args = parser.parse_args(argv)
    try:
        out = build(args.lock_dir, args.out)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Cannot build the tools: {error}")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
