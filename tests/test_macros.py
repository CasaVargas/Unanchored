from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest

from experiments.console_lab import SimFeed
from experiments.printer_sim import Sim
from tools import console, macros, printer_link as link, slicer, transport


def make(test, model="m5"):
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    sim = Sim(model, shipped=True)
    wire = transport.Link(sim, model, "f" * 64)
    clock = [1000.0]
    return sim, wire, console.Console(wire, "local", clock=lambda: clock[0]), clock, Path(tmp.name) / "macros.json"


class Send(unittest.TestCase):
    def test_each_class(self):
        sim, wire, con, _, _ = make(self)
        self.assertEqual(con.send("M105", False)["sent"], True)                     # allow
        ask = con.send("M104 S200", False)                                          # confirm
        self.assertEqual((ask["sent"], ask["confirm"]), (False, "M104 S200"))
        self.assertIn("heats", ask["summary"])
        self.assertEqual(con.send("M104 S200", False, "M104 S210")["confirm"], "M104 S200")
        self.assertEqual(con.send("M104 S200", False, "M104 S200")["sent"], True)
        locked = con.send("M303 E0 S200 C8", False, "M303 E0 S200 C8")              # unlock
        self.assertEqual((locked["sent"], locked["locked"]), (False, True))
        self.assertEqual(con.send("M104 S300", False, "M104 S300")["sent"], False)  # refuse: over the limit
        self.assertEqual(con.send("G28", True, "G28")["sent"], False)               # refuse: printing
        self.assertEqual(con.send("M997", False, "M997")["sent"], False)            # never
        self.assertEqual(sim.received, ["M105", "M104 S200"])

    def test_listed_dangerous_commands(self):
        sim, wire, con, _, _ = make(self)
        self.assertEqual(con.send("M500", False)["confirm"], "M500")
        for line in ("M502", "M303 E0 S200 C8", "G29", "M92 X100", "M906 X800"):
            with self.subTest(line=line):
                self.assertTrue(con.send(line, False, line).get("locked"))
        for line in ("M2030", "M3031", "M997", "M2004"):
            with self.subTest(line=line):
                result = con.send(line, False, line)
                self.assertEqual((result["sent"], result.get("locked")), (False, None))
        self.assertEqual(sim.received, [])

    def test_unlock_needs_the_word_expires_and_still_confirms(self):
        sim, wire, con, clock, _ = make(self)
        for word in ("unlock", "", None, "yes"):
            with self.assertRaises(ValueError):
                con.unlock(word)
        self.assertEqual(con.unlock("UNLOCK")["unlocked"], 900)
        ask = con.send("M92 X100", False)
        self.assertEqual((ask["sent"], ask["confirm"]), (False, "M92 X100"))
        self.assertEqual(con.send("M92 X100", False, "M92 X100")["sent"], True)
        for line in ("M997", "M2030"):                                              # never stays never
            self.assertEqual(con.send(line, False, line)["sent"], False)
        clock[0] += 901
        self.assertTrue(con.send("M92 X100", False, "M92 X100")["locked"])
        con.unlock("UNLOCK")
        self.assertEqual(con.lock()["unlocked"], 0)
        self.assertTrue(con.send("M92 X100", False, "M92 X100")["locked"])
        self.assertEqual(sim.received, ["M92 X100"])

    def test_read_only_path_ignores_the_unlock(self):
        sim, wire, con, _, _ = make(self)
        con.unlock("UNLOCK")
        self.assertEqual(con.ask("M92 X100", False)["sent"], False)
        self.assertEqual(con.ask("M104 S200", False)["sent"], False)
        self.assertEqual(sim.received, [])

    def test_cut_and_lost_replies_are_marked_and_not_resent(self):
        sim, wire, con, _, _ = make(self)
        self.assertIn("probably cut", con.send("M503", False)["note"])
        fan = con.send("M106 S128", False, "M106 S128")
        self.assertEqual((fan["reply"], fan["complete"], "note" in fan), ("", True, False))
        sim.drop = 1
        lost = con.send("M106 S0", False, "M106 S0")
        self.assertIn("Not sent again", lost["note"])
        self.assertEqual(sim.received.count("M106 S0"), 1)


