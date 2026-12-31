"""Build the universal (arm64 + x86_64) Mosquitto broker and LGPL FFmpeg the
desktop app ships in Resources/bin.

    build_tools.py [lock-dir] [out]     defaults: data/desktop desktop/build/tools

Sources come only from the sealed desktop snapshot's exports, verified first.
No network. Each architecture builds the same static OpenSSL as
build_runtime.py, then Mosquitto (broker only, TLS from that OpenSSL) and a
static FFmpeg that is never --enable-gpl or --enable-nonfree. lipo joins the
slices. Needs cmake, and nasm for FFmpeg's x86_64 assembly. Writes out/bin,
out/licenses and nothing outside desktop/build or out. Never contacts a printer.
"""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from tools import preserve  # noqa: E402
import build_runtime  # noqa: E402
from build_runtime import DEPLOYMENT_TARGET, clean_env, remove, run  # noqa: E402
import universal  # noqa: E402

LOCK = build_runtime.LOCK
BUILD = build_runtime.BUILD
# libvpx is for Linux only: build_tools_linux.py.
REPOS = {"mosquitto": "eclipse-mosquitto/mosquitto", "ffmpeg": "FFmpeg/FFmpeg",
         "openssl": "openssl/openssl", "libvpx": "webmproject/libvpx"}
MOSQUITTO_CMAKE = ("-DWITH_TLS=ON", "-DWITH_CLIENTS=OFF", "-DWITH_APPS=OFF",
                   "-DWITH_PLUGINS=OFF", "-DWITH_CJSON=OFF", "-DDOCUMENTATION=OFF",
                   "-DWITH_STATIC_LIBRARIES=OFF", "-DCMAKE_BUILD_TYPE=Release",
                   f"-DCMAKE_OSX_DEPLOYMENT_TARGET={DEPLOYMENT_TARGET}",
                   # The broker loads nothing from a build folder.
                   "-DCMAKE_SKIP_RPATH=ON", "-DOPENSSL_USE_STATIC_LIBS=TRUE")
# LGPL 2.1+: no --enable-gpl, --enable-nonfree or --enable-version3. With
# autodetect off, no TLS library (not even SecureTransport) and no external
# library is linked, so the network protocols have no TLS (the plan's
# --disable-network-tls-libs is not an FFmpeg option). libavutil still links
# CoreFoundation, CoreVideo and CoreMedia from /System on every Darwin build.
# Default decoders and demuxers stay. --disable-debug keeps absolute build
# paths (DWARF) out of the objects.
# --enable-videotoolbox (R11) adds macOS's own H.264 encoder from /System for
# the timelapse render, because libx264 is GPL.
FFMPEG_CONFIGURE = ("--disable-autodetect", "--disable-doc", "--disable-ffplay",
                    "--disable-ffprobe", "--disable-debug", "--disable-shared",
                    "--enable-static", "--target-os=darwin", "--enable-videotoolbox")
FFMPEG_ARCH = {"arm64": "aarch64", "x86_64": "x86_64"}
LICENSES = {     # export -> (file in the source, name under licenses/)
    "mosquitto": [("LICENSE.txt", "mosquitto-LICENSE.txt"), ("epl-v20", "mosquitto-epl-v20"),
                  ("edl-v10", "mosquitto-edl-v10")],
    "openssl": [("LICENSE.txt", "openssl-LICENSE.txt")],
    "ffmpeg": [("COPYING.LGPLv2.1", "ffmpeg-COPYING.LGPLv2.1")],
}


def export_name(lock, key):
    names = [n for n in lock.get("exports", {}) if n.startswith(REPOS[key] + "@")]
    if len(names) != 1:
        raise ValueError(f"Lock needs exactly one {REPOS[key]} export")
    return names[0]


def extract(tar, dest):
    dest.mkdir()
    run(["tar", "-xf", tar, "-C", dest])
    return dest


def build_env():
    """No inherited flags (CMake and configure get them on the command line),
    and nothing from Homebrew or elsewhere on this machine via pkg-config."""
    env = clean_env()
    env.update({"MACOSX_DEPLOYMENT_TARGET": DEPLOYMENT_TARGET,
                "PKG_CONFIG_LIBDIR": "/nonexistent", "PKG_CONFIG_PATH": ""})
    return env


def shown(command, maps):
    """A command line for SOURCE.txt, with each build folder written as a
    placeholder ($HOME, $WORK, ...). Most specific first: $WORK is under $HOME."""
    names = {"/home": "$HOME", "/build": "$WORK", "/cargo": "$CARGO_HOME"}
    text = shlex.join(str(c) for c in command)
    for old, new in reversed(maps):
        text = text.replace(old, names[new])
    return text


