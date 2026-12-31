"""Package the Unanchored Linux app for 64-bit x86: .deb, .rpm, Arch package and AppImage.

    package_linux.py [--lock-dir DIR] [--snapshot DIR] [--parts] [--rebuild]

Runs in the build container, desktop/Dockerfile.linux (Ubuntu 22.04), as a normal
user. LOCK-DIR is the sealed desktop snapshot (desktop.lock.json), default
data/desktop. SNAPSHOT is the sealed sources snapshot for the core, default
data/snapshot.

--parts builds only Python, Mosquitto and FFmpeg, for the tests that use them.
They are reused when their inputs have not changed. --rebuild always builds them
again. Each step stops the script on failure. Writes under desktop/build, the
Tauri target folder and dist:

    Unanchored-<version>-linux-x64.deb
    Unanchored-<version>-linux-x64.rpm
    Unanchored-<version>-linux-x64.pkg.tar.zst  for Arch and Manjaro
    Unanchored-<version>-linux-x64.AppImage
    Unanchored-<version>-linux-x64-sources.tar   the sources of the libraries in the
                                                 AppImage, to publish next to it

Uses the network for npm, crates.io, PyPI and Ubuntu's archive. Never contacts a
printer.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parent
for path in (ROOT, SCRIPTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
from tools import preserve  # noqa: E402
import build_runtime_linux  # noqa: E402
import check_linux  # noqa: E402
import native_packages  # noqa: E402
import package_steps  # noqa: E402
import ubuntu_packages  # noqa: E402

DESKTOP = ROOT / "desktop"
BUILD = DESKTOP / "build"
STAGE = BUILD / "stage"
TAURI = DESKTOP / "src-tauri"
TARGET = "x86_64-unknown-linux-gnu"
BUNDLES = TAURI / "target" / TARGET / "release/bundle"
LOCK = ROOT / "desktop.lock.json"
# Where Tauri looks for its AppImage tools before it downloads them, by asset name.
# It would take the last one from a release that changes, so all come from the lock.
APPIMAGE_TOOLS = {
    "AppRun-x86_64": "AppRun-x86_64",
    "linuxdeploy-x86_64.AppImage": "linuxdeploy-07333c6-x86_64/linuxdeploy-07333c6-x86_64.AppImage",
    "linuxdeploy-plugin-appimage-x86_64.AppImage":
        "linuxdeploy-plugin-appimage-x86_64/linuxdeploy-plugin-appimage.AppImage",
}
COPYRIGHT = """\
Unanchored, https://github.com/CasaVargas/Unanchored
Copyright (c) Casa Vargas LLC and the Unanchored contributors
License: AGPL-3.0-or-later. Its text is in /usr/lib/Unanchored/core/LICENSE.

The package also holds Python, Mosquitto, OpenSSL, FFmpeg, libvpx, the ankerctl
printer protocol, Python packages and Rust crates. Their licences and sources are
in /usr/lib/Unanchored/licenses.
"""
SOURCES_README = """\
Source code of the libraries inside {name}.AppImage

ubuntu/      The source packages of the Ubuntu 22.04 libraries, in the versions that
             usr/lib/Unanchored/licenses/appimage-packages.txt inside the AppImage lists
FFmpeg-*     FFmpeg. How it is built: desktop/scripts/build_tools_linux.py
type2-runtime-*, fuse-*
             The start code of the AppImage and libfuse, which is linked into it
SHA256SUMS   The checksum of every file here

