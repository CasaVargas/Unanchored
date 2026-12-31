"""Desktop build inputs: the pinned lock and the staged core. No network, no printer."""
import hashlib
import importlib.util
import json
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile
from unittest import TestCase, mock, skipIf, skipUnless
import urllib.request

from tests.test_container import instructions
from tests.test_vendor_protocol import Fixture
from tools import local, timelapse, vendor_protocol as vp

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "desktop.lock.json"
# sources.lock.json at main's merge base. It must never change.
SOURCES_LOCK_SHA256 = "d77db3723f5775593584273dce0a868a6ec059cc1b33768a6afad97013c50ec6"


def load_stage_core():
    spec = importlib.util.spec_from_file_location(
        "stage_core", ROOT / "desktop/scripts/stage_core.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"desktop/scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def requirement_lines(path):
    """Logical requirement lines: continuations joined, comments and blanks dropped."""
    text = path.read_text().replace("\\\n", " ")
    lines = (re.sub(r"(^|\s)#.*", "", line).strip() for line in text.splitlines())
    return [line for line in lines if line]


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def workflow_pins(path=ROOT / "requirements-workflow.txt"):
    pins = {}
    for line in requirement_lines(path):
        if line.startswith("-r "):
            pins.update(workflow_pins(path.parent / line[3:].strip()))
            continue
        name, version = line.split("==")
        pins[canonical(name)] = version.strip()
    return pins


def tracked(path):
    out = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "--", path], text=True)
    return out.split()


def image_core_files():
    """Repo files the server image COPYs, minus requirements and generated bundle/ paths."""
    files = set()
    for word, rest in instructions():
        if word != "COPY":
            continue
        for source in rest.split()[:-1]:
            if source.startswith("bundle/") or re.fullmatch(r"requirements.*\.txt", source):
                continue
            files.update(tracked(source) if source.endswith("/") else [source])
    return files


class Lock(TestCase):
    def test_lock_schema(self):
        lock = json.loads(LOCK.read_text())
        self.assertEqual(lock["sources"], {})
        python = "astral-sh/python-build-standalone/"
        assets = sorted(a for a in lock["assets"] if a.startswith(python))
        self.assertEqual(len(assets), 4)
        self.assertTrue(any(a.endswith("-aarch64-apple-darwin-install_only_stripped.tar.gz")
                            for a in assets))
        self.assertTrue(any(a.endswith("-x86_64-apple-darwin-install_only_stripped.tar.gz")
                            for a in assets))
        self.assertTrue(any(a.endswith("-x86_64-pc-windows-msvc-install_only_stripped.tar.gz")
                            for a in assets))
        self.assertTrue(any(a.endswith("-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz")
                            for a in assets))
        for name in assets:
            self.assertIn("/cpython-3.12.", name)
        # What packs the Linux AppImage. A release named "continuous" changes its files.
        others = sorted(a.rsplit("/", 1)[1] for a in lock["assets"] if not a.startswith(python))
        self.assertEqual(others, ["AppRun-x86_64", "fuse-3.15.0.tar.xz", "linuxdeploy-plugin-appimage-x86_64.AppImage",
                                  "linuxdeploy-x86_64.AppImage", "runtime-x86_64"])
        self.assertNotIn("/continuous/", " ".join(lock["assets"]))
        self.assertEqual(len(lock["exports"]), 5)
        repos = sorted(name.split("@")[0] for name in lock["exports"])
        self.assertEqual(repos, ["AppImage/type2-runtime", "FFmpeg/FFmpeg", "eclipse-mosquitto/mosquitto",
                                 "openssl/openssl", "webmproject/libvpx"])
        hashes = list(lock["assets"].values())
        for name, spec in lock["exports"].items():
            self.assertEqual(spec["paths"], ["."])
            self.assertRegex(name.split("@")[1], r"^[0-9a-f]{40}$")
            hashes.append(spec["sha256"])
        for value in hashes:
            self.assertRegex(value, r"^[0-9a-f]{64}$")

    def test_sources_lock_untouched(self):
        actual = hashlib.sha256((ROOT / "sources.lock.json").read_bytes()).hexdigest()
        self.assertEqual(actual, SOURCES_LOCK_SHA256)