def build_mosquitto(src, work, arch, openssl, maps):
    build = work / f"mosquitto-build-{arch}"
    configure = ["cmake", "-S", src, "-B", build, "-G", "Unix Makefiles", *MOSQUITTO_CMAKE,
                 f"-DCMAKE_OSX_ARCHITECTURES={arch}", f"-DOPENSSL_ROOT_DIR={openssl}",
                 f"-DOPENSSL_INCLUDE_DIR={openssl / 'include'}",
                 f"-DOPENSSL_CRYPTO_LIBRARY={openssl / 'lib/libcrypto.a'}",
                 f"-DOPENSSL_SSL_LIBRARY={openssl / 'lib/libssl.a'}",
                 "-DCMAKE_C_FLAGS=" + " ".join(f"-ffile-prefix-map={o}={n}" for o, n in maps)]
    env = build_env()
    run(configure, env=env)
    run(["cmake", "--build", build, "--target", "mosquitto", "--", f"-j{os.cpu_count() or 4}"],
        env=env)
    return build / "src/mosquitto", configure


def build_ffmpeg(src_tar, sha, work, arch):
    """In-tree build: sources compile by relative path, so no build folder in __FILE__.
    The export has no .git, so version.sh would ask git and find the enclosing
    checkout's commit. A VERSION file (RELEASE plus the pinned commit) wins."""
    src = extract(src_tar, work / f"ffmpeg-src-{arch}")
    release = (src / "RELEASE").read_text().strip()
    (src / "VERSION").write_text(f"{release}-{sha[:7]}\n")
    flags = f"-arch {arch} -mmacosx-version-min={DEPLOYMENT_TARGET}"
    configure = ["./configure", *FFMPEG_CONFIGURE, f"--arch={FFMPEG_ARCH[arch]}",
                 "--cc=clang", f"--extra-cflags={flags}", f"--extra-ldflags={flags}"]
    if arch != host_arch():
        configure.append("--enable-cross-compile")
    env = build_env()
    run(configure, cwd=src, env=env)
    run(["make", f"-j{os.cpu_count() or 4}", "ffmpeg"], cwd=src, env=env)
    return src / "ffmpeg", configure


def host_arch():
    return os.uname().machine


def source_note(repo, sha, version_line, configure):
    lines = "".join(f"Configure ({arch}): {line}\n" for arch, line in configure.items())
    return f"Source: https://github.com/{repo}\nCommit: {sha}\n{version_line}\n{lines}"


def write_licenses(dest, sources, lock, notes):
    dest.mkdir()
    for key, files in LICENSES.items():
        for name, target in files:
            shutil.copyfile(sources[key] / name, dest / target)
    for key, configure in notes.items():
        sha = export_name(lock, key).rsplit("@", 1)[1]
        version = f"OpenSSL: {export_name(lock, 'openssl')} (static, linked in)" \
            if key == "mosquitto" else ("License: LGPL-2.1-or-later\nChange: the build adds a "
                                        "VERSION file (RELEASE plus the short commit) so "
                                        "the version names the pinned source")
        (dest / f"{key}-SOURCE.txt").write_text(
            source_note(REPOS[key], sha, version, configure))


def build(lock_dir, out):
    lock_dir, out = Path(lock_dir).resolve(), Path(out).resolve()
    if out.exists():
        raise ValueError(f"Output folder already exists: {out}")
    lock = json.loads(LOCK.read_text())
    preserve.use_lock(LOCK)
    preserve.verify(lock_dir, lock)
    tars = {key: preserve.export_path(lock_dir, export_name(lock, key)) for key in REPOS}
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / f".{out.name}-work"
    remove(work)                    # a previous failed run of this script
    work.mkdir()
    # No cargo here; that pair never matches.
    maps = build_runtime.path_maps(work, work / "cargo")
    mosquitto_src = extract(tars["mosquitto"], work / "mosquitto-src")
    ffmpeg_sha = export_name(lock, "ffmpeg").rsplit("@", 1)[1]
    notes = {"mosquitto": {}, "ffmpeg": {}}     # export -> architecture -> configure line
    for arch in build_runtime.ARCHES:
        tree = work / arch / "bin"
        tree.mkdir(parents=True)
        openssl = build_runtime.build_openssl(tars["openssl"], work, arch)
        binary, configure = build_mosquitto(mosquitto_src, work, arch, openssl, maps)
        shutil.copy2(binary, tree / "mosquitto")
        notes["mosquitto"][arch] = shown(configure, maps)
        binary, configure = build_ffmpeg(tars["ffmpeg"], ffmpeg_sha, work, arch)
        shutil.copy2(binary, tree / "ffmpeg")
        notes["ffmpeg"][arch] = shown(configure, maps)
    staging = work / "out"
    universal.merge(work / "arm64", work / "x86_64", staging)
    sources = {"mosquitto": mosquitto_src, "openssl": work / "openssl-src-arm64",
               "ffmpeg": work / "ffmpeg-src-arm64"}
    write_licenses(staging / "licenses", sources, lock, notes)
    staging.rename(out)
    shutil.rmtree(work)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lock_dir", type=Path, nargs="?", default=ROOT / "data/desktop")
    parser.add_argument("out", type=Path, nargs="?", default=BUILD / "tools")
    args = parser.parse_args(argv)
    try:
        out = build(args.lock_dir, args.out)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Cannot build the tools: {error}")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
