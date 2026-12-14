"""Desktop shell configuration: static checks only. No build, no window, no network."""
import json
from pathlib import Path
import plistlib
import re
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
TAURI = ROOT / "desktop/src-tauri"


class ShellStatic(TestCase):
    def test_shell_static(self):
        conf = json.loads((TAURI / "tauri.conf.json").read_text())
        self.assertEqual(conf["identifier"], "com.casavargas.unanchored")
        self.assertEqual(conf["productName"], "Unanchored")
        self.assertNotIn("updater", json.dumps(conf.get("plugins", {})).lower())
        self.assertIs(conf["bundle"]["createUpdaterArtifacts"], False)
        self.assertTrue(conf["app"]["security"]["csp"])
        self.assertIs(conf["app"].get("withGlobalTauri", False), False)
        window = conf["app"]["windows"][0]
        self.assertEqual((window["width"], window["height"]), (1280, 860))
        self.assertIs(window.get("resizable", True), True)
        self.assertEqual(window["url"], "index.html")
        resources = conf["bundle"]["resources"]
        self.assertEqual(sorted(resources.values()), ["bin/", "core/", "licenses/", "python/"])
        for source, target in resources.items():
            self.assertEqual(source, "../build/stage/" + target)

        capability = json.loads((TAURI / "capabilities/local.json").read_text())
        self.assertNotIn("remote", capability)
        self.assertEqual(capability["windows"], ["main"])
        self.assertEqual(sorted(capability["permissions"]),
                         ["allow-core-state", "allow-restart-core"])
        self.assertEqual(conf["app"]["security"]["capabilities"], ["local"])
        self.assertEqual([p.name for p in (TAURI / "capabilities").iterdir()], ["local.json"])

        plist = plistlib.loads((TAURI / "Info.plist").read_bytes())
        self.assertEqual(plist["LSMinimumSystemVersion"], "12.0")
        self.assertEqual(plist["NSLocalNetworkUsageDescription"],
                         "Unanchored looks for your printer on your local network.")
        entitlements = plistlib.loads((TAURI / "entitlements.plist").read_bytes())
        self.assertEqual(entitlements, {})

        cargo = (TAURI / "Cargo.toml").read_text()
        self.assertRegex(cargo, r'(?m)^tauri = \{ version = "=2\.\d+\.\d+"')
        self.assertNotIn("updater", cargo)
        self.assertTrue((TAURI / "Cargo.lock").is_file())

        package = json.loads((ROOT / "desktop/package.json").read_text())
        self.assertNotIn("dependencies", package)
        self.assertRegex(package["devDependencies"]["@tauri-apps/cli"], r"^2\.\d+\.\d+$")
        self.assertTrue((ROOT / "desktop/package-lock.json").is_file())

    def test_core_runs_without_shell(self):
        source = (TAURI / "src/core.rs").read_text()
        self.assertIn('"--exit-with-stdin"', source)
        self.assertIn('"127.0.0.1"', source)
        self.assertNotIn("--lan", source)
        self.assertNotRegex(source, r'Command::new\("(/bin/)?(ba|z)?sh"\)')
        # nothing blocking in setup: the core starts on its own thread
        main = (TAURI / "src/main.rs").read_text()
        setup = main[main.index(".setup("):]
        self.assertNotRegex(setup[:setup.index("\n        })")], r"Core::start\(")

    def test_window_and_build_guards(self):
        main = (TAURI / "src/main.rs").read_text()
        self.assertIn(".on_navigation(", main)
        self.assertIn(".on_new_window(", main)
        self.assertIn('"/usr/bin/open"', main)
        build = (TAURI / "build.rs").read_text()
        self.assertIn('#[path = "src/stage.rs"]', build)
        self.assertIn("Plan::Refuse", build)
        self.assertRegex((TAURI / "Cargo.toml").read_text(), r'(?m)^rust-version = "1\.80"$')

    def test_local_page_follows_design(self):
        page = (ROOT / "desktop/src/index.html").read_text()
        self.assertNotRegex(page, r"https?://(?!127\.0\.0\.1)")
        self.assertIn("restart_core", page)
        self.assertNotRegex(page, re.compile(r"@import|font-face", re.I))
