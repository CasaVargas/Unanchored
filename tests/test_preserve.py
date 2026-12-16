import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import preserve as p


class Preservation(unittest.TestCase):
    def test_resume_seal_restore_and_reject_damage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "example"
            p.git("init", "-q", src)
            p.git("-C", src, "-c", "user.name=test", "-c", "user.email=test@localhost",
                  "commit", "-qm", "test", "--allow-empty")
            lock = {"sources": {"a/b": p.git("-C", src, "rev-parse", "HEAD")},
                    "assets": {"a/b/v1/file": p.hashlib.sha256(b"ok").hexdigest()}}
            spec = root / "lock"
            spec.write_text(json.dumps(lock))
            out = root / "snapshot"
            bundle = p.bundle_path(out, "a/b")
            bundle.parent.mkdir(parents=True)
            p.git("-C", src, "bundle", "create", bundle, "--all")
            asset = out / "releases/a/b/v1/file"
            asset.parent.mkdir(parents=True)
            asset.write_bytes(b"ok")
            with patch.object(p, "LOCK", spec), patch.object(p.urllib.request, "urlopen") as net:
                p.fetch(out, lock)
                p.fetch(out, lock)
                net.assert_not_called()
                asset.write_bytes(b"bad")
                with self.assertRaises(ValueError):
                    p.verify(out, lock)
                asset.write_bytes(b"ok")
                lock["sources"]["a/b"] = "0" * 40
                with self.assertRaises(ValueError):
                    p.verify(out, lock)

    def test_path_limited_export_is_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "snapshot"
            name = "o/r@" + "1" * 40
            tar = p.export_path(out, name)
            tar.parent.mkdir(parents=True)
            src = root / "LICENSE.txt"
            src.write_text("license")
            with p.tarfile.open(tar, "w") as archive:
                archive.add(src, arcname="LICENSE.txt")
            lock = {"sources": {}, "assets": {},
                    "exports": {name: {"paths": ["LICENSE.txt"], "sha256": p.digest(tar)}}}
            spec = root / "lock"
            spec.write_text(json.dumps(lock))
            with patch.object(p, "LOCK", spec):
                p.fetch(out, lock)
                p.verify(out, lock)
                lock["exports"][name]["paths"].append("resources/profiles/Anker")
                with self.assertRaises(ValueError):
                    p.verify(out, lock, sealing=True)

    def test_export_disables_background_git_and_tolerates_cleanup_race(self):
        """Lazy blob fetches may start auto gc. It must be off, and a busy .git must not fail."""
        calls = []

        def busy_rmtree(path, ignore_errors=False):
            if not ignore_errors:
                raise OSError(66, "Directory not empty", ".git")

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(p, "git", side_effect=lambda *a: calls.append(list(map(str, a)))), \
                patch.object(p.subprocess, "check_call", side_effect=lambda a: calls.append(a)), \
                patch.object(p.shutil, "rmtree", side_effect=busy_rmtree):
            out = p.export(Path(tmp), "o/r@" + "1" * 40, {"paths": ["."]})
        self.assertEqual(out, Path(tmp) / "export.tar")
        clone, check, archive = calls
        self.assertEqual(clone[:2], ["clone", "-q"])
        for off in ("gc.auto=0", "maintenance.auto=false"):
            self.assertIn(off, clone)
            self.assertEqual(clone[clone.index(off) - 1], "--config")
            self.assertIn(off, archive[:archive.index("archive")])
            self.assertEqual(archive[archive.index(off) - 1], "-c")
        self.assertIn("archive", archive)

    def test_whole_tree_export_needs_entries(self):
        """paths ["."] is the whole commit. git archive names entries without "./"."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            name = "o/r@" + "1" * 40
            tar = p.export_path(root, name)
            tar.parent.mkdir(parents=True)
            src = root / "COPYING"
            src.write_text("license")
            with p.tarfile.open(tar, "w") as archive:
                archive.add(src, arcname="COPYING")
            lock = {"sources": {}, "assets": {},
                    "exports": {name: {"paths": ["."], "sha256": p.digest(tar)}}}
            (root / p.LOCK.name).write_text(json.dumps(lock))
            p.verify(root, lock, sealing=True)
            with p.tarfile.open(tar, "w"):
                pass
            lock["exports"][name]["sha256"] = p.digest(tar)
            (root / p.LOCK.name).write_text(json.dumps(lock))
            with self.assertRaises(ValueError):
                p.verify(root, lock, sealing=True)

    def test_extras_lock_uses_its_own_snapshot_directory(self):
        calls = []
        original = p.LOCK
        try:
            with patch.object(p, "verify", lambda root, lock: calls.append((root, lock))), \
                    patch("sys.argv", ["preserve.py", "verify", "--lock",
                                       str(p.ROOT / "extras.lock.json")]):
                p.main()
            root, lock = calls[0]
            self.assertEqual(root, p.ROOT / "data/extras")
            self.assertEqual(p.LOCK.name, "extras.lock.json")
            self.assertIn("eufymake/eufyMake-Marlin-M5C", lock["sources"])
            self.assertFalse(set(lock["sources"]) & set(
                json.loads(original.read_text())["sources"]))
        finally:
            p.use_lock(original)

    def test_slicers_lock_pins_orca_release_and_matching_profiles(self):
        calls = []
        original = p.LOCK
        try:
            with patch.object(p, "verify", lambda root, lock: calls.append((root, lock))), \
                    patch("sys.argv", ["preserve.py", "verify", "--lock",
                                       str(p.ROOT / "slicers.lock.json")]):
                p.main()
            root, lock = calls[0]
            self.assertEqual(root, p.ROOT / "data/slicers")
            self.assertEqual(lock["sources"], {})
            tags = {name.rsplit("/", 2)[1] for name in lock["assets"]}
            self.assertEqual(tags, {"v2.5.3"})
            self.assertTrue(any(name.endswith(".dmg") for name in lock["assets"]))
            for value in lock["assets"].values():
                self.assertRegex(value, "^[0-9a-f]{64}$")
            (name, spec), = lock["exports"].items()
            self.assertTrue(name.startswith("OrcaSlicer/OrcaSlicer@"))
            self.assertIn("resources/profiles/Anker", spec["paths"])
            for other in ("sources.lock.json", "extras.lock.json"):
                self.assertFalse(set(lock["assets"]) & set(
                    json.loads((p.ROOT / other).read_text())["assets"]))
        finally:
            p.use_lock(original)
