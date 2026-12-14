import os
from pathlib import Path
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
        (tmp / "CuraEngine").write_text("")
        self.assertIsNone(paths.cura())
        definition = tmp / "share/cura/resources/definitions/ankermake_m5.def.json"
        definition.parent.mkdir(parents=True)
        definition.write_text("{}")
        self.assertEqual(paths.cura(), tmp)

    def test_bundled_flag(self):
        self.setenv(UNANCHORED_BUNDLED="1")
        self.assertTrue(paths.bundled())
        self.setenv(UNANCHORED_BUNDLED=None)
        self.assertFalse(paths.bundled())


if __name__ == "__main__":
    unittest.main()
