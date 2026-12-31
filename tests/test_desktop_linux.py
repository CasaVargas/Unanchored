"""The Linux desktop runtime, tools and packages. The checks on built files need
desktop/scripts/package_linux.py --parts to have run.
No network, no printer."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from unittest import TestCase, mock, skipUnless
import urllib.request

from tests.test_desktop_build import (ROOT, SNAPSHOT, canonical, load_script, load_stage_core,
                                      requirement_lines)
from tests.test_desktop_shell import workflow_steps
from tools import preserve, timelapse

sys.path.insert(0, str(ROOT / "desktop/scripts"))
import check_linux  # noqa: E402
from check_linux import GLIBC, SYSTEM, loads, newest_glibc  # noqa: E402
import licences  # noqa: E402
import native_packages  # noqa: E402
import package_linux  # noqa: E402
import ubuntu_packages  # noqa: E402
from ubuntu_packages import is_elf  # noqa: E402

ON_LINUX = sys.platform == "linux"
PYTHON = ROOT / "desktop/build/runtime/python"
TOOLS = ROOT / "desktop/build/tools-linux"


def elf_files(root):
    return [p for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink() and is_elf(p)]


def pins(name):
    found = {}
    for line in requirement_lines(ROOT / f"desktop/{name}"):
        package, rest = line.split("==", 1)
        found[canonical(package)] = (rest.split()[0], re.findall(r"--hash=sha256:([0-9a-f]{64})", rest))
    return found


class Inputs(TestCase):
    def test_same_packages_as_macos(self):
        linux, mac = pins("requirements-linux.txt"), pins("requirements-macos.txt")
        self.assertEqual({n: v for n, (v, _) in linux.items()}, {n: v for n, (v, _) in mac.items()})
        for name, (_, hashes) in linux.items():
            self.assertEqual(len(hashes), 1, name)
        self.assertEqual(pins("requirements-linux-build.txt"), pins("requirements-windows-build.txt"))

    def test_ffmpeg_is_lgpl_with_vp9(self):
        flags = load_script("build_tools_linux").FFMPEG_CONFIGURE
        for banned in ("--enable-gpl", "--enable-nonfree", "--enable-version3",
                       "--target-os=darwin", "--enable-videotoolbox"):
            self.assertNotIn(banned, flags)
        for wanted in ("--disable-autodetect", "--disable-doc", "--disable-ffplay",
                       "--disable-ffprobe", "--enable-libvpx", "--enable-pthreads"):
            self.assertIn(wanted, flags)

    def test_mosquitto_has_no_macos_option(self):
        flags = load_script("build_tools_linux").MOSQUITTO_CMAKE
        self.assertIn("-DWITH_TLS=ON", flags)
        self.assertFalse([f for f in flags if "OSX" in f])

    def test_other_systems_are_refused(self):
        for name in ("build_runtime_linux", "build_tools_linux"):
            script = load_script(name)
            linux = sys.modules["build_runtime_linux"] if name == "build_tools_linux" else script
            for system, machine in (("darwin", "x86_64"), ("linux", "aarch64")):
                with self.subTest(name=name, system=system), tempfile.TemporaryDirectory() as tmp, \
                        mock.patch.object(linux.sys, "platform", system), \
                        mock.patch.object(linux.platform, "machine", return_value=machine):
                    with self.assertRaisesRegex(ValueError, "x86-64 Linux only"):
                        script.build(Path(tmp) / "empty", Path(tmp) / "out")
                    self.assertFalse((Path(tmp) / "out").exists())

    @skipUnless(ON_LINUX, "builds on Linux only")
    def test_refuses_unsealed_lock_dir(self):
        for name in ("build_runtime_linux", "build_tools_linux"):
            # The scripts select the desktop lock. Put the other tests' lock back.
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(preserve, "LOCK", preserve.LOCK):
                with self.assertRaises((ValueError, OSError)):
                    load_script(name).build(Path(tmp) / "empty", Path(tmp) / "out")
                self.assertFalse((Path(tmp) / "out").exists())


class Built(TestCase):
    """Rules for every program and library, in the runtime and in the tools."""
    def check_programs(self, root):
        files = list(elf_files(root))
        self.assertTrue(files)
        for path in files:
            with self.subTest(path=str(path.relative_to(root))):
                self.assertLessEqual(loads(path), SYSTEM)
                self.assertLessEqual(newest_glibc(path), GLIBC)

    def check_no_build_paths(self, root):
        # /src is where docs and CI mount the checkout in the build container.
        needles = [str(ROOT).encode(), str(Path.home()).encode(), b"/src/desktop/build", b"-work/"]
        found = [str(path.relative_to(root)) for path in root.rglob("*")
                 if path.is_file() and not path.is_symlink()
                 and any(n in path.read_bytes() for n in needles)]
        self.assertEqual(found, [])


@skipUnless(ON_LINUX and PYTHON.is_dir(), "build it with desktop/scripts/build_runtime_linux.py")
@skipUnless(shutil.which("readelf"), "needs readelf")
class Runtime(Built):
    def test_programs(self):
        self.check_programs(PYTHON)

    def test_no_build_paths(self):
        self.check_no_build_paths(PYTHON)

    def test_unused_parts_are_gone(self):
        for pattern in ("**/*tkinter*", "**/libtcl*", "**/_dbm.*", "**/readline.*", "**/_curses*", "**/_crypt.*",
                        "**/libncurses*", "lib/libpython*", "share", "include", "**/pip",
                        "**/setuptools", "**/__pycache__", "**/RECORD"):
            self.assertEqual(list(PYTHON.glob(pattern)), [], pattern)
        self.assertEqual({p.name for p in (PYTHON / "bin").iterdir()}, {"python", "python3", "python3.12"})

    @skipUnless((SNAPSHOT / "SHA256SUMS").is_file(), "needs a sealed data/snapshot")
    def test_runs_the_core_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, data = Path(tmp) / "app", Path(tmp) / "data"
            data.mkdir()
            load_stage_core().stage(SNAPSHOT, app)
            shutil.copytree(PYTHON, app / "python", symlinks=True)
            subprocess.check_call(["chmod", "-R", "a-w", str(app)])
            proc = subprocess.Popen(
                [str(app / "python/bin/python3"), "-B", "-E", "-s", "core/tools/serve.py",
                 "--port", "0", "--data", str(data)],
                cwd=app, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, env={"UNANCHORED_BUNDLED": "1", "PATH": "/usr/bin:/bin", "HOME": str(data)})
            try:
                port = json.loads(proc.stdout.readline())["port"]
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10) as answer:
                    self.assertIs(json.loads(answer.read())["protocol"], True)
            finally:
                proc.terminate()
                proc.communicate(timeout=20)
                subprocess.check_call(["chmod", "-R", "u+w", str(app)])
            self.assertEqual(list(app.rglob("*.pyc")), [])


@skipUnless(ON_LINUX and TOOLS.is_dir(), "build them with desktop/scripts/build_tools_linux.py")
@skipUnless(shutil.which("readelf"), "needs readelf")
class Tools(Built):
    def ffmpeg(self, *args):
        return subprocess.run([str(TOOLS / "bin/ffmpeg"), "-hide_banner", *args],
                              capture_output=True, text=True, check=True, timeout=60).stdout

    def test_programs(self):
        self.assertEqual({p.name for p in (TOOLS / "bin").iterdir()}, {"ffmpeg", "mosquitto"})
        self.check_programs(TOOLS)

    def test_no_build_paths(self):
        self.check_no_build_paths(TOOLS)

    def test_ffmpeg_lgpl(self):
        out = self.ffmpeg("-version")
        self.assertRegex(out, r"^ffmpeg version \d+\.\d+(\.\d+)?-[0-9a-f]{7} ")
        configuration = next(line for line in out.splitlines() if line.startswith("configuration:"))
        self.assertNotIn("--enable-gpl", configuration)
        self.assertNotIn("--enable-nonfree", configuration)
        self.assertNotRegex(self.ffmpeg("-protocols"), r"\b(tls|https)\b")

    def test_ffmpeg_camera_pipeline(self):
        # The live view's chain (tools/live.py): H.264 in, scale, MJPEG out.
        self.assertIn("h264", self.ffmpeg("-decoders").split())
        self.assertIn("mjpeg", self.ffmpeg("-encoders").split())
        self.assertIn("scale", self.ffmpeg("-filters").split())

    def test_timelapse_is_vp9(self):
        """The app's own render, from real frames to a finished file."""
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"UNANCHORED_BIN": str(TOOLS / "bin"),
                                             "UNANCHORED_DESKTOP": "1"}):
            lapse = timelapse.Timelapse(Path(tmp), lambda: None)
            name = "20260101T000000Z"
            (Path(tmp) / name).mkdir()
            self.ffmpeg("-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=321x241:rate=5",
                        "-frames:v", "10", "-start_number", "1", f"{tmp}/{name}/frame-%05d.jpg")
            lapse.render(name, 5, wait=True)
            self.assertEqual(lapse.rendering[name], "done")
            video = lapse.video(name)
            self.assertEqual(video.read_bytes()[4:8], b"ftyp")
            self.assertIn(b"vp09", video.read_bytes())
            self.ffmpeg("-loglevel", "error", "-xerror", "-i", str(video), "-f", "null", "-")

    def test_broker_with_built_mosquitto(self):
        python = next((str(p) for p in (sys.executable, PYTHON / "bin/python3") if Path(p).is_file()
                       and subprocess.run([str(p), "-B", "-s", "-c", "import cryptography"],
                                          capture_output=True).returncode == 0), None)
        if not python:
            self.skipTest("needs a Python with cryptography for the real handshake")
        if os.geteuid() == 0:
            self.skipTest("mosquitto drops root and cannot read the test's files")
        env = {"PATH": f"{TOOLS / 'bin'}:/usr/bin:/bin", "UNANCHORED_BIN": str(TOOLS / "bin"),
               "HOME": os.environ.get("HOME", "/tmp"), "PYTHONDONTWRITEBYTECODE": "1"}
        out = subprocess.run([python, "-B", "-s", "-m", "unittest", "-v", "tests.test_broker"],
                             cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr[-3000:])
        self.assertRegex(out.stderr, r"test_real_mosquitto_handshake .*\.\.\. ok")

    def test_licences(self):
        licenses = TOOLS / "licenses"
        for name in ("mosquitto-LICENSE.txt", "mosquitto-epl-v20", "mosquitto-edl-v10",
                     "openssl-LICENSE.txt", "ffmpeg-COPYING.LGPLv2.1", "libvpx-LICENSE",
                     "libvpx-PATENTS", "gcc-NOTICE.txt"):
            self.assertGreater((licenses / name).stat().st_size, 0, name)
        for name, repo in (("ffmpeg", "FFmpeg/FFmpeg"), ("mosquitto", "eclipse-mosquitto/mosquitto"),
                           ("libvpx", "webmproject/libvpx")):
            text = (licenses / f"{name}-SOURCE.txt").read_text()
            self.assertIn(f"https://github.com/{repo}", text)
            self.assertRegex(text, r"\b[0-9a-f]{40}\b")
            self.assertIn("Configure (linux x86_64)", text)