The app's own source is at https://github.com/CasaVargas/Unanchored
"""


def step(text):
    print(f"\n== {text}", flush=True)


def run(command, **kwargs):
    subprocess.run([str(c) for c in command], check=True, **kwargs)


def fresh(folder):
    """An empty place for a build output. Only folders under desktop/build."""
    if BUILD not in folder.parents:
        raise ValueError(f"Not a build folder: {folder}")
    if folder.exists():
        shutil.rmtree(folder)
    return folder


def asset(lock_dir, lock, name):
    """The one asset of the sealed snapshot with this file name."""
    found = [a for a in lock["assets"] if a.endswith("/" + name)]
    if len(found) != 1:
        raise ValueError(f"The lock needs exactly one {name}")
    return lock_dir / "releases" / found[0]


def export(lock_dir, lock, repo):
    """(the export of this repository in the sealed snapshot, its commit)"""
    found = [e for e in lock["exports"] if e.startswith(repo + "@")]
    if len(found) != 1:
        raise ValueError(f"The lock needs exactly one {repo} export")
    return preserve.export_path(lock_dir, found[0]), found[0].rsplit("@", 1)[1]


def parts(lock_dir, rebuild):
    """Python and the tools, side by side. Each is reused when its inputs have not changed."""
    shared = [lock_dir / "desktop.lock.json", ROOT / "tools/preserve.py", SCRIPTS / "build_runtime.py",
              SCRIPTS / "build_runtime_linux.py", DESKTOP / "Dockerfile.linux"]
    jobs = {"runtime": ([*shared, DESKTOP / "requirements-linux.txt", DESKTOP / "requirements-linux-build.txt"],
                        ["build_runtime_linux.py", "--lock-dir", lock_dir, "--out"]),
            "tools-linux": ([*shared, SCRIPTS / "build_tools.py", SCRIPTS / "build_tools_linux.py"],
                            ["build_tools_linux.py", lock_dir])}

    def build(name):
        inputs, (script, *args) = jobs[name]
        out = BUILD / name
        if package_steps.decide(out, inputs, force=rebuild) == "reuse":
            print(f"Reusing {out} (inputs unchanged)", flush=True)
            return
        run([sys.executable, SCRIPTS / script, *args, fresh(out)])
        package_steps.stamp(out, inputs)

    with ThreadPoolExecutor() as pool:
        list(pool.map(build, jobs))


def rust_env(cache):
    """Panic locations name source files. rustc applies the last matching mapping, so
    the most specific comes last. The unit separator allows spaces in a path."""
    env = {k: v for k, v in os.environ.items() if k not in ("RUSTFLAGS", "TAURI_CONFIG")}
    cargo = env.get("CARGO_HOME") or Path.home() / ".cargo"
    pairs = ((ROOT, "/unanchored"), (Path.home(), "/home"), (cargo, "/cargo"))
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(f"--remap-path-prefix={a}={b}" for a, b in pairs)
    env["XDG_CACHE_HOME"] = str(cache)
    return env


def seed_tools(lock_dir, lock, cache):
    """Put the pinned AppImage tools where Tauri looks for them. Returns the last one's path."""
    for name, place in APPIMAGE_TOOLS.items():
        target = cache / "tauri" / place
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(asset(lock_dir, lock, name), target)
        target.chmod(0o755)
    return target


def one(folder, pattern):
    found = list(folder.glob(pattern))
    if len(found) != 1:
        raise ValueError(f"expected one {pattern} in {folder}, found {len(found)}")
    return found[0]


def finish_deb(deb, out):
    """Pack the .deb again without the GStreamer plugin that Tauri puts in every one.
    It is ready-made, and only for apps that play media files. This one does not."""
    root = fresh(BUILD / "deb")
    run(["dpkg-deb", "--raw-extract", deb, root])
    plugin = "usr/lib/Unanchored/gstreamer-1.0"
    shutil.rmtree(root / plugin)
    sums, control = root / "DEBIAN/md5sums", root / "DEBIAN/control"
    sums.write_text("".join(line for line in sums.read_text().splitlines(True) if plugin not in line))
    size = sum(p.stat().st_size for p in (root / "usr").rglob("*") if p.is_file() and not p.is_symlink())
    control.write_text(re.sub(r"(?m)^Installed-Size: .*$", f"Installed-Size: {size // 1024}", control.read_text()))
    run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", root, out])


def from_deb(version, rpm, arch):
    """The .rpm and the Arch package, from the files finish_deb() left unpacked."""
    files = native_packages.tree(BUILD / "deb", fresh(BUILD / "native"))
    bundle = json.loads((TAURI / "tauri.linux.conf.json").read_text())["bundle"]
    about = native_packages.fields(version, bundle)
    with ThreadPoolExecutor() as pool:
        jobs = [pool.submit(native_packages.rpm, files, about, fresh(BUILD / "rpm"), rpm),
                pool.submit(native_packages.arch, files, about, arch)]
        for job in jobs:
            job.result()


