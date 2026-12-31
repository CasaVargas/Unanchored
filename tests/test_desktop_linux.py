"""The Linux desktop runtime and tools. The checks on built files need
desktop/scripts/build_runtime_linux.py and build_tools_linux.py to have run.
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
from tools import preserve, timelapse

ON_LINUX = sys.platform == "linux"
PYTHON = ROOT / "desktop/build/runtime/python"
TOOLS = ROOT / "desktop/build/tools-linux"
# Ubuntu 22.04's C library, the oldest the app supports.
GLIBC = (2, 35)
SYSTEM = {"libc.so.6", "libm.so.6", "libpthread.so.0", "libdl.so.2", "libutil.so.1", "librt.so.1",
          "libgcc_s.so.1", "ld-linux-x86-64.so.2"}


def elf_files(root):
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as stream:
                if stream.read(4) == b"\x7fELF":
                    yield path


def readelf(option, path):
    return subprocess.run(["readelf", option, "-W", str(path)], capture_output=True, text=True,
                          check=True, env={**os.environ, "LC_ALL": "C"}).stdout


def loads(path):
    return set(re.findall(r"\(NEEDED\).*\[(.+)\]", readelf("-d", path)))


def newest_glibc(path):
    found = re.findall(r"GLIBC_(\d+)\.(\d+)", readelf("-V", path))
    return max(((int(a), int(b)) for a, b in found), default=(0, 0))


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
