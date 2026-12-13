from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import Mock

from experiments.console_lab import SimFeed
from experiments.printer_sim import Sim
from tools import job, levelling, live, printer_link as link, slicer, transport


class Fake:
    """A backend that records what the job module asks the link to send."""
    def __init__(self):
        self.commands, self.lines, self.drop = [], [], False

    def command(self, kind, data):
        self.commands.append((kind, dict(data)))

    def gcode(self, line, timeout):
        self.lines.append(line)
        if self.drop:
            raise TimeoutError
        return transport.Reply("ok\n\n+ringbuf:1,328,0\n", True)


def make():
    backend = Fake()
    return backend, job.Job(transport.Link(backend, "m5", "f" * 64))


class Rules(unittest.TestCase):
    def test_each_action_needs_its_state_and_confirmation(self):
        for state, action, value in (("printing", "pause", 2), ("paused", "resume", 3),
                                     ("printing", "stop", 4), ("paused", "stop", 4)):
            backend, runner = make()
            for confirm in (None, "yes", "stop" if action != "stop" else "pause"):
                with self.subTest(action=action, confirm=confirm), self.assertRaises(ValueError):
                    runner.run(action, state, confirm)
            done = runner.run(action, state, action)
            self.assertEqual(backend.commands, [(1008, {"value": value, "form": "nested"})])
            self.assertIn("sent once", done["status"])
        for state, action in (("printing", "resume"), ("paused", "pause"), ("ended", "stop"), ("ended", "pause"),
                              (None, "stop"), ("unknown", "pause"), (None, "resume")):
            backend, runner = make()
            with self.subTest(state=state, action=action), self.assertRaises(ValueError):
                runner.run(action, state, action)
            self.assertEqual(backend.commands, [])

    def test_restart_and_start_are_never_sent(self):
        backend, runner = make()
        for action in ("start", "restart", "again", "0", None):
            with self.subTest(action=action), self.assertRaises(ValueError):
                runner.run(action, "printing", action)
        self.assertEqual(backend.commands, [])
        feed = live.Feed()
        feed.packet, feed.client, feed.topic, feed.key = Mock(), Mock(), "/phone/maker/X/notice", b"k"
        for value in (0, 1, 5, None, "4"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                feed._control(value)
        with self.assertRaises(ValueError):
            feed._control(4, "both")
        feed.client.publish.assert_not_called()

    def test_both_payload_forms(self):
        feed = live.Feed()
        feed.packet, feed.client, feed.topic, feed.key = Mock(), Mock(), "/phone/maker/X/notice", b"k"
        feed.client.publish.return_value = Mock(rc=0)
        feed._control(4)
        feed._control(2, "flat")
        sent = [json.loads(call.args[1]) for call in feed.packet.call_args_list]
        self.assertEqual(sent, [{"commandType": 1008, "data": {"value": 4}}, {"commandType": 1008, "value": 2}])
        self.assertEqual(feed.client.publish.call_args.args[0], "/device/maker/X/command")
        backend, runner = make()
        runner.run("pause", "printing", "pause", "flat")
        self.assertEqual(backend.commands, [(1008, {"value": 2, "form": "flat"})])
        with self.assertRaises(ValueError):
            runner.run("pause", "printing", "pause", "both")

    def test_stop_with_cooldown(self):
        backend, runner = make()
        done = runner.run("stop", "printing", "stop", cooldown=True)
        self.assertEqual((backend.commands[0][1]["value"], backend.lines), (4, ["M104 S0", "M140 S0", "M106 S0"]))
        self.assertIn("Cooldown sent", done["status"])
        self.assertIn("power switch", done["status"])
        backend, runner = make()
        runner.run("pause", "printing", "pause", cooldown=True)               # only stop cools
        self.assertEqual(backend.lines, [])
        backend, runner = make()
        backend.drop = True
        done = runner.run("stop", "paused", "stop", cooldown=True)
        self.assertEqual(backend.lines, ["M104 S0"])                           # not resent, rest not sent
        self.assertIn("Cooldown stopped at M104 S0", done["status"])


class Route(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = link.setup.Registry(Path(tmp.name), lambda host: "fixture")
        ticket = db.action("check", {"ip": "192.168.1.10"})
        self.pid = db.action("save", dict(ticket=ticket["ticket"], name="Test"))["printers"][0]["id"]
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job = db, None, None
        self.sim = Sim(shipped=True)
        server.feed = SimFeed(self.sim).start(link.target(db, self.pid))
        server.feed.settle = 0.02
        self.server = server
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def post(self, path, **payload):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/" + path, json.dumps(dict(id=self.pid, **payload)),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def test_pause_resume_stop_on_a_running_job(self):
        self.sim.start_job()
        self.assertEqual(self.post("pause")[0], 400)                           # no confirmation
        self.assertEqual(self.post("resume", confirm="resume")[0], 400)        # not paused
        self.assertEqual((self.sim.commands, self.sim.job), ([], 1))
        self.assertEqual(self.post("pause", confirm="pause")[0], 200)          # state was asked for first
        self.assertEqual(self.sim.job, 2)
        self.assertEqual(self.post("resume", confirm="resume", form="flat")[0], 200)
        self.assertEqual(self.sim.job, 1)
        self.sim.temps["nozzle"][1] = 200.0
        status, done = self.post("stop", confirm="stop", cooldown=True)
        self.assertEqual((status, self.sim.job), (200, 0))
        self.assertIn("Cooldown sent", done["status"])
        self.assertEqual([data for _, data in self.sim.commands],
                         [{"data": {"value": 2}}, {"value": 3}, {"data": {"value": 4}}])
        self.assertEqual(self.sim.received, ["M104 S0", "M140 S0", "M106 S0"])

    def test_idle_printer_refuses_everything(self):
        for action in ("pause", "resume", "stop"):
            self.assertEqual(self.post(action, confirm=action)[0], 400)
        self.assertEqual(self.post("stop", confirm="stop", form="both")[0], 400)
        self.assertEqual(self.sim.commands, [])

    def test_a_printer_that_obeys_one_form_only(self):
        self.sim.control_form = "flat"
        self.sim.start_job()
        self.post("pause", confirm="pause")                                    # nested: ignored
        self.assertEqual(self.sim.job, 1)
        self.post("pause", confirm="pause", form="flat")
        self.assertEqual(self.sim.job, 2)

    def test_reading_asks_for_a_stale_state_at_most_every_20_seconds(self):
        feed = self.server.feed
        asked = []
        feed.query = lambda target: asked.append(target)
        for _ in range(3):
            self.post("read")
        self.assertEqual(len(asked), 1)
        self.server.asked -= 21
        self.post("read")
        self.assertEqual(len(asked), 2)


if __name__ == "__main__":
    unittest.main()
