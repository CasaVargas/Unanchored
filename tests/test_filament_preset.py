import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest

from tools import filament_preset as f
from tools import preset_lint


class FilamentPreset(unittest.TestCase):
    def run_tool(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = f.main(list(argv))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_orca_and_prusa_presets_carry_only_given_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = self.run_tool(
                "Brand PLA Black (M5)", "--material", "pla", "--nozzle-temp", "215",
                "--bed-temp", "60", "--flow-ratio", "0.97", "--pressure-advance", "0.035",
                "--out", tmp)
            self.assertEqual(code, 0)
            orca = json.loads((Path(tmp) / "Brand PLA Black (M5).json").read_text())
            self.assertEqual(orca["inherits"], "Generic PLA @Anker")
            self.assertRegex(orca["version"], r"^\d+(\.\d+){1,3}$")
            self.assertEqual(orca["nozzle_temperature"], ["215"])
            self.assertEqual(orca["nozzle_temperature_initial_layer"], ["215"])
            self.assertEqual(orca["hot_plate_temp_initial_layer"], ["60"])
            self.assertEqual(orca["filament_flow_ratio"], ["0.97"])
            self.assertEqual(orca["pressure_advance"], ["0.035"])
            self.assertEqual(orca["enable_pressure_advance"], ["1"])
            self.assertNotIn("filament_retraction_length", orca)
            self.assertIn("Liberator M5 0.4 nozzle", orca["compatible_printers"])
            ini = (Path(tmp) / "Brand PLA Black (M5).ini").read_text()
            self.assertIn("inherits = Generic PLA/PLA+ @ANKER-CE", ini)
            self.assertIn("extrusion_multiplier = 0.97", ini)
            self.assertIn('M900 K0.035', ini)

    def test_firmware_limits_depend_on_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = self.run_tool("Hot", "--material", "pc", "--nozzle-temp", "280",
                                         "--out", tmp)
            self.assertEqual(code, 1)
            self.assertIn("outside 150..260", err)
            code, _, _ = self.run_tool("Hot", "--material", "pc", "--nozzle-temp", "280",
                                       "--printer", "m5c", "--out", tmp)
            self.assertEqual(code, 0)
            self.assertFalse((Path(tmp) / "Hot.ini").exists())  # no AMCE PC base

    def test_needs_a_value_and_sane_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_tool("x", "--material", "pla", "--out", tmp)[0], 2)
            code, _, err = self.run_tool("x", "--material", "pla", "--flow-ratio", "1.5",
                                         "--out", tmp)
            self.assertEqual(code, 1)
            self.assertIn("flow ratio", err)

    def test_name_follows_the_file_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_tool("Brand/PLA: red", "--material", "pla", "--flow-ratio", "0.97", "--out", tmp)
            path = Path(tmp) / "Brand_PLA_ red.json"
            self.assertEqual(json.loads(path.read_text())["name"], path.stem)
            self.assertEqual(preset_lint.lint(path)[0], [])

    def test_config_bundle_gives_a_complete_preset(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "bundle.ini"
            bundle.write_text("[filament:Generic PETG @AMCE]\nbed_temperature = 70\n"
                              "[filament:Generic PLA-PLA+ @AMCE]\nbed_temperature = 60\n"
                              "end_filament_gcode = \nextrusion_multiplier = 1\n"
                              'start_filament_gcode = "M900 K0.06 ; old\\nG92 E0"\n'
                              "temperature = 200\n[printer:X]\ntemperature = 1\n")
            code, _, _ = self.run_tool("Mine", "--material", "pla", "--nozzle-temp", "215",
                                       "--pressure-advance", "0.04", "--prusa-bundle", str(bundle),
                                       "--out", tmp)
            self.assertEqual(code, 0)
            ini = (Path(tmp) / "Mine.ini").read_text()
            self.assertNotIn("inherits", ini)
            self.assertIn("temperature = 215", ini)
            self.assertIn("bed_temperature = 60", ini)       # kept from the user's bundle
            self.assertIn("end_filament_gcode = \n", ini)
            self.assertIn('start_filament_gcode = "M900 K0.04 ; Mine\\nG92 E0"', ini)
            self.assertNotIn("K0.06", ini)
            self.assertEqual(preset_lint.lint(Path(tmp) / "Mine.ini", prusa=preset_lint.prusa_names(bundle))[0], [])
            code, _, err = self.run_tool("Mine", "--material", "tpu", "--nozzle-temp", "215",
                                         "--prusa-bundle", str(bundle), "--out", tmp)
            self.assertEqual(code, 1)
            self.assertIn("No filament for tpu", err)


class PresetLint(unittest.TestCase):
    def write(self, tmp, name, data):
        path = Path(tmp) / name
        path.write_text(data if isinstance(data, str) else json.dumps(data))
        return path

    def test_orca_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = {"type": "filament", "name": "A", "version": "2.5.3.0", "inherits": "Base",
                    "nozzle_temperature": ["215"], "compatible_printers": ["Anker M5 0.4 nozzle"]}
            problems, warnings = preset_lint.lint(self.write(tmp, "A.json", good))
            self.assertEqual(problems, [])
            self.assertIn("--orca-profiles", warnings[0])
            bad = dict(good, name="B", nozzle_temperature=[215], hot_plate_temp=["120"])
            del bad["version"]
            problems, _ = preset_lint.lint(self.write(tmp, "A.json", bad))
            text = " | ".join(problems)
            for part in ("version", "differs from the file name", "nozzle_temperature must be text",
                         "hot_plate_temp is above the M5 bed limit"):
                self.assertIn(part, text)
            hot = dict(good, nozzle_temperature=["290"])
            self.assertTrue(preset_lint.lint(self.write(tmp, "A.json", hot))[0])
            hot["compatible_printers"] = ["Anker M5C 0.4 nozzle"]
            self.assertEqual(preset_lint.lint(self.write(tmp, "A.json", hot))[0], [])

    def test_orca_parent_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            system = Path(tmp) / "system"
            system.mkdir()
            self.write(system, "Anker.json", {"filament_list": [{"name": "Base", "sub_path": "x"}],
                                              "machine_list": [{"name": "Anker M5 0.4 nozzle"}]})
            known = preset_lint.orca_names(system)
            preset = {"type": "filament", "name": "A", "version": "1.0", "inherits": "Base",
                      "compatible_printers": ["Anker M5 0.4 nozzle", "Gone"]}
            problems, warnings = preset_lint.lint(self.write(tmp, "A.json", preset), orca=known)
            self.assertEqual(problems, [])
            self.assertIn("'Gone' is not in the profile folder", warnings)
            preset["inherits"] = "Missing"
            self.assertIn("'Missing' is not in the profile folder",
                          preset_lint.lint(self.write(tmp, "A.json", preset), orca=known)[0])

    def test_prusa_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, "A.ini", "# note\ninherits = Generic PLA-PLA+ @AMCE\ntemperature = 270\n")
            problems, warnings = preset_lint.lint(path)
            self.assertIn("temperature is above the M5 nozzle limit of 260 °C", problems)
            self.assertIn("vendor bundle", warnings[0])
            problems, _ = preset_lint.lint(path, prusa={"Generic PLA-PLA+ @AMCE"})
            self.assertTrue(any("cannot inherit" in p for p in problems))
            self.assertTrue(preset_lint.lint(self.write(tmp, "B.ini", "[filament:x]\n"))[0])

    def test_shipped_presets_and_cli(self):
        root = Path(preset_lint.__file__).resolve().parents[1] / "profiles"
        shipped = sorted(root.glob("orcaslicer/*.json")) + sorted(root.glob("prusaslicer/*.ini"))
        self.assertGreaterEqual(len(shipped), 3)
        out = io.StringIO()
        with redirect_stdout(out):
            code = preset_lint.main([str(p) for p in shipped] + ["--json"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(set(json.loads(out.getvalue())), {str(p) for p in shipped})


if __name__ == "__main__":
    unittest.main()
