import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import start_reference as ref
from tools.preserve import digest


class ReferenceTests(unittest.TestCase):
    def test_requires_isolation(self):
        with patch.object(sys, "argv", ["start_reference.py", "--printer", "0"]), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            ref.main()

    def test_verify_before_extract_and_lock_target(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "data/snapshot/releases" / ref.ASSET
            path.parent.mkdir(parents=True)
            path.write_bytes(b"fixture")
            lock = root / "lock"
            lock.write_text(json.dumps({"assets": {ref.ASSET: digest(path)}}))
            argv = ["start_reference.py", "--wan-blocked", "--printer", "1"]
            with patch.object(ref, "ROOT", root), patch.object(ref, "LOCK", lock), \
                    patch.object(sys, "argv", argv), patch.object(ref, "platform") as platform, \
                    patch.object(ref, "subprocess") as sub, contextlib.redirect_stderr(io.StringIO()):
                platform.system.return_value = "Darwin"
                platform.machine.return_value = "arm64"
                path.write_bytes(b"modified")
                with self.assertRaises(SystemExit):
                    ref.main()
                sub.run.assert_not_called()
                sub.call.assert_not_called()
                path.write_bytes(b"fixture")
                ref.main()
                self.assertEqual(sub.call.call_args.kwargs["env"]["PRINTER_INDEX"], "1")
                self.assertIn("127.0.0.1", sub.call.call_args.args[0])
