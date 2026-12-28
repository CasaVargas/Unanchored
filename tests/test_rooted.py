import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tools import rooted

REPLY = (Path(__file__).parent / "fixtures/m5-m503-reply.txt").read_text()
IDLE = {"print_state": "ended", "nozzle_target_c": 0.0, "bed_target_c": 0.0}


class Parse(unittest.TestCase):
    def test_settings_mesh_position_and_temperatures(self):
        parsed = rooted.parse(REPLY)
        self.assertEqual(len(parsed["mesh"]), 7)
        self.assertTrue(all(len(row) == 7 for row in parsed["mesh"]))
        self.assertEqual(parsed["mesh"][0][0], 0.105)          # I0 J0
        self.assertEqual(parsed["mesh"][0][6], 0.4525)         # I6 J0
        self.assertEqual(parsed["mesh"][6][6], 0.27)           # I6 J6
        self.assertEqual(parsed["position"], {"X": 117.0, "Y": 117.0, "Z": 2.0, "E": 0.0})
        self.assertEqual(parsed["temps"]["nozzle_target_c"], 0.0)
        self.assertEqual(parsed["anker"], {"z1": 0.22, "z2": 0.0})
        self.assertNotIn("G29", parsed["settings"])

    def test_summary(self):
        s = rooted.summary(rooted.parse(REPLY))
        self.assertEqual(s["probe_z"], 0.16)
        self.assertEqual(s["advance_k"], 0.05)
        self.assertEqual((s["max_speed_x"], s["max_accel_y"], s["accel_print"]), (250.0, 2500.0, 2500.0))
        self.assertEqual(s["pid_nozzle"], [22.89, 1.85, 70.73])
        self.assertEqual((s["current_x"], s["current_y"], s["current_e"]), (800.0, 1600.0, 1200.0))
        self.assertEqual(s["steps_e"], 1312.0)

    def test_words_stop_at_comment(self):
        self.assertEqual(rooted.words("M710 S255 I0 A1 D60 ; (100% 0%)"), {"S": 255.0, "I": 0.0, "A": 1.0, "D": 60.0})


class Guard(unittest.TestCase):
    def test_idle_and_cold_only(self):
        self.assertIsNone(rooted.check(IDLE))
        self.assertIn("printing", rooted.check({**IDLE, "print_state": "printing"}))
        self.assertIn("paused", rooted.check({**IDLE, "print_state": "paused"}))
        self.assertIn("not reported", rooted.check({}))
        self.assertIn("Bed heater is on", rooted.check({**IDLE, "bed_target_c": 60.0}))
        self.assertIn("Nozzle target", rooted.check({"print_state": "ended", "bed_target_c": 0.0}))

    def test_read_refuses_without_setup_or_when_busy(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"UNANCHORED_DATA": tmp}):
            runner = mock.Mock(return_value=REPLY)
            with self.assertRaisesRegex(rooted.Refused, "not set up"):
                rooted.read("192.168.1.115", IDLE, runner)
            folder = Path(tmp) / "rooted"; folder.mkdir()
            (folder / "id_ed25519").write_text("key")
            (folder / "known_hosts").write_text("192.168.1.115 ssh-ed25519 AAAA\n")
            self.assertFalse(rooted.ready("192.168.1.11"))
            with self.assertRaisesRegex(rooted.Refused, "Nothing was sent"):
                rooted.read("192.168.1.115", {**IDLE, "print_state": "printing"}, runner)
            runner.assert_not_called()
            result = rooted.read("192.168.1.115", IDLE, runner)
            self.assertEqual(result["summary"]["probe_z"], 0.16)
            self.assertTrue((folder / result["saved"]).read_text().startswith(REPLY[:40]))

    def test_empty_reply_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"UNANCHORED_DATA": tmp}):
            folder = Path(tmp) / "rooted"; folder.mkdir()
            (folder / "id_ed25519").write_text("key")
            (folder / "known_hosts").write_text("192.168.1.115 ssh-ed25519 AAAA\n")
            with self.assertRaisesRegex(rooted.Refused, "no settings"):
                rooted.read("192.168.1.115", IDLE, lambda ip: "echo: DEBUG:23\n")


class Script(unittest.TestCase):
    @unittest.skipUnless(shutil.which("sh"), "needs sh")
    def test_script_is_valid_sh_and_sends_only_the_reads(self):
        subprocess.run(["sh", "-n"], input=rooted.SCRIPT.encode(), check=True)
        self.assertIn(r"printf 'M503\nM114\nM105\nM420 V\n' > /dev/ttyS5", rooted.SCRIPT)
        self.assertEqual(rooted.SCRIPT.count("> /dev/ttyS5"), 1)
        self.assertNotIn("stty", rooted.SCRIPT)
        self.assertIn("trap 'kill -CONT $1' EXIT HUP INT TERM", rooted.SCRIPT)
        self.assertIn("sleep 6; kill -CONT $1", rooted.SCRIPT)

    def test_run_reports_script_errors_and_ssh_failures(self):
        done = subprocess.CompletedProcess([], 0, b"UNANCHORED-ERR: expected one maker_app_sample, found 0\n", b"")
        with mock.patch("subprocess.run", return_value=done):
            with self.assertRaisesRegex(rooted.Refused, "found 0"):
                rooted.run("1.2.3.4", ssh="ssh")
        done = subprocess.CompletedProcess([], 255, b"", b"ssh: connect to host 1.2.3.4 port 22: Connection refused\n")
        with mock.patch("subprocess.run", return_value=done):
            with self.assertRaisesRegex(rooted.Refused, "Connection refused"):
                rooted.run("1.2.3.4", ssh="ssh")
        done = subprocess.CompletedProcess([], 0, b"x\r\nUNANCHORED-BEGIN\r\nok\r\nUNANCHORED-END\r\n", b"")
        with mock.patch("subprocess.run", return_value=done) as call:
            self.assertEqual(rooted.run("1.2.3.4", ssh="ssh"), "ok")
            args = call.call_args[0][0]
            self.assertIn("BatchMode=yes", args)
            self.assertIn("StrictHostKeyChecking=yes", args)
            # bytes: text mode on Windows would turn every line end of the script into CRLF
            self.assertEqual(call.call_args[1]["input"], rooted.SCRIPT.encode())


if __name__ == "__main__":
    unittest.main()
