from contextlib import redirect_stderr
from io import StringIO
from unittest import TestCase
from unittest.mock import patch
from tools import local


class Selection(TestCase):
    def setUp(self):
        self.item = dict(model="V8111", ip_addr="192.168.1.50", p2p_duid="TESTABC-000123-ABCDE")
        self.config = {"printers": [self.item]}

    def test_private_override_does_not_change_config(self):
        self.assertEqual(local.select(self.config, 0, "10.0.0.1")[0], "10.0.0.1")
        self.assertEqual(self.item["ip_addr"], "192.168.1.50")

    def test_no_dns_or_external_addresses(self):
        for host in ("example.org", "8.8.8.8", "127.0.0.1", "224.0.0.1", "169.254.1.2", "::1"):
            with self.subTest(host=host), self.assertRaises((ValueError, local.LocalError)):
                local.select(self.config, 0, host)

    def test_unknown_target(self):
        for index in (-1, 1):
            with self.assertRaises(local.LocalError):
                local.select(self.config, index)
        self.item["model"] = "V8110"
        with self.assertRaises(local.LocalError):
            local.select(self.config, 0)

    def test_ambiguous_identity(self):
        self.item["p2p_duid"] += "F"
        with self.assertRaises(local.LocalError):
            local.select(self.config, 0)

    def test_upload_requires_intent_before_network(self):
        with patch("sys.argv", ["local.py", "upload", "--printer", "0", "--file", "x.gcode"]), \
                patch.object(local, "protocol") as transport, redirect_stderr(StringIO()), \
                self.assertRaises(SystemExit):
            local.main()
        transport.assert_not_called()


class CameraKey(TestCase):
    def test_missing_camera_key_names_the_cause(self):
        for printer in ({}, {"p2p_key": ""}):
            with self.assertRaises(local.LocalError) as caught:
                local.camera(None, None, {"user_id": "u"}, printer)
            self.assertEqual(str(caught.exception), local.NO_CAMERA_KEY)
        self.assertIn("camera key", local.NO_CAMERA_KEY)
