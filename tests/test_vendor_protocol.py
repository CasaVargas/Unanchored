from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch
from tools import local, vendor_protocol as vp


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


LICENSE_TEXT = "GNU GENERAL PUBLIC LICENSE\nVersion 3\n"


class Fixture:
    extra = {"LICENSE": LICENSE_TEXT}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        repo = self.tmp / "repo"
        for name, text in {"cli/__init__.py": "", "libflagship/__init__.py": "",
                           "libflagship/pppp.py": "X = 1\n", "libflagship/ppppapi.py": "Y = 2\n",
                           "ssl/ankermake-mqtt.crt": "cert\n", **self.extra}.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text)
        git("-C", str(repo), "init", "-q")
        git("-C", str(repo), "add", "-A")
        git("-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
        self.sha = git("-C", str(repo), "rev-parse", "HEAD")
        self.snap = self.tmp / "snap"
        bundle = self.snap / "repos" / (local.REPO + ".bundle")
        bundle.parent.mkdir(parents=True)
        git("-C", str(repo), "bundle", "create", str(bundle), "--all")
        self.lock = {"sources": {local.REPO: self.sha}}
        self.out = self.tmp / "out/ankerctl"
        patcher = patch.object(vp.preserve, "verify")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(patch.stopall)


class Vendored(Fixture, TestCase):
    def built(self):
        vp.build(self.snap, self.out, self.lock)

    def test_build_writes_manifest_last_and_complete(self):
        self.built()
        lines = (self.out / vp.MANIFEST).read_text().splitlines()
        self.assertEqual(lines[0], f"# commit {self.sha}")
        names = [line.split("  ", 1)[1] for line in lines[1:]]
        self.assertEqual(names, sorted(names))
        self.assertEqual(len(names), 5)
        self.assertIn("ssl/ankermake-mqtt.crt", names)
        vp.verify(self.out, self.sha)

    def test_build_output_readable_by_all(self):
        self.built()
        if os.name != "nt":          # Windows has no POSIX modes
            self.assertEqual(self.out.stat().st_mode & 0o777, 0o755)

    def test_notices_output_readable_by_all(self):
        out = self.tmp / "notices"
        vp.notices(self.snap, out, self.lock)
        if os.name != "nt":          # Windows has no POSIX modes
            self.assertEqual(out.stat().st_mode & 0o777, 0o755)

    def test_build_refuses_existing_out(self):
        self.built()
        with self.assertRaises(local.LocalError):
            self.built()

    def test_verify_rejects_changed_byte(self):
        self.built()
        with (self.out / "libflagship/pppp.py").open("ab") as f:
            f.write(b" ")
        with self.assertRaises(local.LocalError):
            vp.verify(self.out, self.sha)

    def test_verify_rejects_extra_file(self):
        self.built()
        (self.out / "libflagship/extra.py").write_text("")
        with self.assertRaises(local.LocalError):
            vp.verify(self.out, self.sha)

    def test_verify_rejects_wrong_commit(self):
        self.built()
        with self.assertRaises(local.LocalError):
            vp.verify(self.out, "0" * 40)

    def test_verify_rejects_missing_manifest(self):
        self.built()
        (self.out / vp.MANIFEST).unlink()
        with self.assertRaises(local.LocalError):
            vp.verify(self.out, self.sha)

    def test_verify_rejects_planted_bytecode(self):
        self.built()
        cache = self.out / "libflagship/__pycache__"
        cache.mkdir()
        (cache / "pppp.cpython-314.pyc").write_bytes(b"x")
        with self.assertRaises(local.LocalError):
            vp.verify(self.out, self.sha)

    def test_verify_rejects_symlinked_folder(self):
        self.built()
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "__init__.py").write_text("X = 666\n")
        (self.out / "libflagship/pppp").symlink_to(elsewhere, target_is_directory=True)
        with self.assertRaises(local.LocalError):
            vp.verify(self.out, self.sha)

    def verify_cli(self):
        lock_root = self.tmp / "cliroot"
        lock_root.mkdir()
        (lock_root / "sources.lock.json").write_text('{"sources": {"%s": "%s"}}' % (local.REPO, self.sha))
        patch.object(vp.paths, "ROOT", lock_root).start()
        out = io.StringIO()
        with redirect_stdout(out):
            vp.main(["verify", "--folder", str(self.out)])
        return out.getvalue()

    def test_verify_cli_passes_good_folder(self):
        self.built()
        self.assertEqual(self.verify_cli(), f"Verified {self.out}\n")

    def test_verify_cli_fails_changed_byte(self):
        self.built()
        with (self.out / "libflagship/pppp.py").open("ab") as f:
            f.write(b" ")
        with self.assertRaises(SystemExit) as raised:
            self.verify_cli()
        self.assertTrue(str(raised.exception.code).startswith("Cannot verify: Protocol file changed"))

    def test_verify_cli_fails_missing_folder(self):
        with self.assertRaises(SystemExit) as raised:
            self.verify_cli()
        self.assertEqual(raised.exception.code, "Cannot verify: Protocol folder has no manifest.")

    def test_verify_cli_exit_code_nonzero(self):
        self.built()
        with (self.out / "libflagship/pppp.py").open("ab") as f:
            f.write(b" ")
        run = subprocess.run([sys.executable, "tools/vendor_protocol.py", "verify", "--folder", str(self.out)],
                             cwd=vp.paths.ROOT, capture_output=True, text=True,
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("Cannot verify:", run.stderr)

    def use(self):
        lock_root = self.tmp / "lockroot"
        lock_root.mkdir()
        (lock_root / "sources.lock.json").write_text('{"sources": {"%s": "%s"}}' % (local.REPO, self.sha))
        patch.object(local, "ROOT", lock_root).start()
        patch.dict(os.environ, {"UNANCHORED_PROTOCOL": str(self.out)}).start()
        patch.object(subprocess, "run", side_effect=AssertionError("git must not run")).start()

    def test_protocol_loads_vendored(self):
        self.built()
        self.use()
        with local.protocol() as (pppp, ppppapi):
            self.assertEqual(pppp.X, 1)
            self.assertEqual(ppppapi.Y, 2)
        self.assertEqual(list(self.out.rglob("__pycache__")), [])
        vp.verify(self.out, self.sha)

    def test_protocol_refuses_tampered_vendored(self):
        self.built()
        with (self.out / "libflagship/pppp.py").open("ab") as f:
            f.write(b" ")
        self.use()
        with self.assertRaises(local.LocalError), local.protocol():
            pass


    def test_notices_written(self):
        out = self.tmp / "notices"
        written = vp.notices(self.snap, out, self.lock)
        self.assertEqual([p.name for p in written], ["ankerctl-LICENSE.txt", "ankerctl-SOURCE.txt"])
        self.assertEqual((out / "ankerctl-LICENSE.txt").read_text(), LICENSE_TEXT)
        source = (out / "ankerctl-SOURCE.txt").read_text()
        self.assertIn(self.sha, source)
        self.assertIn(local.REPO, source)
        self.assertIn("This copy of ankerctl is GPL-3.0. Its source is at the commit above.", source)

    def test_notices_refuse_existing_out(self):
        out = self.tmp / "notices"
        out.mkdir()
        with self.assertRaises(local.LocalError):
            vp.notices(self.snap, out, self.lock)


class NoLicense(Fixture, TestCase):
    extra = {}

    def test_notices_need_license(self):
        out = self.tmp / "notices"
        with self.assertRaises(local.LocalError):
            vp.notices(self.snap, out, self.lock)
        self.assertFalse(out.exists())


class CopyingOnly(Fixture, TestCase):
    extra = {"COPYING": "copying text\n"}

    def test_notices_fall_back_to_copying(self):
        out = self.tmp / "notices"
        vp.notices(self.snap, out, self.lock)
        self.assertEqual((out / "ankerctl-LICENSE.txt").read_text(), "copying text\n")
