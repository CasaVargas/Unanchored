import contextlib
import errno
import importlib
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def start(*args, env=None, stdin=None):
    """serve.py as the apps run it. Bundled, so it never seeds the registry from Docker."""
    return subprocess.Popen([sys.executable, "tools/serve.py", *args], cwd=ROOT,
                            stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env={**os.environ, "UNANCHORED_BUNDLED": "1", **(env or {})})


def health(port):
    return urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10)


class ServeTests(unittest.TestCase):
    def test_stdin_close_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start("--exit-with-stdin", "--data", tmp, "--port", "0", stdin=subprocess.PIPE)
            try:
                self.assertIs(json.loads(proc.stdout.readline())["ready"], True)
                proc.stdin.close()
                self.assertEqual(proc.wait(timeout=5), 0)
                self.assertEqual(proc.stdout.read(), "")
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                proc.stdout.close()
                proc.stderr.close()

    def test_without_flag_stdin_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start("--data", tmp, "--port", "0", stdin=subprocess.PIPE)
            try:
                ready = json.loads(proc.stdout.readline())
                proc.stdin.close()
                time.sleep(1)
                self.assertIsNone(proc.poll())
                self.assertEqual(health(ready["port"]).status, 200)
                proc.terminate()
                code = proc.wait(timeout=10)
                if os.name != "nt":         # there terminate() ends a process at once
                    self.assertEqual(code, 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                proc.stdout.close()
                proc.stderr.close()

    def test_stdin_close_stops_without_printer_command(self):
        from tools import transport
        serve = importlib.import_module("tools.serve")
        read_fd, write_fd = os.pipe()
        reader = os.fdopen(read_fd, "rb")
        writer = os.fdopen(write_fd, "wb")
        ready, result = threading.Event(), []
        out = io.StringIO()

        class Out:
            def write(self, text):
                out.write(text)
                if '"ready"' in text:
                    ready.set()
                return len(text)

            def flush(self):
                pass

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"UNANCHORED_BUNDLED": "1"}), \
                mock.patch.object(serve.signal, "signal"), \
                mock.patch.object(serve.sys, "stdin", mock.Mock(buffer=reader)), \
                mock.patch.object(serve.sys, "stdout", Out()), \
                mock.patch.object(transport.Link, "gcode") as sent:
            thread = threading.Thread(
                target=lambda: result.append(serve.main(["--exit-with-stdin", "--port", "0", "--data", tmp])),
                daemon=True)
            thread.start()
            try:
                self.assertTrue(ready.wait(10))
                writer.close()
                thread.join(5)
                self.assertFalse(thread.is_alive())
                self.assertEqual(result, [0])
                sent.assert_not_called()
            finally:
                writer.close()
                reader.close()
        # No simulated session is opened: the sim speaks MQTT through the broker and the
        # pinned codec, which needs the sealed snapshot. The seam check covers every command path.

    def test_ready_line_then_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start("--data", tmp, "--port", "0")
            try:
                ready = json.loads(proc.stdout.readline())
                self.assertIs(ready["ready"], True)
                self.assertGreater(ready["port"], 0)
                self.assertEqual(health(ready["port"]).status, 200)
                proc.terminate()
                code = proc.wait(timeout=10)
                if os.name != "nt":         # there terminate() ends a process at once
                    self.assertEqual(code, 0)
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

    def test_bundled_broken_protocol_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "ankerctl"
            (broken / "cli").mkdir(parents=True)          # a protocol folder with no manifest
            proc = start("--data", tmp, "--port", "0",
                         env={"UNANCHORED_BUNDLED": "1", "UNANCHORED_PROTOCOL": str(broken)})
            try:
                ready = json.loads(proc.stdout.readline())
                answer = json.loads(health(ready["port"]).read())
                self.assertEqual(answer, {"ok": True, "protocol": False})
                proc.terminate()
                out, err = proc.communicate(timeout=10)
                self.assertEqual(out, "")
                self.assertIn("Printer protocol unavailable: Protocol folder has no manifest.", err)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()

    def test_never_calls_docker(self):
        # Unbundled, an empty registry is seeded from the Docker volume. Tests run bundled.
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir, marker = Path(tmp) / "bin", Path(tmp) / "docker-called"
            bin_dir.mkdir()
            (bin_dir / "docker").write_text(f"#!/bin/sh\necho called >> '{marker}'\nexit 1\n")
            (bin_dir / "docker").chmod(0o755)
            data = Path(tmp) / "data"
            proc = start("--data", str(data), "--port", "0",
                         env={"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"})
            try:
                ready = json.loads(proc.stdout.readline())
                health(ready["port"]).read()
                proc.terminate()
                proc.communicate(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
            self.assertFalse(marker.exists())

    def test_port_in_use(self):
        with tempfile.TemporaryDirectory() as tmp, socket.socket() as held:
            held.bind(("127.0.0.1", 0))
            held.listen()
            proc = start("--data", tmp, "--port", str(held.getsockname()[1]))
            out, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn("ready", out)
            self.assertIn("in use", err)

    def ready_port(self, port):
        """The port the core reports when asked for this one, or a free one."""
        with tempfile.TemporaryDirectory() as tmp:
            proc = start("--exit-with-stdin", "--data", tmp, "--port", str(port), "--or-free-port",
                         stdin=subprocess.PIPE)
            try:
                got = json.loads(proc.stdout.readline())["port"]
                self.assertEqual(health(got).status, 200)
                proc.stdin.close()
                self.assertEqual(proc.wait(timeout=10), 0)
                return got
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                proc.stdout.close()
                proc.stderr.close()

    def test_or_free_port(self):
        with socket.socket() as held:
            held.bind(("127.0.0.1", 0))
            held.listen()
            port = held.getsockname()[1]
            self.assertNotIn(self.ready_port(port), (0, port))
        self.assertEqual(self.ready_port(port), port)       # free again: the same port each time
        self.assertEqual(self.ready_port(port), port)

    def test_free_only_doubts_the_port(self):
        from tools import serve, slicer
        for code, free in ((errno.EADDRINUSE, False), (errno.EACCES, False), (10048, False),
                           (10013, False), (errno.ENOMEM, True)):
            with self.subTest(code=code), mock.patch.object(slicer, "Server", side_effect=OSError(code, "x")):
                self.assertIs(serve.free("127.0.0.1", 4999), free)

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "POSIX modes, not root")
    def test_unwritable_data_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir(mode=0o500)
            try:
                proc = start("--data", str(data), "--port", "0")
                out, err = proc.communicate(timeout=30)
            finally:
                data.chmod(0o700)
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn("ready", out)
            self.assertIn(f"Could not start: check the data folder {data} is writable.", err)
            self.assertNotIn("in use", err)

    def main_with(self, error, bundled=""):
        from tools import serve, slicer
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"UNANCHORED_DATA": tmp, "UNANCHORED_BUNDLED": bundled}), \
                mock.patch.object(slicer, "build", side_effect=error), contextlib.redirect_stderr(err):
            code = serve.main(["--port", "4999"])
            folder = tmp
        return code, err.getvalue(), folder

    def test_only_address_in_use_means_port_in_use(self):
        for number in (errno.EADDRINUSE, 10048):
            code, err, _ = self.main_with(OSError(number, "busy"))
            self.assertEqual(code, 1)
            self.assertEqual(err.strip(), "Port 4999 is in use. Is Unanchored already running?")
        code, err, folder = self.main_with(PermissionError(errno.EACCES, "denied", "/secret/path"))
        self.assertEqual(code, 1)
        self.assertEqual(err.strip(), f"Could not start: check the data folder {Path(folder).absolute()} is writable.")

    def test_bundled_unwritable_names_container_user(self):
        code, err, folder = self.main_with(PermissionError(errno.EACCES, "denied"), bundled="1")
        self.assertEqual(code, 1)
        self.assertEqual(err.strip(), f"Could not start: check the data folder {Path(folder).absolute()} is writable."
                                      " The container runs as user 99:100.")

    def test_lan_token_leaves_environment(self):
        """Children (session child, FFmpeg, Mosquitto) must not inherit the access token."""
        from tools import serve, slicer
        token = "e" * 40
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"UNANCHORED_DATA": tmp, "UNANCHORED_TOKEN": token,
                                             "UNANCHORED_HOSTS": "tower.local"}), \
                mock.patch.object(slicer, "build") as build, mock.patch.object(slicer, "run") as run, \
                mock.patch.object(slicer, "enable_lan") as enable, mock.patch.object(serve.signal, "signal"), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(serve.main(["--lan", "--port", "0"]), 0)
            self.assertFalse("UNANCHORED_TOKEN" in os.environ, "token left in the environment")
            self.assertFalse((Path(tmp) / "access-token").exists())
        enable.assert_called_once_with(build.return_value, token, ["tower.local"])
        run.assert_called_once()
        self.assertFalse(token in err.getvalue(), "token in stderr")

    def test_lan_bind_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start("--data", tmp, "--bind", "0.0.0.0", "--port", "0")
            out, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 2)
            self.assertNotIn("ready", out)


if __name__ == "__main__":
    unittest.main()
