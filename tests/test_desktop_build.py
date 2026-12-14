"""Desktop build inputs: the pinned lock and the staged core. No network, no printer."""
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
from unittest import TestCase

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