def finish_appimage(appdir, out, plugin, lock_dir, lock, env):
    """Add the licences of the bundled libraries and pack the AppImage again.
    Returns the versions of the Ubuntu packages in it."""
    app = appdir / "usr/lib/Unanchored"
    shutil.rmtree(app)                      # linuxdeploy edits the programs it finds in here
    shutil.copytree(STAGE, app, symlinks=True)
    packages = ubuntu_packages.bundled(appdir, ubuntu_packages.owners())
    known = ubuntu_packages.versions(packages)
    ubuntu_packages.licences(appdir, packages)
    notices = app / "licenses"
    (notices / "appimage-packages.txt").write_text(ubuntu_packages.listing(packages, known), encoding="utf-8")
    shutil.copytree("/usr/share/common-licenses", notices / "common-licenses")
    with tarfile.open(export(lock_dir, lock, "AppImage/type2-runtime")[0]) as archive:
        (notices / "appimage-runtime-LICENSE.txt").write_bytes(archive.extractfile("LICENSE").read())
    print(f"{len(packages)} Ubuntu packages in the AppImage", flush=True)
    out.unlink(missing_ok=True)
    run([plugin, "--appdir", appdir], env={
        **env, "ARCH": "x86_64", "APPIMAGE_EXTRACT_AND_RUN": "1", "LDAI_OUTPUT": str(out),
        "LDAI_NO_APPSTREAM": "1", "LDAI_RUNTIME_FILE": str(asset(lock_dir, lock, "runtime-x86_64"))})
    return known


def collect_sources(name, known, lock_dir, lock, out):
    """One .tar with the sources of the LGPL and GPL libraries in the AppImage, and of the others."""
    folder = fresh(BUILD / "sources") / f"{name}-sources"
    (folder / "ubuntu").mkdir(parents=True)
    ubuntu_packages.download(known, folder / "ubuntu")
    for repo in ("FFmpeg/FFmpeg", "AppImage/type2-runtime"):
        source, sha = export(lock_dir, lock, repo)
        with source.open("rb") as raw, \
                gzip.GzipFile(folder / f"{repo.split('/')[1]}-{sha[:12]}.tar.gz", "wb", mtime=0) as packed:
            shutil.copyfileobj(raw, packed)
    shutil.copy2(asset(lock_dir, lock, "fuse-3.15.0.tar.xz"), folder)
    (folder / "README.txt").write_text(SOURCES_README.format(name=name), encoding="utf-8")
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    (folder / "SHA256SUMS").write_text(
        "".join(f"{preserve.digest(p)}  {p.relative_to(folder)}\n" for p in files), encoding="utf-8")
    with tarfile.open(out, "w") as archive:
        archive.add(folder, folder.name)
    return len(files)


def checked(label, root):
    problems = check_linux.check(root)
    if problems:
        raise ValueError(f"the {label} has problems:\n" + "\n".join(problems))
    print(f"The {label}: programs, libraries, licences and build paths are fine", flush=True)


def self_test(label, command):
    """The packaged app starts its server and stops it. GTK wants a screen, so a pretend one."""
    home = fresh(BUILD / "self-test")
    home.mkdir(parents=True)
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "APPIMAGE_EXTRACT_AND_RUN": "1", "TMPDIR": str(home)}
    result = subprocess.run(["xvfb-run", "-a", *map(str, command), "--self-test"], env=env,
                            capture_output=True, text=True, errors="replace", timeout=180)
    if result.returncode or "self-test ok" not in result.stdout:
        raise ValueError(f"self-test ({label}) failed with exit code {result.returncode}:\n"
                         + result.stdout + result.stderr)
    print(f"self-test ok ({label})", flush=True)