class Records(unittest.TestCase):
    def test_defaults_then_save_and_delete(self):
        *_, path = make(self)
        self.assertIn("Preheat nozzle", macros.listing(path))
        saved = macros.save("Fan test", {"lines": [" M106 S128 ", "M106 S0"], "message": "Spins the fan."}, path=path)
        self.assertEqual(saved["Fan test"], {"lines": ["M106 S128", "M106 S0"], "confirm": False,
                                             "message": "Spins the fan.", "inputs": []})
        self.assertNotIn("Fan test", macros.delete("Fan test", path=path))
        with self.assertRaises(ValueError):
            macros.delete("Fan test", path=path)

    def test_bad_records_are_refused(self):
        *_, path = make(self)
        ok = {"lines": ["M105"]}
        for name in ("", "x" * 33, "../x", 5, None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                macros.save(name, ok, path=path)
        field = {"name": "t", "min": 0, "max": 10, "default": 5}
        for record in (None, {}, {"lines": []}, {"lines": ["M105"] * 21}, {"lines": [5]},
                       {"lines": ["M997"]}, {"lines": ["M502"]}, {"lines": ["G29"]}, {"lines": ["M303 E0 S200"]},
                       {"lines": ["hello there"]}, {"lines": ["G28", "G1 X10 F3000"]},
                       {"lines": ["M104 S{temp}"]}, {"lines": ["M105"], "message": "x" * 201},
                       {"lines": ["M105"], "inputs": [dict(field, name="Bad Name")]},
                       {"lines": ["M105"], "inputs": [dict(field, default=11)]},
                       {"lines": ["M105"], "inputs": [dict(field, min="0")]},
                       {"lines": ["M105"], "inputs": [field, field]},
                       {"lines": ["M105"], "inputs": [field] * 5}):
            with self.subTest(record=record), self.assertRaises(ValueError):
                macros.save("Bad", record, path=path)
        self.assertFalse(path.exists())
        path.write_text("{not json")
        with self.assertRaises(ValueError):
            macros.listing(path)


class Run(unittest.TestCase):
    def test_plain_macro_runs_without_asking(self):
        sim, wire, con, _, path = make(self)
        done = macros.run(wire, "Report position and temperatures", {}, False, path=path)
        self.assertEqual([row["line"] for row in done["rows"]], ["M114", "M105"])
        self.assertEqual(sim.received, ["M114", "M105"])

    def test_inputs_are_range_checked_and_confirmed(self):
        sim, wire, con, _, path = make(self)
        for bad in ({"temp": 231}, {"temp": 149}, {"temp": "200"}, {"temp": None}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                macros.run(wire, "Preheat nozzle", bad, False, path=path)
        ask = macros.run(wire, "Preheat nozzle", {"temp": 210}, False, path=path)
        self.assertEqual(ask["confirm"], "M104 S210")
        self.assertIn("Heats the nozzle", ask["summary"])
        self.assertEqual(macros.run(wire, "Preheat nozzle", {"temp": 210}, False, "M104 S200", path)["confirm"], "M104 S210")
        self.assertEqual(sim.received, [])
        macros.run(wire, "Preheat nozzle", {"temp": 210}, False, "M104 S210", path)
        self.assertEqual(macros.run(wire, "Preheat nozzle", {}, False, "M104 S200", path)["rows"][0]["sent"], True)
        self.assertEqual(sim.received, ["M104 S210", "M104 S200"])

    def test_every_line_is_checked_before_the_first_is_sent(self):
        sim, wire, con, _, path = make(self)
        macros.save("Mixed", {"lines": ["M106 S128", "G1 X10 F3000"]}, path=path)      # no known position
        with self.assertRaises(ValueError) as caught:
            macros.run(wire, "Mixed", {}, False, "M106 S128; G1 X10 F3000", path)
        self.assertIn("Line 2", str(caught.exception))
        macros.save("Hot", {"lines": ["M106 S0", "M104 S{t}"],
                            "inputs": [{"name": "t", "min": 0, "max": 400, "default": 0}]}, path=path)
        with self.assertRaises(ValueError):
            macros.run(wire, "Hot", {"t": 300}, False, "M106 S0; M104 S300", path)
        with self.assertRaises(ValueError):
            macros.run(wire, "Nope", {}, False, path=path)
        self.assertEqual(sim.received, [])

    def test_unlock_never_applies_to_a_macro(self):
        sim, wire, con, _, path = make(self)
        con.unlock("UNLOCK")
        self.assertEqual(con.send("M92 X100", False, "M92 X100")["sent"], True)
        with self.assertRaises(ValueError):
            macros.save("Steps", {"lines": ["M92 X100"]}, path=path)
        path.write_text(json.dumps({"Steps": {"lines": ["M105", "M92 X100"]}}))      # hand-edited file
        with self.assertRaises(ValueError):
            macros.listing(path)
        self.assertEqual(sim.received, ["M92 X100"])

    def test_refused_while_printing(self):
        sim, wire, con, _, path = make(self)
        macros.save("Home", {"lines": ["G28"], "confirm": True}, path=path)
        for printing in (True, None):
            with self.subTest(printing=printing), self.assertRaises(ValueError):
                macros.run(wire, "Home", {}, printing, "G28", path)
        self.assertEqual(sim.received, [])

    def test_a_lost_reply_stops_the_macro(self):
        sim, wire, con, _, path = make(self)
        macros.save("Fan", {"lines": ["M106 S128", "M106 S64", "M106 S0"]}, path=path)
        sim.drop = 1
        done = macros.run(wire, "Fan", {}, False, path=path)
        self.assertIn("No reply to line 1 of 3", done["note"])
        self.assertEqual(sim.received, ["M106 S128"])


class Route(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = link.setup.Registry(Path(tmp.name), lambda host: "fixture")
        ticket = db.action("check", {"ip": "192.168.1.10"})
        self.pid = db.action("save", dict(ticket=ticket["ticket"], name="Test"))["printers"][0]["id"]
        store = macros.STORE
        macros.STORE = Path(tmp.name) / "macros.json"
        self.addCleanup(setattr, macros, "STORE", store)
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job = db, None, None
        self.sim = Sim(shipped=True)
        server.feed = SimFeed(self.sim).start(link.target(db, self.pid))
        server.feed.settle = 0.02
        self.server = server
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def post(self, path="console", **payload):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/" + path, json.dumps(dict(id=self.pid, **payload)),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def test_console_actions(self):
        status, state = self.post(action="status")
        self.assertEqual((status, state["unlocked"], sorted(state["macros"])),
                         (200, 0, ["Preheat nozzle", "Report position and temperatures"]))
        self.assertEqual(self.post(line="M104 S200")[1]["confirm"], "M104 S200")
        self.assertEqual(self.post(line="M104 S200", confirm="M104 S200")[1]["sent"], True)
        self.assertTrue(self.post(line="M92 X100")[1]["locked"])
        self.assertEqual(self.post(action="unlock", word="please")[0], 400)
        self.assertIn(self.post(action="unlock", word="UNLOCK")[1]["unlocked"], (899, 900))
        self.assertEqual(self.post(line="M92 X100")[1]["confirm"], "M92 X100")
        self.assertEqual(self.post(action="lock")[1]["unlocked"], 0)
        self.assertTrue(self.post(line="M92 X100")[1]["locked"])
        self.assertEqual(self.post(action="save-macro", name="Fan", macro={"lines": ["M106 S128"]})[0], 200)
        self.assertEqual(self.post(action="save-macro", name="Bad", macro={"lines": ["M502"]})[0], 400)
        self.assertEqual(self.post(action="run-macro", name="Fan")[1]["rows"][0]["line"], "M106 S128")
        self.assertEqual(self.post(action="delete-macro", name="Fan")[0], 200)
        self.assertEqual(self.post(action="dance")[0], 400)
        self.assertEqual(self.sim.received, ["M104 S200", "M106 S128"])

    def test_a_second_page_joins_the_running_monitor(self):
        feed = self.server.feed
        self.server.modules = True
        feed.start = lambda *a: self.fail("opened a second monitor")
        status, joined = self.post("monitor", source="local")
        self.assertEqual((status, joined["active"], joined["status"]), (200, True, "Subscribed"))
        feed.start = lambda *a: (_ for _ in ()).throw(ValueError("A monitor is running for another printer or broker."))
        self.assertEqual(self.post("monitor", source="vendor")[0], 400)

    def test_only_reads_while_levelling(self):
        self.server.feed.level_rate = 0.001
        self.post("levelling", action="start", confirm="level")
        self.assertEqual(self.post(line="M104 S200", confirm="M104 S200")[1]["sent"], False)
        self.assertEqual(self.post(action="run-macro", name="Report position and temperatures")[0], 409)
        self.assertEqual(self.post(line="M105")[1]["sent"], True)
        self.assertEqual(self.sim.received, ["M105"])


if __name__ == "__main__":
    unittest.main()
