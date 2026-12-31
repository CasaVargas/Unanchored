from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import zipfile
from threading import Thread
import unittest
from unittest import mock

from tools import profiles, slicer


def orca(folder, name, kind="filament", inherits=None, **values):
    data = {"type": kind, "name": name, "from": "system", "setting_id": "X1", **values}
    if inherits is not None:
        data["inherits"] = inherits
    path = Path(folder) / kind
    path.mkdir(parents=True, exist_ok=True)
    (path / (name + ".json")).write_text(json.dumps(data))


BUNDLE = """# made for the test
[vendor]
name = Test

[printer_model:T1]
name = Test one

[filament:*common*]
temperature = 200
first_layer_temperature = 205
fan_always_on = 1

[filament:*fast*]
max_volumetric_speed = 12
temperature = 210

[filament:Test PLA]
inherits = *common*; *fast*
bed_temperature = 60

[filament:Test PLA copy]
inherits = Test PLA
temperature = 210.0

[print:0.20 Test]
layer_height = 0.2
perimeter_speed = 60

[printer:Test printer]
nozzle_diameter = 0.4
start_gcode = G28\\nM4899 T3
"""


class Orca(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        orca(self.dir, "fdm_filament_common", nozzle_temperature=["200"], fan_min_speed=["35"],
             filament_max_volumetric_speed=["8"])
        orca(self.dir, "fdm_filament_pla", inherits="fdm_filament_common", nozzle_temperature=["210"],
             hot_plate_temp=["60"])
        orca(self.dir, "Test PLA @M5", inherits="fdm_filament_pla", filament_max_volumetric_speed=["15"])
        orca(self.dir, "Test PLA tuned", inherits="fdm_filament_pla", filament_max_volumetric_speed=["15.0"],
             nozzle_temperature=["215"], pressure_advance=["0.04"])
        orca(self.dir, "0.20 Test", kind="process", layer_height="0.2")
        (self.dir / "Vendor.json").write_text(json.dumps({"name": "Vendor", "filament_list": [{"name": "x"}]}))
        (self.dir / "model.json").write_text(json.dumps({"type": "machine_model", "name": "Model"}))
        (self.dir / "broken.json").write_text("{nope")

    def test_resolves_through_parents_and_names_the_source(self):
        lib = profiles.load([self.dir])
        self.assertEqual(lib.names(), {"machine": [], "process": ["0.20 Test"],
                                       "filament": ["Test PLA @M5", "Test PLA tuned", "fdm_filament_common",
                                                    "fdm_filament_pla"]})
        self.assertEqual(lib.notes, ["broken.json is not valid JSON."])
        got = profiles.resolve(lib, "filament", "Test PLA @M5")
        self.assertEqual(got["chain"], ["Test PLA @M5", "fdm_filament_pla", "fdm_filament_common"])
        self.assertEqual({k: (v["value"], v["source"]) for k, v in got["values"].items()},
                         {"nozzle_temperature": (["210"], "fdm_filament_pla"),
                          "fan_min_speed": (["35"], "fdm_filament_common"),
                          "hot_plate_temp": (["60"], "fdm_filament_pla"),
                          "filament_max_volumetric_speed": (["15"], "Test PLA @M5")})
        self.assertEqual(got["problems"], [])
        self.assertNotIn("setting_id", got["values"])
        with self.assertRaises(ValueError):
            profiles.resolve(lib, "filament", "0.20 Test")

    def test_diff_normalises_numbers_and_marks_defaults(self):
        lib = profiles.load([self.dir])
        got = profiles.diff(profiles.resolve(lib, "filament", "Test PLA @M5"),
                            profiles.resolve(lib, "filament", "Test PLA tuned"))
        self.assertEqual([(r["key"], r["category"], r["a"], r["a_source"], r["b"], r["b_source"]) for r in got["rows"]],
                         [("nozzle_temperature", "Temperature", "210", "fdm_filament_pla", "215", "Test PLA tuned"),
                          ("pressure_advance", "Other", "slicer default", None, "0.04", "Test PLA tuned")])
        self.assertEqual((got["same"], got["notes"]), (3, []))

    def test_dangling_parent_and_cycles_are_reported(self):
        orca(self.dir, "Orphan", inherits="Gone", nozzle_temperature=["190"])
        orca(self.dir, "Loop A", inherits="Loop B", a="1")
        orca(self.dir, "Loop B", inherits="Loop A", b="2")
        orca(self.dir, "Self", inherits="Self", c="3")
        lib = profiles.load([self.dir])
        orphan = profiles.resolve(lib, "filament", "Orphan")
        self.assertEqual(orphan["values"]["nozzle_temperature"]["value"], ["190"])
        self.assertIn("Orphan inherits from Gone, which is not in this source", orphan["problems"][0])
        loop = profiles.resolve(lib, "filament", "Loop A")
        self.assertIn("Inheritance loop: Loop A → Loop B → Loop A.", loop["problems"])
        self.assertEqual(set(loop["values"]), {"a", "b"})
        self.assertIn("Inheritance loop", profiles.resolve(lib, "filament", "Self")["problems"][0])

    def test_reads_a_snapshot_tar_without_unpacking(self):
        tar = self.dir.parent / "export.tar"
        with tarfile.open(tar, "w") as archive:
            for path in sorted(self.dir.rglob("*.json")):
                archive.add(path, arcname="resources/profiles/Anker/" + path.relative_to(self.dir).as_posix())
            info = tarfile.TarInfo("LICENSE.txt")
            info.size = 3
            archive.addfile(info, io.BytesIO(b"abc"))
        self.addCleanup(tar.unlink)
        lib = profiles.load([tar])
        self.assertEqual(profiles.resolve(lib, "filament", "Test PLA @M5")["chain"][-1], "fdm_filament_common")


class Prusa(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "Test.ini").write_text(BUNDLE)

    def test_bundle_sections_and_several_parents(self):
        lib = profiles.load([self.dir / "Test.ini"])
        self.assertEqual(lib.names(), {"machine": ["Test printer"], "process": ["0.20 Test"],
                                       "filament": ["*common*", "*fast*", "Test PLA", "Test PLA copy"]})
        got = profiles.resolve(lib, "filament", "Test PLA")
        self.assertEqual({k: (v["value"], v["source"]) for k, v in got["values"].items()},
                         {"temperature": ("210", "*fast*"), "first_layer_temperature": ("205", "*common*"),
                          "fan_always_on": ("1", "*common*"), "max_volumetric_speed": ("12", "*fast*"),
                          "bed_temperature": ("60", "Test PLA")})
        self.assertEqual(got["chain"], ["Test PLA", "*fast*", "*common*"])
        same = profiles.diff(got, profiles.resolve(lib, "filament", "Test PLA copy"))
        self.assertEqual((same["rows"], same["same"]), ([], 5))                  # 210 equals 210.0
        self.assertEqual(profiles.resolve(lib, "machine", "Test printer")["values"]["start_gcode"]["value"],
                         "G28\\nM4899 T3")

    def test_user_preset_files_in_kind_folders(self):
        (self.dir / "filament").mkdir()
        (self.dir / "filament" / "My PLA.ini").write_text("# generated\ninherits = Test PLA\ntemperature = 220\n")
        lib = profiles.load([self.dir])
        got = profiles.resolve(lib, "filament", "My PLA")
        self.assertEqual((got["values"]["temperature"], got["values"]["bed_temperature"]["source"], got["problems"]),
                         ({"value": "220", "source": "My PLA"}, "Test PLA", []))

    def test_cross_slicer_diff_says_so(self):
        orca(self.dir, "Orca PLA", nozzle_temperature=["210"])
        lib = profiles.load([self.dir])
        got = profiles.diff(profiles.resolve(lib, "filament", "Orca PLA"), profiles.resolve(lib, "filament", "Test PLA"))
        self.assertIn("different slicers", got["notes"][0])


class Helpers(unittest.TestCase):
    def test_normal(self):
        for a, b in (("0.20", "0.2"), (["15"], "15.0"), ("50%", "50.0%"), ("0.4,0.4", ["0.40", "0.4"]),
                     ("G28\nM4899 T3", "G28\nM4899 T3")):
            self.assertEqual(profiles.normal(a), profiles.normal(b))
        for a, b in (("50%", "50"), ("PLA", "PETG"), (["0.4", "0.6"], "0.4"), ("1,2", "1;2")):
            self.assertNotEqual(profiles.normal(a), profiles.normal(b))

    def test_sources_lists_only_what_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, home, apps = Path(tmp) / "repo", Path(tmp) / "home", Path(tmp) / "apps"
            self.assertEqual(profiles.sources(root, home, apps), [])
            (root / "data/profiles").mkdir(parents=True)
            (root / "data/extras/exports").mkdir(parents=True)
            (root / "data/extras/exports/Orca.tar").write_bytes(b"")
            (apps / "OrcaSlicer.app/Contents/Resources/profiles/Anker").mkdir(parents=True)
            (home / "Library/Application Support/PrusaSlicer/filament").mkdir(parents=True)
            self.assertEqual([s["id"] for s in profiles.sources(root, home, apps)],
                             ["orca", "prusaslicer", "snapshot:extras:Orca.tar", "dropped"])

    def test_linux_sources(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(profiles.sys, "platform", "linux"), \
                mock.patch.object(profiles.Path, "home", lambda: Path(tmp)), \
                mock.patch.dict(os.environ, {"UNANCHORED_DATA": str(Path(tmp) / "data")}):
            os.environ.pop("XDG_CONFIG_HOME", None)
            self.assertEqual(profiles.sources(), [])
            for folder in (".config/OrcaSlicer/system/Anker", ".config/OrcaSlicer/user", ".config/PrusaSlicer/print",
                           ".var/app/com.orcaslicer.OrcaSlicer/config/OrcaSlicer/user",
                           ".var/app/com.prusa3d.PrusaSlicer/config/PrusaSlicer/filament", "xdg/SuperSlicer/printer"):
                Path(tmp, folder).mkdir(parents=True)
            self.assertEqual([(s["id"], len(s["paths"])) for s in profiles.sources()],
                             [("orca", 2), ("prusaslicer", 1), ("orca-flatpak", 1), ("prusaslicer-flatpak", 1)])
            os.environ["XDG_CONFIG_HOME"] = str(Path(tmp) / "xdg")
            self.assertEqual([s["id"] for s in profiles.sources()],
                             ["superslicer", "orca-flatpak", "prusaslicer-flatpak"])


class Route(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "data/profiles"
        orca(folder, "Base", nozzle_temperature=["200"])
        orca(folder, "Child", inherits="Base", nozzle_temperature=["205"])
        saved = profiles.sources
        profiles.sources = lambda: saved(Path(tmp.name), Path(tmp.name) / "home", Path(tmp.name) / "apps")
        self.addCleanup(setattr, profiles, "sources", saved)
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job = None, None, None
        self.server = server
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def post(self, **payload):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/profiles", json.dumps(payload),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def test_sources_list_resolve_and_diff(self):
        self.assertEqual(self.post(action="sources"), (200, {"sources": [{"id": "dropped", "label": "Files in data/profiles"}]}))
        self.assertEqual(self.post(action="list", source="dropped", kind="filament")[1]["names"], ["Base", "Child"])
        status, got = self.post(action="resolve", source="dropped", kind="filament", name="Child")
        self.assertEqual((status, got["chain"], got["values"]),
                         (200, ["Child", "Base"], [{"key": "nozzle_temperature", "value": "205", "source": "Child",
                                                    "category": "Temperature", "fixed": False}]))
        status, got = self.post(action="diff", source="dropped", kind="filament", a="Base", b="Child")
        self.assertEqual((status, [(r["a"], r["b"]) for r in got["rows"]]), (200, [("200", "205")]))
        for payload in ({"action": "list", "source": "/etc", "kind": "filament"},
                        {"action": "list", "source": "dropped", "kind": "secrets"},
                        {"action": "resolve", "source": "dropped", "kind": "filament", "name": "Nope"},
                        {"action": "write", "source": "dropped", "kind": "filament"}):
            self.assertEqual(self.post(**payload)[0], 400)


if __name__ == "__main__":
    unittest.main()


class Edit(unittest.TestCase):
    def setUp(self):
        from tools import profile_edit
        self.edit = profile_edit
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.system = self.root / "system"
        self.mine, self.backups, self.exports = self.root / "mine", self.root / "backups", self.root / "exports"
        orca(self.system, "Base PLA", nozzle_temperature=["210"], hot_plate_temp=["60"], filament_colour=["#fff", "#000"])
        orca(self.system, "Base printer", kind="machine", machine_start_gcode="G28\nM4899 T3", nozzle_diameter=["0.4"])
        orca(self.system, "Base process", kind="process", layer_height="0.2")
        (self.system / "Bundle.ini").write_text(BUNDLE)

    def lib(self):
        return self.edit.library([self.system], self.mine)

    def save(self, family, kind, name, parent=None, changes=None, model="m5"):
        return self.edit.save(self.lib(), family, kind, name, parent, changes, model, self.mine, self.backups)

    def test_create_then_edit_keeps_unknown_keys_and_backs_up(self):
        path = self.save("orca", "filament", "My PLA", "Base PLA", {"nozzle_temperature": "215", "pressure_advance": "0.04"})
        self.assertEqual(path, self.mine / "orca/filament/My PLA.json")
        data = json.loads(path.read_text())
        self.assertEqual((data["inherits"], data["nozzle_temperature"], data["pressure_advance"], data["from"],
                          data["filament_settings_id"]), ("Base PLA", ["215"], "0.04", "User", ["My PLA"]))
        data["some_future_key"] = ["kept"]
        path.write_text(json.dumps(data))
        self.save("orca", "filament", "My PLA", None, {"nozzle_temperature": None, "hot_plate_temp": "65"})
        after = json.loads(path.read_text())
        self.assertEqual((after["some_future_key"], after["hot_plate_temp"], "nozzle_temperature" in after,
                          after["pressure_advance"], after["inherits"]), (["kept"], ["65"], False, "0.04", "Base PLA"))
        self.assertEqual(len(list(self.backups.iterdir())), 1)
        self.assertEqual(json.loads(next(self.backups.iterdir()).read_text())["nozzle_temperature"], ["215"])
        flat = profiles.resolve(self.lib(), "filament", "My PLA")
        self.assertEqual((flat["values"]["nozzle_temperature"], flat["values"]["hot_plate_temp"]["source"]),
                         ({"value": ["210"], "source": "Base PLA"}, "My PLA"))
        self.assertEqual(self.edit.owned("filament", self.mine), {"orca": ["My PLA"], "prusa": []})
        self.assertFalse((path.parent / ".staging").exists())

    def test_refusals_write_nothing(self):
        for args in (("orca", "filament", "My PLA", "Base PLA", {"nozzle_temperature": "300"}),     # above the M5 limit
                     ("orca", "filament", "My PLA", "Base PLA", {"hot_plate_temp": "120"}),
                     ("orca", "filament", "My PLA", "Missing", {}),
                     ("orca", "filament", "My PLA", None, {}),
                     ("orca", "filament", "Base PLA", "Base PLA", {}),                               # name taken
                     ("orca", "filament", "../escape", "Base PLA", {}),
                     ("orca", "filament", "a/b", "Base PLA", {}),
                     ("orca", "filament", ".hidden", "Base PLA", {}),
                     ("orca", "filament", "My PLA", "Base PLA", {"Bad Key": "1"}),
                     ("orca", "filament", "My PLA", "Base PLA", {"inherits": "Other"}),
                     ("orca", "filament", "My PLA", "Base PLA", {"name": "Other"}),
                     ("orca", "filament", "My PLA", "Base PLA", {"nozzle_temperature": 215}),
                     ("orca", "filament", "My PLA", "Base PLA", {"filament_colour": "#abc"}),        # several values
                     ("prusa", "filament", "My PLA", "Base PLA", {}),                                # other slicer's parent
                     ("prusa", "filament", "My PETG", "Test PLA", {"temperature": "270"}),
                     ("prusa", "filament", "My PETG", "Test PLA", {"start_filament_gcode": "a\nb"}),
                     ("cura", "filament", "My PLA", "Base PLA", {}),
                     ("orca", "secrets", "My PLA", "Base PLA", {})):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.save(*args)
        self.assertFalse(self.mine.exists() and [p for p in self.mine.rglob("*") if p.is_file()])
        self.assertFalse(self.backups.exists())
        self.save("orca", "filament", "Hot", "Base PLA", {"nozzle_temperature": "300"}, model="m5c")   # fine on an M5C

    def test_orca_filament_export_round_trip(self):
        self.save("orca", "filament", "My PLA", "Base PLA", {"nozzle_temperature": "215"})
        out = self.edit.export_orca_filament("My PLA", self.mine, self.exports)
        self.assertEqual(out.name, "My PLA.orca_filament")
        with zipfile.ZipFile(out) as archive:
            self.assertEqual(sorted(archive.namelist()), ["Anker/My PLA.json", "bundle_structure.json"])
            structure = json.loads(archive.read("bundle_structure.json"))
            archive.extractall(self.root / "unpacked")
        self.assertEqual((structure["bundle_type"], structure["filament_name"], structure["printer_vendor"]),
                         ("filament config bundle", "My PLA", [{"vendor": "Anker", "filament_path": ["Anker/My PLA.json"]}]))
        self.assertTrue(structure["bundle_id"].startswith("offline_My PLA_"))
        again = profiles.resolve(profiles.load([self.system, self.root / "unpacked/Anker"]), "filament", "My PLA")
        self.assertEqual(again["values"], profiles.resolve(self.lib(), "filament", "My PLA")["values"])
        with self.assertRaises(ValueError):
            self.edit.export_orca_filament("Base PLA", self.mine, self.exports)

    def test_orca_printer_export_carries_your_other_presets(self):
        self.save("orca", "machine", "My M5", "Base printer", {"nozzle_diameter": "0.6"})
        self.save("orca", "filament", "My PLA", "Base PLA", {})
        self.save("orca", "process", "My 0.20", "Base process", {"layer_height": "0.24"})
        out = self.edit.export_orca_printer("My M5", self.mine, self.exports)
        with zipfile.ZipFile(out) as archive:
            structure = json.loads(archive.read("bundle_structure.json"))
            self.assertEqual(sorted(archive.namelist()), ["bundle_structure.json", "filament/My PLA.json",
                                                          "printer/My M5.json", "process/My 0.20.json"])
            self.assertEqual(json.loads(archive.read("printer/My M5.json"))["nozzle_diameter"], ["0.6"])
            self.assertEqual(json.loads(archive.read("process/My 0.20.json"))["layer_height"], "0.24")
        self.assertEqual((structure["bundle_type"], structure["printer_preset_name"], structure["printer_config"],
                          structure["filament_config"], structure["process_config"]),
                         ("printer config bundle", "My M5", ["printer/My M5.json"], ["filament/My PLA.json"],
                          ["process/My 0.20.json"]))

    def test_prusa_bundle_export_is_flat_and_round_trips(self):
        with self.assertRaises(ValueError):
            self.edit.export_prusa_bundle(self.lib(), self.mine, self.exports)
        path = self.save("prusa", "filament", "My PLA", "Test PLA", {"temperature": "215", "bed_temperature": "65"})
        self.assertEqual(path, self.mine / "prusa/filament/My PLA.ini")
        self.save("prusa", "process", "My 0.20", "0.20 Test", {"perimeter_speed": "50"})
        out = self.edit.export_prusa_bundle(self.lib(), self.mine, self.exports)
        text = out.read_text()
        self.assertNotIn("inherits", text)
        again = profiles.load([out])
        self.assertEqual(again.names(), {"machine": [], "process": ["My 0.20"], "filament": ["My PLA"]})
        want = profiles.resolve(self.lib(), "filament", "My PLA")["values"]
        got = profiles.resolve(again, "filament", "My PLA")["values"]
        self.assertEqual({k: v["value"] for k, v in got.items()}, {k: v["value"] for k, v in want.items()})
        self.assertEqual((got["temperature"]["value"], got["fan_always_on"]["value"]), ("215", "1"))


class EditRoute(Route):
    test_sources_list_resolve_and_diff = None           # covered by Route

    def test_save_and_export_over_http(self):
        from tools import profile_edit
        root = Path(profiles.sources()[0]["paths"][0]).parents[1]
        saved = profile_edit.MINE, profile_edit.BACKUPS, profile_edit.EXPORTS
        profile_edit.MINE, profile_edit.BACKUPS, profile_edit.EXPORTS = (
            root / "data/profiles/mine", root / "data/profile-backups", root / "data/exports")
        self.addCleanup(lambda: [setattr(profile_edit, n, v) for n, v in zip(("MINE", "BACKUPS", "EXPORTS"), saved)])
        base = dict(source="dropped", kind="filament")
        status, got = self.post(action="save", family="orca", name="Mine", parent="Child",
                                changes={"nozzle_temperature": "212"}, model="m5", **base)
        self.assertEqual((status, got), (200, {"saved": "Mine.json", "folder": "your Unanchored data folder (profiles/mine)"}))
        status, got = self.post(action="list", **base)
        self.assertEqual((got["names"], got["mine"]), (["Base", "Child", "Mine"], {"orca": ["Mine"], "prusa": []}))
        status, got = self.post(action="resolve", name="Mine", **base)
        self.assertEqual((got["mine"], got["chain"], got["values"][0]["value"], got["values"][0]["fixed"]),
                         (True, ["Mine", "Child", "Base"], "212", False))
        self.assertEqual(self.post(action="resolve", name="Child", **base)[1]["mine"], False)
        self.assertEqual(self.post(action="save", family="orca", name="Mine", changes={"nozzle_temperature": "400"},
                                   **base)[0], 400)
        self.assertEqual(self.post(action="export", format="orca", name="Mine", **base),
                         (200, {"exported": "Mine.orca_filament", "folder": "your Unanchored data folder (exports)"}))
        self.assertTrue((root / "data/exports/Mine.orca_filament").is_file())
        self.assertEqual(self.post(action="export", format="orca", name="Child", **base)[0], 400)
        self.assertEqual(self.post(action="export", format="prusa", **base)[0], 400)
        self.assertEqual(self.post(action="export", format="orca", name="Mine", source="dropped", kind="process")[0], 400)