class CoreFiles(TestCase):
    def test_core_files_match_image(self):
        stage_core = load_stage_core()
        self.assertIsInstance(stage_core.CORE_FILES, tuple)
        self.assertEqual(set(stage_core.CORE_FILES), image_core_files())
        self.assertEqual(len(stage_core.CORE_FILES), len(set(stage_core.CORE_FILES)))


class Stage(Fixture, TestCase):
    def setUp(self):
        super().setUp()
        self.stage_core = load_stage_core()
        self.dest = self.tmp / "stage"

    def test_stage_core_tree(self):
        self.stage_core.stage(self.snap, self.dest, self.lock)
        core = self.dest / "core"
        for name in self.stage_core.CORE_FILES:
            self.assertTrue((core / name).is_file(), name)
            self.assertEqual((core / name).read_bytes(), (ROOT / name).read_bytes(), name)
        vp.verify(core / "bundle/ankerctl", self.sha)
        self.assertTrue((core / "licenses/ankerctl-LICENSE.txt").is_file())
        self.assertTrue((core / "licenses/ankerctl-SOURCE.txt").is_file())
        self.assertEqual(list(self.dest.rglob("__pycache__")), [])
        self.assertEqual(list(self.dest.rglob("*.pyc")), [])

    def test_stage_refuses_existing_out(self):
        self.dest.mkdir()
        with self.assertRaises(local.LocalError):
            self.stage_core.stage(self.snap, self.dest, self.lock)
        self.assertEqual(list(self.dest.iterdir()), [])


ON_MAC = sys.platform == "darwin"
RUNTIME = ROOT / "desktop/build/runtime"
SNAPSHOT = ROOT / "data/snapshot"
# The openssl/openssl export pinned in desktop.lock.json.
SEALED_OPENSSL = "OpenSSL 3.5.10"


def archs(path):
    return set(subprocess.check_output(["lipo", "-archs", str(path)], text=True).split())