def package(lock_dir, snapshot, rebuild=False, only_parts=False):
    build_runtime_linux.on_linux()
    if not (lock_dir / "desktop.lock.json").is_file():
        raise ValueError(f"no sealed desktop.lock.json in {lock_dir}")
    if os.geteuid() == 0:
        raise ValueError("Run it as a normal user, not as root")
    os.umask(0o022)                         # the modes of the files end up in the packages
    Path.home().mkdir(parents=True, exist_ok=True)
    lock = json.loads(LOCK.read_text())
    preserve.use_lock(LOCK)
    preserve.verify(lock_dir, lock)
    version = json.loads((TAURI / "tauri.conf.json").read_text())["version"]
    name = f"Unanchored-{version}-linux-x64"

    step("1/8 Python, Mosquitto and FFmpeg")
    parts(lock_dir, rebuild)
    if only_parts:
        return []

    step("2/8 stage the core")
    run([sys.executable, SCRIPTS / "stage_core.py", "--snapshot", snapshot, "--out", fresh(BUILD / "core-stage")])

    step("3/8 assemble the stage")
    fresh(STAGE).mkdir(parents=True)
    shutil.copytree(BUILD / "core-stage/core", STAGE / "core")
    shutil.copytree(BUILD / "runtime/python", STAGE / "python", symlinks=True)
    # One name for Python. Tauri would turn its links into two more copies.
    for link in ("python", "python3"):
        (STAGE / "python/bin" / link).unlink()
    (STAGE / "python/bin/python3.12").rename(STAGE / "python/bin/python3")
    shutil.copytree(BUILD / "tools-linux/bin", STAGE / "bin")
    run([sys.executable, SCRIPTS / "licences.py", "assemble", STAGE / "licenses", "--python", STAGE / "python",
         "--from", BUILD / "core-stage/core/licenses", "--from", BUILD / "tools-linux/licenses"])
    run([sys.executable, SCRIPTS / "rust_notices.py", "--linux", TAURI, STAGE / "licenses/THIRD-PARTY-RUST.txt"])
    (BUILD / "deb-copyright").write_text(COPYRIGHT, encoding="utf-8")

    step("4/8 tauri build")
    if BUNDLES.exists():
        shutil.rmtree(BUNDLES)
    cache = BUILD / "tauri-cache"
    plugin = seed_tools(lock_dir, lock, cache)
    env = rust_env(cache)
    run(["npm", "ci", "--no-audit", "--no-fund"], cwd=DESKTOP)
    # linuxdeploy packs the AppImage too. finish_appimage() makes the one that counts.
    run(["npm", "run", "tauri", "build", "--", "--target", TARGET], cwd=DESKTOP,
        env={**env, "LDAI_RUNTIME_FILE": str(asset(lock_dir, lock, "runtime-x86_64"))})

    step("5/8 finish the packages and collect the sources")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    made = [dist / f"{name}{end}" for end in (".deb", ".rpm", ".pkg.tar.zst", ".AppImage", "-sources.tar")]
    for path in made:
        path.unlink(missing_ok=True)        # never leave an older one beside a new one
    deb, rpm, arch, appimage, sources = (BUILD / path.name for path in made)
    finish_deb(one(BUNDLES / "deb", "*.deb"), deb)
    from_deb(version, rpm, arch)
    known = finish_appimage(one(BUNDLES / "appimage", "*.AppDir"), appimage, plugin, lock_dir, lock, env)
    count = collect_sources(name, known, lock_dir, lock, sources)
    print(f"{count} source files", flush=True)

    step("6/8 unpack and check the packages")
    # Tauri's own name for this folder. The app finds its files next to a program in it.
    root = fresh(BUILD / "unpacked") / "deb/data"
    root.mkdir(parents=True)
    run(["dpkg-deb", "--extract", deb, root])
    checked(".deb", root)
    # bsdtar reads the .rpm and the Arch package alike.
    for package, label in ((rpm, ".rpm"), (arch, "Arch package")):
        folder = BUILD / "unpacked" / label.split()[0].strip(".")
        folder.mkdir()
        run(["bsdtar", "-xf", package, "-C", folder])
        checked(label, folder)
    run([appimage, "--appimage-extract"], cwd=BUILD / "unpacked", stdout=subprocess.DEVNULL)
    checked("AppImage", BUILD / "unpacked/squashfs-root")

    step("7/8 self-test")
    self_test(".deb", [root / "usr/bin/unanchored"])
    self_test("AppImage", [appimage])

    step("8/8 keep the packages")
    for source, target in zip((deb, rpm, arch, appimage, sources), made):
        shutil.copy2(source, target)
        print(f"{target} ({target.stat().st_size / 1e6:.0f} MB)")
    return made


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lock-dir", type=Path, default=ROOT / "data/desktop")
    parser.add_argument("--snapshot", type=Path, default=ROOT / "data/snapshot")
    parser.add_argument("--parts", action="store_true")
    parser.add_argument("--rebuild", action="store_true")
    args = parser.parse_args(argv)
    try:
        package(args.lock_dir.resolve(), args.snapshot.resolve(), args.rebuild, args.parts)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"package_linux: {error}")


if __name__ == "__main__":
    main()