WORKFLOW = ROOT / ".github/workflows/desktop-linux.yml"
TAURI = ROOT / "desktop/src-tauri"


class Workflow(TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()
        self.names = [name for name, _ in workflow_steps(WORKFLOW)]

    def test_pins_and_permissions(self):
        uses = re.findall(r"(?m)^\s*(?:-\s+)?uses:\s*(.*)$", self.text)
        self.assertTrue(uses)
        for value in uses:
            self.assertRegex(value, r"^\S+@[0-9a-f]{40}\s+#\s*v\d")
        self.assertRegex(self.text, r"(?m)^permissions:\n  contents: read\n")
        self.assertNotRegex(self.text, r"(?m)^\s+(contents: write|packages: write|id-token: write)")
        self.assertNotIn("pull_request_target", self.text)
        self.assertNotIn("secrets.", self.text)

    def test_checks_come_before_the_upload(self):
        for before, after in (("Unit tests", "Package the app"), ("Rust tests", "Package the app"),
                              ("Verify the desktop snapshot", "Package the app"),
                              ("Build Python, Mosquitto and FFmpeg", "Unit tests"),
                              ("Package the app", "Upload the packages")):
            self.assertLess(self.names.index(before), self.names.index(after))

    def test_every_package_is_tried(self):
        for end in ("deb", "rpm", "pkg.tar.zst", "AppImage"):
            self.assertIn(f"package: {end} }}", self.text)
            self.assertIn(f"dist/*.{end}\n", self.text)

    def test_sources_are_published_with_the_appimage(self):
        self.assertIn("Upload the sources of the bundled libraries", self.names)

    def test_build_container_is_pinned(self):
        text = (ROOT / "desktop/Dockerfile.linux").read_text()
        images = re.findall(r"(?m)^FROM (\S+)", text)
        self.assertEqual(len(images), 3)
        for image in images:
            self.assertRegex(image, r"@sha256:[0-9a-f]{64}$")
        # The last image decides the oldest glibc the app works with.
        self.assertTrue(images[-1].startswith("ubuntu:22.04@"))


class Package(TestCase):
    def test_settings(self):
        bundle = json.loads((TAURI / "tauri.linux.conf.json").read_text())["bundle"]
        self.assertEqual(bundle["targets"], ["deb", "appimage"])
        self.assertIn(f"libc6 (>= {GLIBC[0]}.{GLIBC[1]})", bundle["linux"]["deb"]["depends"])
        for icon in bundle["icon"]:
            self.assertTrue((TAURI / icon).is_file(), icon)

    def test_appimage_tools_come_from_the_lock(self):
        lock = json.loads((ROOT / "desktop.lock.json").read_text())
        for name in (*package_linux.APPIMAGE_TOOLS, "runtime-x86_64", "fuse-3.15.0.tar.xz"):
            self.assertEqual(package_linux.asset(Path("x"), lock, name).name, name)
        # Where Tauri looks for them can change with its version. Compare with
        # prepare_tools() in tauri-bundler before changing this line.
        cli = json.loads((ROOT / "desktop/package.json").read_text())["devDependencies"]["@tauri-apps/cli"]
        self.assertEqual(cli, "2.13.1")

    def test_other_packages_hold_the_files_of_the_deb(self):
        bundle = json.loads((TAURI / "tauri.linux.conf.json").read_text())["bundle"]
        about = native_packages.fields("1.2.3", bundle)
        with tempfile.TemporaryDirectory() as tmp:
            deb, out = Path(tmp) / "deb", Path(tmp) / "out"
            for name in ("DEBIAN/control", "usr/bin/unanchored", "usr/share/doc/unanchored/copyright"):
                (deb / name).parent.mkdir(parents=True, exist_ok=True)
                (deb / name).write_text("x")
            native_packages.tree(deb, out)
            files = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
        self.assertEqual(files, {"usr/bin/unanchored", "usr/share/licenses/unanchored/LICENSE"})
        spec = native_packages.SPEC.format(**about, tree="/x")
        self.assertIn("Version: 1.2.3\n", spec)
        self.assertIn(f"Requires: libc.so.6(GLIBC_{GLIBC[0]}.{GLIBC[1]})(64bit)\n", spec)
        self.assertIn("%{buildroot}", spec)
        info = native_packages.pkginfo(about, 5, 6)
        self.assertIn("pkgver = 1.2.3-1\n", info)
        self.assertIn(f"depend = glibc>={GLIBC[0]}.{GLIBC[1]}\n", info)

    def test_only_build_folders_are_emptied(self):
        with self.assertRaisesRegex(ValueError, "Not a build folder"):
            package_linux.fresh(ROOT / "data")

    @skipUnless(ON_LINUX, "a shell script for Linux")
    def test_try_script_needs_a_container(self):
        if Path("/.dockerenv").exists():
            self.skipTest("this is a container")
        done = subprocess.run(["bash", str(ROOT / "desktop/scripts/try_linux.sh"), "x.deb"],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertIn("throwaway container only", done.stderr)


class Packages(TestCase):
    """Which Ubuntu package each bundled library comes from."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = self.root / "app"

    def add(self, name, data=b"\x7fELF"):
        path = self.app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def test_old_paths_are_the_same_files(self):
        (self.root / "zlib1g:amd64.list").write_text("/.\n/lib/x86_64-linux-gnu/libz.so.1\n")
        self.assertEqual(ubuntu_packages.owners(self.root)["/usr/lib/x86_64-linux-gnu/libz.so.1"], "zlib1g:amd64")

    def test_finds_the_package(self):
        lib = "/usr/lib/x86_64-linux-gnu/"
        owned = {lib + "libgtk-3.so.0": "libgtk-3-0:amd64", lib + "gio/libone.so": "one", lib + "a/libtwo.so": "two",
                 lib + "b/libtwo.so": "three", "/usr/share/schemas/x.xml": "schemas"}
        self.add("usr/lib/libgtk-3.so.0")
        self.add("usr/lib/libone.so")
        self.add("usr/share/schemas/x.xml", b"<x/>")
        self.add("usr/share/schemas/compiled", b"made here")
        self.add("usr/lib/Unanchored/bin/ffmpeg")
        self.add("usr/bin/unanchored")
        self.assertEqual(ubuntu_packages.bundled(self.app, owned), {
            "libgtk-3-0:amd64": ["usr/lib/libgtk-3.so.0"], "one": ["usr/lib/libone.so"],
            "schemas": ["usr/share/schemas/x.xml"]})
        # In two packages, or in none: the source would be a guess.
        for name in ("libtwo.so", "libnobody.so"):
            with self.subTest(name):
                self.add(f"usr/lib/{name}")
                with self.assertRaisesRegex(ValueError, name):
                    ubuntu_packages.bundled(self.app, owned)
                (self.app / "usr/lib" / name).unlink()

    def test_list_names_the_exact_source(self):
        text = ubuntu_packages.listing({"libz1:amd64": ["usr/lib/libz.so.1"]}, {"libz1:amd64": ("1:1.2", "zlib", "1:1.2")})
        self.assertIn("libz1 1:1.2 (source: zlib 1:1.2)\n    usr/lib/libz.so.1\n", text)

    def test_a_missing_source_is_an_error(self):
        known = {"libz1": ("1:1.2-3", "zlib", "1:1.2-3")}
        with mock.patch.object(ubuntu_packages.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "no source package for zlib"):
                ubuntu_packages.download(known, self.root)
            (self.root / "zlib_1.2-3.dsc").write_text("")
            ubuntu_packages.download(known, self.root)
        self.assertIn("zlib=1:1.2-3", run.call_args[0][0])


class Licences(TestCase):
    def test_components_follow_the_shipped_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            for component in licences.LINUX_PYTHON_COMPONENTS:
                path = Path(tmp, component[1])
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"")
            text = licences.python_components(tmp)
            Path(tmp, licences.LINUX_MODULES.format("_bz2")).unlink()
            self.assertNotIn("bzip2 (", licences.python_components(tmp))
        for name, _, spdx, *_ in licences.LINUX_PYTHON_COMPONENTS:
            self.assertIn(f"{name} ({spdx})", text)
        self.assertNotIn("macOS", text)

    @skipUnless(PYTHON.is_dir(), "build it with desktop/scripts/build_runtime_linux.py")
    def test_every_component_is_in_the_runtime(self):
        for name, path, *_ in licences.LINUX_PYTHON_COMPONENTS:
            self.assertTrue((PYTHON / path).is_file(), name)


@skipUnless(ON_LINUX and shutil.which("readelf") and Path("/bin/true").is_file(), "needs Linux and readelf")
class Check(TestCase):
    """check_linux.py on a small made-up package. /bin/true stands in for each program."""
    def package(self, tmp, appimage):
        root = Path(tmp)
        for name in check_linux.REQUIRED:
            self.write(root / name, b"text")
        for name in ("python/bin/python3", "bin/mosquitto", "bin/ffmpeg"):
            shutil.copy("/bin/true", root / check_linux.APP / name)
        for name in (*check_linux.REQUIRED_LICENCES, *check_linux.APPIMAGE_LICENCES, "wheels/a/LICENSE"):
            self.write(root / check_linux.APP / "licenses" / name, b"licence")
        self.write(root / "usr/share/doc/unanchored/copyright", b"licence")
        if appimage:
            self.write(root / "AppRun", b"#!/bin/sh")
        return root

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o644)

    def check(self, change=lambda root: None, appimage=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.package(tmp, appimage)
            change(root)
            # The machine that runs the tests can have a newer glibc than the app supports.
            with mock.patch.object(check_linux, "GLIBC", (9, 9)):
                return check_linux.check(root, builder=[b"/home/builder"])

    def test_good_packages_pass(self):
        self.assertEqual(self.check(), [])
        self.assertEqual(self.check(appimage=True), [])

    def test_problems_are_found(self):
        app = check_linux.APP
        cases = {
            "bin/ffmpeg: missing": lambda r: (r / app / "bin/ffmpeg").unlink(),
            "bytecode": lambda r: self.write(r / app / "core/x.pyc", b"x"),
            "builder's path": lambda r: self.write(r / app / "core/x.txt", b"from /home/builder/src"),
            "libvpx-LICENSE: missing": lambda r: (r / app / "licenses/libvpx-LICENSE").unlink(),
            "unanchored/copyright: missing": lambda r: (r / "usr/share/doc/unanchored/copyright").unlink(),
            "cannot read it": lambda r: (r / app / "core/tools/serve.py").chmod(0o600),
            "broken link": lambda r: (r / "usr/lib/x").symlink_to("nowhere"),
        }
        for text, change in cases.items():
            with self.subTest(text):
                problems = self.check(change)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(text, problems[0])

    def test_library_rules(self):
        app, deb = check_linux.APP + "bin/ffmpeg", check_linux.PROGRAM
        allowed = check_linux.allowed
        self.assertTrue(allowed(app, "libc.so.6", False, set()))
        # Our own programs must run on any system, also from inside the AppImage.
        self.assertFalse(allowed(app, "libz.so.1", True, {"libz.so.1"}))
        self.assertTrue(allowed(deb, "libwebkit2gtk-4.1.so.0", False, set()))
        self.assertFalse(allowed(deb, "libavcodec.so.58", False, set()))
        self.assertFalse(allowed(deb, "libwebkit2gtk-4.1.so.0", True, set()))
        self.assertTrue(allowed(deb, "libwebkit2gtk-4.1.so.0", True, {"libwebkit2gtk-4.1.so.0"}))
        self.assertTrue(allowed("usr/lib/libgtk-3.so.0", "libX11.so.6", True, set()))

    def test_a_newer_glibc_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(check_linux, "GLIBC", (2, 0)):
            problems = check_linux.check(self.package(tmp, False), builder=[])
        self.assertTrue(problems)
        self.assertIn("needs glibc 2.", problems[0])