@skipUnless(ON_MAC, "needs lipo and cc")
class Merge(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.universal = load_script("universal")
        self.arm, self.intel, self.out = self.tmp / "arm", self.tmp / "intel", self.tmp / "out"
        for tree in (self.arm, self.intel):
            (tree / "lib").mkdir(parents=True)
            (tree / "lib/note.txt").write_text("same\n")

    def build_fat(self):
        source = self.tmp / "hello.c"
        source.write_text("int main(void) { return 0; }\n")
        fat = self.tmp / "hello"
        subprocess.check_call(["cc", "-arch", "arm64", "-arch", "x86_64",
                               "-mmacosx-version-min=12.0", "-o", str(fat), str(source)])
        return fat

    def test_merge_lipos_thin_slices(self):
        fat = self.build_fat()
        for tree, arch in ((self.arm, "arm64"), (self.intel, "x86_64")):
            (tree / "bin").mkdir()
            subprocess.check_call(["lipo", str(fat), "-thin", arch, "-output", str(tree / "bin/hello")])
            os.symlink("hello", tree / "bin/hi")
        self.assertEqual(archs(self.arm / "bin/hello"), {"arm64"})
        self.universal.merge(self.arm, self.intel, self.out)
        self.assertEqual(archs(self.out / "bin/hello"), {"arm64", "x86_64"})
        self.assertTrue(os.access(self.out / "bin/hello", os.X_OK))
        self.assertEqual(os.readlink(self.out / "bin/hi"), "hello")
        self.assertEqual((self.out / "lib/note.txt").read_text(), "same\n")

    def test_merge_rejects_identical_thin_slice(self):
        fat = self.build_fat()
        for tree in (self.arm, self.intel):
            (tree / "bin").mkdir()
            subprocess.check_call(["lipo", str(fat), "-thin", "arm64", "-output", str(tree / "bin/hello")])
        with self.assertRaisesRegex(ValueError, "Not universal: bin/hello"):
            self.universal.merge(self.arm, self.intel, self.out)

    def test_merge_keeps_identical_fat_file(self):
        fat = self.build_fat()
        for tree in (self.arm, self.intel):
            (tree / "bin").mkdir()
            shutil.copy2(fat, tree / "bin/hello")
        self.universal.merge(self.arm, self.intel, self.out)
        self.assertEqual((self.out / "bin/hello").read_bytes(), fat.read_bytes())

    def test_merge_rejects_one_sided_file(self):
        (self.arm / "lib/extra.txt").write_text("x")
        with self.assertRaisesRegex(ValueError, "Only in one architecture: lib/extra.txt"):
            self.universal.merge(self.arm, self.intel, self.out)

    def test_merge_rejects_differing_text(self):
        (self.intel / "lib/note.txt").write_text("other\n")
        with self.assertRaisesRegex(ValueError, "Differs between architectures: lib/note.txt"):
            self.universal.merge(self.arm, self.intel, self.out)

    def test_merge_rejects_escaping_symlink(self):
        for tree in (self.arm, self.intel):
            os.symlink("../../outside", tree / "lib/link")
        with self.assertRaisesRegex(ValueError, "lib/link"):
            self.universal.merge(self.arm, self.intel, self.out)


class Requirements(TestCase):
    def test_requirements_cover_workflow(self):
        lines = requirement_lines(ROOT / "desktop/requirements-macos.txt")
        mac = {}
        for line in lines:
            self.assertRegex(line, r"--hash=sha256:[0-9a-f]{64}", line)
            name, rest = line.split("==", 1)
            mac[canonical(name)] = rest.split()[0]
        pins = workflow_pins()
        self.assertGreater(len(pins), 10)
        for name, version in pins.items():
            self.assertEqual(mac.get(name), version, name)

    def test_build_requirements_hashed(self):
        def hashes(path):
            found = {}
            for line in requirement_lines(path):
                name, rest = line.split("==", 1)
                found[canonical(name)] = set(re.findall(r"--hash=sha256:([0-9a-f]{64})", rest))
                self.assertTrue(found[canonical(name)], line)
            return found
        build = hashes(ROOT / "desktop/requirements-macos-build.txt")
        mac = hashes(ROOT / "desktop/requirements-macos.txt")
        self.assertLessEqual({"setuptools", "maturin", "cffi", "pycparser"}, set(build))
        for name in ("cffi", "pycparser"):
            self.assertEqual(build[name], mac[name], name)
        # Only the sdist: both slices build it against the sealed OpenSSL.
        self.assertEqual(len(mac["cryptography"]), 1)


@skipUnless(ON_MAC, "the runtime is macOS only")
@skipUnless(RUNTIME.is_dir(), "build it with desktop/scripts/build_runtime.py")
@skipUnless((SNAPSHOT / "SHA256SUMS").is_file(), "needs a sealed data/snapshot")
class Runtime(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.app = self.tmp / "app"
        self.data = self.tmp / "data"
        self.data.mkdir()
        load_stage_core().stage(SNAPSHOT, self.app)
        shutil.copytree(RUNTIME / "python", self.app / "python", symlinks=True)
        subprocess.check_call(["chmod", "-R", "a-w", str(self.app)])

    def tearDown(self):
        subprocess.call(["chmod", "-R", "u+w", str(self.app)])
        shutil.rmtree(self.tmp)

    def test_runtime_runs_read_only(self):
        proc = subprocess.Popen(
            [str(self.app / "python/bin/python3"), "-B", "-E", "-s", "core/tools/serve.py",
             "--port", "0", "--data", str(self.data)],
            cwd=self.app, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env={"UNANCHORED_BUNDLED": "1", "PATH": "/usr/bin:/bin", "HOME": str(self.data)})
        try:
            ready = json.loads(proc.stdout.readline())
            self.assertIs(ready["ready"], True)
            url = f"http://127.0.0.1:{ready['port']}/health"
            with urllib.request.urlopen(url, timeout=10) as answer:
                self.assertIs(json.loads(answer.read())["protocol"], True)
        finally:
            proc.terminate()
            try:
                proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
        self.assertEqual(list(self.app.rglob("__pycache__")), [])
        self.assertEqual(list(self.app.rglob("*.pyc")), [])


@skipUnless(ON_MAC, "the runtime is macOS only")
@skipUnless(RUNTIME.is_dir(), "build it with desktop/scripts/build_runtime.py")
class RuntimeTree(TestCase):
    def test_no_build_paths(self):
        # The bundle check's rule: on CI, upstream wheels name /Users/runner.
        needles = load_script("check_bundle").builder_paths()
        found = []
        for path in RUNTIME.rglob("*"):
            if path.is_file() and not path.is_symlink():
                data = path.read_bytes()
                found += [f"{path.relative_to(RUNTIME)}" for n in needles if n in data]
        self.assertEqual(found, [])

    def test_slices_share_sealed_openssl(self):
        code = ("from cryptography.hazmat.backends.openssl import backend; "
                "print(backend.openssl_version_text())")
        versions = set()
        for arch in ("arm64", "x86_64"):
            out = subprocess.run(["arch", f"-{arch}", str(RUNTIME / "python/bin/python3"),
                                  "-B", "-E", "-s", "-c", code],
                                 capture_output=True, text=True, check=True)
            self.assertEqual(out.stderr, "")
            versions.add(out.stdout.strip())
        self.assertEqual(len(versions), 1, versions)
        self.assertTrue(versions.pop().startswith(SEALED_OPENSSL + " "))


TOOLS = ROOT / "desktop/build/tools"
TOOL_NAMES = ("mosquitto", "ffmpeg")
# Load commands the app bundle may carry: the system, or inside the bundle.
ALLOWED_LOADS = ("/usr/lib/", "/System/", "@rpath/", "@loader_path/", "@executable_path/")


class ToolsBuilder(TestCase):
    def setUp(self):
        self.build_tools = load_script("build_tools")

    def test_ffmpeg_configure_lgpl(self):
        flags = self.build_tools.FFMPEG_CONFIGURE
        for banned in ("--enable-gpl", "--enable-nonfree", "--enable-version3"):
            self.assertNotIn(banned, flags)
        for wanted in ("--disable-autodetect", "--disable-doc", "--disable-ffplay",
                       "--disable-ffprobe", "--enable-videotoolbox"):
            self.assertIn(wanted, flags)

    def test_refuses_unsealed_lock_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tools"
            with self.assertRaises((ValueError, OSError)):
                self.build_tools.build(Path(tmp) / "empty", out)
            self.assertFalse(out.exists())


def broker_python():
    """An interpreter that can run the broker's real handshake test."""
    for python in (sys.executable, RUNTIME / "python/bin/python3"):
        if Path(python).is_file() and subprocess.run(
                [str(python), "-B", "-s", "-c", "import cryptography"],
                capture_output=True).returncode == 0:
            return str(python)
    return None


@skipUnless(ON_MAC, "the tools are macOS only")
@skipUnless(TOOLS.is_dir(), "build them with desktop/scripts/build_tools.py")
class Tools(TestCase):
    def test_tools_universal(self):
        for name in TOOL_NAMES:
            self.assertEqual(archs(TOOLS / "bin" / name), {"arm64", "x86_64"}, name)

    def test_tools_minos(self):
        for name in TOOL_NAMES:
            for arch in ("arm64", "x86_64"):
                out = subprocess.check_output(
                    ["vtool", "-arch", arch, "-show-build", str(TOOLS / "bin" / name)], text=True)
                minos = re.search(r"minos (\d+)\.(\d+)", out)
                self.assertIsNotNone(minos, out)
                self.assertLessEqual((int(minos[1]), int(minos[2])), (12, 0), f"{name} {arch}")

    def test_tools_load_only_system_libraries(self):
        for name in TOOL_NAMES:
            for arch in ("arm64", "x86_64"):
                out = subprocess.check_output(
                    ["otool", "-arch", arch, "-L", str(TOOLS / "bin" / name)], text=True)
                for line in out.splitlines()[1:]:
                    self.assertTrue(line.strip().startswith(ALLOWED_LOADS), f"{name} {arch}: {line}")
                rpaths = subprocess.check_output(
                    ["otool", "-arch", arch, "-l", str(TOOLS / "bin" / name)], text=True)
                self.assertNotIn("LC_RPATH", rpaths, name)

    def test_ffmpeg_lgpl(self):
        out = subprocess.run([str(TOOLS / "bin/ffmpeg"), "-hide_banner", "-version"],
                             capture_output=True, text=True, check=True).stdout
        # The pinned release and commit, not the enclosing checkout's.
        self.assertRegex(out, r"^ffmpeg version \d+\.\d+(\.\d+)?-[0-9a-f]{7} ")
        configuration = next(line for line in out.splitlines() if line.startswith("configuration:"))
        self.assertNotIn("--enable-gpl", configuration)
        self.assertNotIn("--enable-nonfree", configuration)
        self.assertIn("--disable-autodetect", configuration)
        protocols = subprocess.run([str(TOOLS / "bin/ffmpeg"), "-hide_banner", "-protocols"],
                                   capture_output=True, text=True, check=True).stdout.split()
        self.assertNotIn("tls", protocols)
        self.assertNotIn("https", protocols)

    def test_ffmpeg_camera_pipeline(self):
        # The live view's chain (tools/live.py): H.264 in, scale, MJPEG out.
        names = {}
        for kind in ("decoders", "encoders", "filters"):
            names[kind] = subprocess.run([str(TOOLS / "bin/ffmpeg"), "-hide_banner", f"-{kind}"],
                                         capture_output=True, text=True, check=True).stdout.split()
        self.assertIn("h264", names["decoders"])
        self.assertIn("mjpeg", names["encoders"])
        self.assertIn("scale", names["filters"])

    @skipIf(os.environ.get("UNANCHORED_NO_HW_ENCODER") == "1",
            "CI sets this: hosted macOS runners have no hardware H.264 encoder")
    def test_ffmpeg_videotoolbox_encodes(self):
        """The timelapse render's encoder in the app (tools/timelapse.py), on both slices."""
        ffmpeg = str(TOOLS / "bin/ffmpeg")
        encoders = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True,
                                  text=True, check=True).stdout.split()
        self.assertIn("h264_videotoolbox", encoders)
        self.assertEqual(timelapse.encoder(ffmpeg), "h264_videotoolbox")
        with tempfile.TemporaryDirectory() as tmp:
            frames = Path(tmp)
            subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                            "testsrc=size=321x241:rate=2", "-frames:v", "2", "-start_number", "1",
                            f"{tmp}/frame-%05d.jpg"], check=True, timeout=60)
            lapse = timelapse.Timelapse(frames / "unused", lambda: None)
            # The render's own command: odd-size padding, -b:v, -allow_sw, +faststart.
            command = lapse.command(frames, 2, ffmpeg, "h264_videotoolbox")
            self.assertIn("-allow_sw", command)
            clip = frames / "render.part.mp4"
            for arch in ("arm64", "x86_64"):
                clip.unlink(missing_ok=True)
                subprocess.run(["arch", f"-{arch}", *command], check=True, timeout=120)
                self.assertGreater(clip.stat().st_size, 0, arch)
                self.assertEqual(clip.read_bytes()[4:8], b"ftyp", arch)

    def test_mosquitto_runs(self):
        out = subprocess.run([str(TOOLS / "bin/mosquitto"), "-h"], capture_output=True, text=True)
        self.assertIn("mosquitto version 2.0.", out.stdout + out.stderr)

    def test_broker_with_built_mosquitto(self):
        python = broker_python()
        if not python:
            self.skipTest("needs a Python with cryptography for the real handshake")
        bin_dir = str(TOOLS / "bin")
        # The broker tests' fake mosquitto runs this Python without -B; the
        # variable keeps it from writing __pycache__ into the built runtime.
        env = {"PATH": os.pathsep.join([bin_dir, "/usr/bin", "/bin"]), "UNANCHORED_BIN": bin_dir,
               "HOME": os.environ.get("HOME", "/tmp"), "PYTHONDONTWRITEBYTECODE": "1"}
        out = subprocess.run([python, "-B", "-s", "-m", "unittest", "-v", "tests.test_broker"],
                             cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr[-3000:])
        self.assertRegex(out.stderr, r"test_real_mosquitto_handshake .*\.\.\. ok")

    def test_tool_licenses_present(self):
        licenses = TOOLS / "licenses"
        for name in ("mosquitto-LICENSE.txt", "mosquitto-epl-v20", "mosquitto-edl-v10",
                     "openssl-LICENSE.txt", "ffmpeg-COPYING.LGPLv2.1"):
            self.assertGreater((licenses / name).stat().st_size, 0, name)
        for name, repo in (("ffmpeg", "FFmpeg/FFmpeg"), ("mosquitto", "eclipse-mosquitto/mosquitto")):
            text = (licenses / f"{name}-SOURCE.txt").read_text()
            self.assertIn(f"https://github.com/{repo}", text)
            self.assertRegex(text, r"\b[0-9a-f]{40}\b")
            self.assertIn("onfigure", text)
        self.assertIn("VERSION", (licenses / "ffmpeg-SOURCE.txt").read_text())

    def test_no_build_paths(self):
        # The bundle check's rule: on CI, upstream wheels name /Users/runner.
        needles = load_script("check_bundle").builder_paths()
        found = []
        for path in TOOLS.rglob("*"):
            if path.is_file() and not path.is_symlink():
                data = path.read_bytes()
                found += [f"{path.relative_to(TOOLS)}" for n in needles if n in data]
        self.assertEqual(found, [])


