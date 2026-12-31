import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tools import paths


def env(**values):
    """Patch the environment. A value of None removes the variable."""
    patch = mock.patch.dict(os.environ, {k: v for k, v in values.items() if v is not None}, clear=False)
    removed = [k for k, v in values.items() if v is None]
    return patch, removed


class Paths(unittest.TestCase):
    def setenv(self, **values):
        patch, removed = env(**values)
        patch.start()
        self.addCleanup(patch.stop)
        for key in removed:
            saved = os.environ.pop(key, None)
            if saved is not None:
                self.addCleanup(os.environ.__setitem__, key, saved)

    def tmp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def test_data_dir_default(self):
        self.setenv(UNANCHORED_DATA=None)
        self.assertEqual(paths.data_dir(), paths.ROOT / "data")

    def test_data_dir_env(self):
        self.setenv(UNANCHORED_DATA="rel/dir")
        found = paths.data_dir()
        self.assertTrue(found.is_absolute())
        self.assertEqual(found.parts[-2:], ("rel", "dir"))

    def test_profile_follows_data(self):
        tmp = self.tmp()
        self.setenv(UNANCHORED_DATA=str(tmp))
        self.assertEqual(paths.ankerctl_profile(), tmp / "ankerctl/default.json")

    def test_profile_mac_default(self):
        self.setenv(UNANCHORED_DATA=None)
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual(paths.ankerctl_profile(),
                             Path.home() / "Library/Application Support/ankerctl/default.json")

    def test_broker_home_follows_data(self):
        tmp = self.tmp()
        self.setenv(UNANCHORED_DATA=str(tmp))
        self.assertEqual(paths.broker_home(), tmp / "mqtt")

    def test_tool_prefers_bundle(self):
        tmp = self.tmp()
        (tmp / "bin").mkdir()
        name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
        exe = tmp / "bin" / name
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
        self.setenv(UNANCHORED_BIN=str(tmp / "bin"))
        self.assertEqual(paths.tool("ffmpeg"), exe)

    def test_tool_missing(self):
        self.assertIsNone(paths.tool("definitely-not-a-tool-xyz"))

    def test_cura_requires_engine_and_definition(self):
        tmp = self.tmp()
        self.setenv(UNANCHORED_CURA=str(tmp))
        (tmp / paths.CURA_ENGINE).write_text("")
        self.assertIsNone(paths.cura())
        definition = tmp / "share/cura/resources/definitions/ankermake_m5.def.json"
        definition.parent.mkdir(parents=True)
        definition.write_text("{}")
        self.assertEqual(paths.cura(), tmp)

    def test_windows_cura_newest_version_first(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(paths.sys, "platform", "win32"), \
                mock.patch.dict(os.environ, {"ProgramFiles": folder}):
            os.environ.pop("UNANCHORED_CURA", None)
            self.assertIsNone(paths.cura())
            for name in ("UltiMaker Cura 5.9.1", "UltiMaker Cura 5.11.0", "UltiMaker Cura 6.0.0"):
                definition = Path(folder, name, paths.CURA_DEFINITION)
                definition.parent.mkdir(parents=True)
                definition.write_text("")
                if not name.endswith("6.0.0"):          # an incomplete install is passed over
                    Path(folder, name, paths.CURA_ENGINE).write_text("")
            self.assertEqual(paths.cura(), Path(folder, "UltiMaker Cura 5.11.0"))

    @unittest.skipIf(sys.platform == "win32", "Windows has no executable bit")
    def test_linux_cura_newest_executable_appimage(self):
        home = self.tmp()
        self.setenv(UNANCHORED_CURA=None)
        with mock.patch.object(paths.sys, "platform", "linux"), mock.patch.object(paths.Path, "home", lambda: home), \
                mock.patch.object(paths, "_platformdirs", lambda: None):
            def put(folder, name, head=b"\x7fELF\2\1\1\0AI\2", mode=0o755):
                file = home / folder / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(head)
                file.chmod(mode)
                return file

            def ours():                                 # the machine may hold a real one in /opt
                found = paths.cura()
                return found if found and home in found.parents else None

            put("Downloads", "UltiMaker-Cura-99.3.0-linux-X64.AppImage", mode=0o644)    # not made executable
            put("Downloads", "UltiMaker-Cura-99.2.0-linux-X64.AppImage", head=b"\x7fELF\2\1\1\0AI\1")   # too old a kind
            put("Downloads", "OrcaSlicer-99.9.0.AppImage")
            self.assertIsNone(ours())
            put("Downloads", "UltiMaker-Cura-99.9.1-linux-X64.AppImage")
            newest = put("Applications", "UltiMaker-Cura-99.11.0-linux-X64_0f3a.AppImage")
            self.assertEqual(ours(), newest)
            chosen = put("elsewhere", "cura.AppImage")
            self.setenv(UNANCHORED_CURA=str(chosen))
            self.assertEqual(ours(), chosen)

    def test_bundled_flag(self):
        self.setenv(UNANCHORED_BUNDLED="1")
        self.assertTrue(paths.bundled())
        self.setenv(UNANCHORED_BUNDLED=None)
        self.assertFalse(paths.bundled())


MODULES = {
    "console": "REPORTS", "control": "PRESETS", "homeassistant": "STORE", "macros": "STORE", "plan": "STORE",
    "history": "STORE", "live": ("PROFILE", "BROKER"), "settings": "LOG",
    "profile_edit": ("MINE", "BACKUPS", "EXPORTS"), "spools": ("STORE", "LOG"), "notify": "STORE",
    "timelapse": "FOLDER", "uploads": ("FOLDER", "KEY"), "broker": "HOME",
}


class Relocated(unittest.TestCase):
    def test_state_follows_data_dir(self):
        script = (
            "import importlib, json\n"
            f"table = {MODULES!r}\n"
            "out = {}\n"
            "for name, consts in table.items():\n"
            "    mod = importlib.import_module('tools.' + name)\n"
            "    for const in ((consts,) if isinstance(consts, str) else consts):\n"
            "        out[name + '.' + const] = str(getattr(mod, const))\n"
            "print(json.dumps(out))\n")
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, "-c", script], cwd=paths.ROOT, capture_output=True, text=True,
                                    env=dict(os.environ, UNANCHORED_DATA=tmp))
            self.assertEqual(result.returncode, 0, result.stderr)
            values = json.loads(result.stdout)
            self.assertEqual(len(values), 19)
            for key, value in values.items():
                self.assertTrue(value.startswith(str(Path(tmp).absolute())), (key, value))

    def session(self, bundled):
        from tools import printer_link
        calls = []
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(printer_link, "ROOT", Path(tmp)), \
                mock.patch.object(printer_link, "target", return_value=("192.168.1.5", "fp")), \
                mock.patch.dict(os.environ, {"UNANCHORED_BUNDLED": "1"} if bundled else {}), \
                mock.patch("subprocess.run") as run:
            if not bundled:
                os.environ.pop("UNANCHORED_BUNDLED", None)
            run.side_effect = lambda cmd, **kw: calls.append(cmd) or mock.Mock(returncode=0, stdout="")
            printer_link.run_session(object(), 1)
        return calls

    def test_session_uses_own_python_when_bundled(self):
        calls = self.session(True)
        self.assertEqual(calls[0][0], Path(sys.executable))

    def test_session_refuses_without_venv_in_dev(self):
        with self.assertRaises(ValueError) as caught:
            self.session(False)
        self.assertIn("docs/local.md", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
