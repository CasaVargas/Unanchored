import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def start(*args):
    return subprocess.Popen([sys.executable, "tools/serve.py", *args], cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def health(port):
    return urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10)


class ServeTests(unittest.TestCase):
    def test_ready_line_then_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start("--data", tmp, "--port", "0")
            try:
                ready = json.loads(proc.stdout.readline())
                self.assertIs(ready["ready"], True)
                self.assertGreater(ready["port"], 0)
                self.assertEqual(health(ready["port"]).status, 200)
                proc.terminate()
                self.assertEqual(proc.wait(timeout=10), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                proc.stdout.close()
                proc.stderr.close()

    def test_data_dir_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start("--data", tmp, "--port", "0")
            try:
                ready = json.loads(proc.stdout.readline())
                health(ready["port"]).read()
                self.assertTrue((Path(tmp) / "printer-setup").is_dir())
                proc.terminate()
                proc.wait(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                proc.stdout.close()
                proc.stderr.close()

    def test_stdout_is_only_the_ready_line_when_broker_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "mqtt").mkdir()
            (data / "broker.json").write_text(json.dumps({"managed": True, "printer": "192.0.2.7"}))
            (data / "printer-setup").mkdir()
            with sqlite3.connect(data / "printer-setup" / "printers.sqlite3") as db:
                db.execute("""CREATE TABLE printers (id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL, ip TEXT UNIQUE NOT NULL, checked INTEGER NOT NULL)""")
                db.execute("INSERT INTO printers VALUES ('p1','f1','Test','192.0.2.7',0)")
            db.close()
            proc = start("--data", tmp, "--port", "0")
            try:
                ready = json.loads(proc.stdout.readline())
                health(ready["port"]).read()
                proc.terminate()
                out, err = proc.communicate(timeout=10)
                self.assertEqual(out, "")
                self.assertIn("Local broker unavailable", err)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()

    def test_port_in_use(self):
        with tempfile.TemporaryDirectory() as tmp, socket.socket() as held:
            held.bind(("127.0.0.1", 0))
            held.listen()
            proc = start("--data", tmp, "--port", str(held.getsockname()[1]))
            out, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn("ready", out)
            self.assertIn("in use", err)

    def test_lan_bind_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start("--data", tmp, "--bind", "0.0.0.0", "--port", "0")
            out, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 2)
            self.assertNotIn("ready", out)


if __name__ == "__main__":
    unittest.main()