@skipUnless(ON_MAC, "needs lipo, otool, vtool and cc")
class Bundle(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.check_bundle = load_script("check_bundle")
        self.app = self.tmp / "Unanchored.app"
        (self.app / "Contents/MacOS").mkdir(parents=True)
        (self.app / "Contents/Resources/licenses/wheels").mkdir(parents=True)
        self.fat = self.compile("hello", "int main(void) { return 0; }\n")
        shutil.copy(self.fat, self.app / "Contents/MacOS/Unanchored")
        for name in self.check_bundle.REQUIRED_LICENCES:
            (self.app / "Contents/Resources/licenses" / name).write_text("licence\n")
        (self.app / "Contents/Resources/licenses/wheels/flask.txt").write_text("BSD\n")
        self.write_plist()

    def compile(self, name, source, *extra, arch=("arm64", "x86_64")):
        c = self.tmp / f"{name}.c"
        c.write_text(source)
        out = self.tmp / name
        flags = [flag for a in arch for flag in ("-arch", a)]
        subprocess.check_call(["cc", *flags, "-mmacosx-version-min=12.0",
                               "-o", str(out), str(c), *extra])
        return out

    def write_plist(self, **changes):
        import plistlib
        plist = {"LSMinimumSystemVersion": "12.0",
                 "NSLocalNetworkUsageDescription": "Unanchored talks to your printer."}
        plist.update(changes)
        plist = {k: v for k, v in plist.items() if v is not None}
        (self.app / "Contents/Info.plist").write_bytes(plistlib.dumps(plist))

    def problems(self):
        return self.check_bundle.check(self.app)

    def assertFlagged(self, rel, word):
        found = [p for p in self.problems() if rel in p and word in p]
        self.assertTrue(found, self.problems())

    def test_good_bundle_passes(self):
        self.assertEqual(self.problems(), [])

    def test_flags_thin_binary(self):
        thin = self.app / "Contents/Resources/thin"
        subprocess.check_call(["lipo", str(self.fat), "-thin", "arm64", "-output", str(thin)])
        self.assertFlagged("Contents/Resources/thin", "needs arm64 and x86_64, has arm64")

    def test_flags_high_minos(self):
        high = self.app / "Contents/Resources/high"
        subprocess.check_call(["vtool", "-set-build-version", "macos", "27.0", "27.0",
                               "-replace", "-output", str(high), str(self.fat)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertFlagged("Contents/Resources/high", "27.0")

    def test_flags_homebrew_load(self):
        lib = self.tmp / "libfake.dylib"
        c = self.tmp / "fake.c"
        c.write_text("int fake(void) { return 1; }\n")
        subprocess.check_call(["cc", "-arch", "arm64", "-arch", "x86_64", "-dynamiclib",
                               "-mmacosx-version-min=12.0", "-install_name", "/opt/homebrew/lib/libfake.dylib",
                               "-o", str(lib), str(c)])
        linked = self.compile("linked", "int fake(void);\nint main(void) { return fake(); }\n", str(lib))
        shutil.copy(linked, self.app / "Contents/Resources/linked")
        self.assertFlagged("Contents/Resources/linked", "/opt/homebrew/lib/libfake.dylib")

    def test_flags_patch_minos(self):
        patch = self.app / "Contents/Resources/patch"
        subprocess.check_call(["vtool", "-set-build-version", "macos", "12.0.1", "12.0.1",
                               "-replace", "-output", str(patch), str(self.fat)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertFlagged("Contents/Resources/patch", "12.0.1")

    def test_flags_no_minos(self):
        bare = self.app / "Contents/Resources/bare"
        subprocess.check_call(["vtool", "-remove-build-version", "macos",
                               "-replace", "-output", str(bare), str(self.fat)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertFlagged("Contents/Resources/bare", "no minimum macOS version")

    def test_flags_otool_failure(self):
        from unittest import mock
        real = subprocess.run

        def run(argv, *args, **kwargs):
            if argv[0] == "otool":
                return subprocess.CompletedProcess(argv, 1, "", "boom")
            return real(argv, *args, **kwargs)
        with mock.patch.object(self.check_bundle.subprocess, "run", side_effect=run):
            self.assertFlagged("Contents/MacOS/Unanchored", "otool failed")

    def test_flags_missing_otool(self):
        from unittest import mock
        real = subprocess.run

        def run(argv, *args, **kwargs):
            if argv[0] == "otool":
                raise FileNotFoundError("otool")
            return real(argv, *args, **kwargs)
        with mock.patch.object(self.check_bundle.subprocess, "run", side_effect=run):
            self.assertFlagged("Contents/MacOS/Unanchored", "otool failed")

    def test_flags_dotdot_load(self):
        lib = self.tmp / "libdots.dylib"
        c = self.tmp / "dots.c"
        c.write_text("int fake(void) { return 1; }\n")
        subprocess.check_call(["cc", "-arch", "arm64", "-arch", "x86_64", "-dynamiclib",
                               "-mmacosx-version-min=12.0", "-install_name", "@rpath/../../opt/libdots.dylib",
                               "-o", str(lib), str(c)])
        linked = self.compile("dotted", "int fake(void);\nint main(void) { return fake(); }\n", str(lib))
        shutil.copy(linked, self.app / "Contents/Resources/dotted")
        self.assertFlagged("Contents/Resources/dotted", "libdots.dylib")

    def test_flags_pycache(self):
        cache = self.app / "Contents/Resources/lib/__pycache__"
        cache.mkdir(parents=True)
        (cache / "x.cpython-312.pyc").write_bytes(b"\0")
        (self.app / "Contents/Resources/lib/y.pyo").write_bytes(b"\0")
        self.assertFlagged("__pycache__", "bytecode")
        self.assertFlagged("x.cpython-312.pyc", "bytecode")
        self.assertFlagged("y.pyo", "bytecode")

    def test_flags_missing_licence(self):
        (self.app / "Contents/Resources/licenses/ffmpeg-SOURCE.txt").unlink()
        shutil.rmtree(self.app / "Contents/Resources/licenses/wheels")
        self.assertFlagged("licenses/ffmpeg-SOURCE.txt", "missing")
        self.assertFlagged("licenses/wheels", "missing")

    def test_flags_empty_licence(self):
        (self.app / "Contents/Resources/licenses/python-LICENSE.txt").write_text("")
        self.assertFlagged("licenses/python-LICENSE.txt", "empty")

    def test_flags_plist(self):
        self.write_plist(LSMinimumSystemVersion="13.0", NSLocalNetworkUsageDescription=" ")
        self.assertFlagged("Info.plist", "LSMinimumSystemVersion")
        self.assertFlagged("Info.plist", "NSLocalNetworkUsageDescription")
        (self.app / "Contents/Info.plist").unlink()
        self.assertFlagged("Info.plist", "missing")

    def test_ci_home_is_not_a_builder_path(self):
        # On GitHub Actions HOME is /Users/runner, the same home every upstream
        # wheel was built in, so prebuilt wheels name it. Only our own paths count there.
        builder_paths = self.check_bundle.builder_paths
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "HOME": "/Users/runner"}), \
                mock.patch.object(Path, "home", return_value=Path("/Users/runner")):
            needles = builder_paths()
        self.assertNotIn(b"/Users/runner", needles)
        for path in (str(ROOT), "/Users/runner/.cargo", "/Users/runner/.rustup",
                     "/Users/runner/Library/Caches"):
            self.assertIn(path.encode(), needles)
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": ""}):
            self.assertIn(str(Path.home()).encode(), builder_paths())

    def test_flags_builder_paths(self):
        home = str(Path.home())
        (self.app / "Contents/Resources/leak.txt").write_text(f"built in {home}/.cargo/x\n")
        (self.app / "Contents/Resources/repo.txt").write_text(f"at {ROOT}\n")
        self.assertFlagged("Contents/Resources/leak.txt", "path")
        self.assertFlagged("Contents/Resources/repo.txt", "path")
