import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest

from tools import filament_preset as f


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


if __name__ == "__main__":
    unittest.main()
