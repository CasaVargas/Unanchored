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
from unittest import TestCase, skipUnless
import urllib.request

from tests.test_container import instructions
from tests.test_vendor_protocol import Fixture
from tools import local, vendor_protocol as vp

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
        assets = sorted(lock["assets"])
        self.assertEqual(len(assets), 2)
        self.assertTrue(any(a.endswith("-aarch64-apple-darwin-install_only_stripped.tar.gz")
                            for a in assets))
        self.assertTrue(any(a.endswith("-x86_64-apple-darwin-install_only_stripped.tar.gz")
                            for a in assets))
        for name in assets:
            self.assertTrue(name.startswith("astral-sh/python-build-standalone/"), name)
            self.assertIn("/cpython-3.12.", name)
        self.assertEqual(len(lock["exports"]), 3)
        repos = sorted(name.split("@")[0] for name in lock["exports"])
        self.assertEqual(repos, ["FFmpeg/FFmpeg", "eclipse-mosquitto/mosquitto", "openssl/openssl"])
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
        needles = {bytes(str(ROOT), "utf-8"), bytes(str(Path.home()), "utf-8")}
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
