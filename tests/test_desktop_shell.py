"""Desktop shell configuration: static checks only. No build, no window, no network."""
import json
from pathlib import Path
import plistlib
import os
import re
import shutil
import subprocess
import sys
from unittest import TestCase, skipUnless

ROOT = Path(__file__).resolve().parents[1]
TAURI = ROOT / "desktop/src-tauri"
PACKAGE = ROOT / "desktop/scripts/package_macos.sh"
NOTICES = ROOT / "desktop/scripts/rust_notices.py"
CARGO_DIRS = (Path.home() / ".cargo/bin", Path("/opt/homebrew/opt/rustup/bin"))


def cargo():
    found = shutil.which("cargo")
    if found:
        return found
    for folder in CARGO_DIRS:
        if (folder / "cargo").is_file():
            return str(folder / "cargo")
    return None


def script_code():
    """package_macos.sh without comments, so only commands count."""
    lines = []
    for line in PACKAGE.read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        lines.append(line)
    return "\n".join(lines)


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


class Packaging(TestCase):
    def test_package_script_order(self):
        code = script_code()
        steps = ["stage_core.py", "build_runtime.py", "build_tools.py", "rust_notices.py",
                 "tauri build -- --target universal-apple-darwin --bundles app",
                 "codesign --force", "check_bundle.py", "--self-test", "hdiutil create",
                 "notarytool submit", "stapler staple"]
        places = []
        for step in steps:
            self.assertIn(step, code)
            places.append(code.index(step))
        self.assertEqual(places, sorted(places))
        self.assertTrue(code.startswith("#!") or PACKAGE.read_text().startswith("#!/bin/bash"))
        self.assertIn("set -euo pipefail", code)
        self.assertIn("-volname Unanchored", code)
        self.assertIn("-format UDZO", code)
        self.assertIn("macos-universal.dmg", code)
        self.assertIn("codesign --verify --deep --strict", code)
        self.assertIn("spctl -a -vvv -t open --context context:primary-signature", code)
        self.assertNotRegex(code, r"\bsed\b")
        self.assertTrue(os.access(PACKAGE, os.X_OK))

    def test_no_secrets_in_script(self):
        text = PACKAGE.read_text()
        self.assertNotIn("Developer ID", script_code())
        self.assertNotIn("BEGIN", text)
        self.assertNotRegex(text, r"\.p8\b")
        self.assertNotRegex(text, r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-")
        # a team ID: ten capitals and digits with at least one digit
        self.assertNotRegex(text, r"\b(?=[A-Z0-9]*[0-9])[A-Z0-9]{10}\b")
        for value in re.findall(r"--sign\s+([^\s)]+)", script_code()):
            self.assertIn(value, ('-', '"$UNANCHORED_SIGN_IDENTITY"', '"$identity"',
                                  '"${sign[@]}"'))
        for name in ("UNANCHORED_SIGN_IDENTITY", "UNANCHORED_NOTARY_PROFILE",
                     "APPLE_API_KEY_PATH", "APPLE_API_KEY_ID", "APPLE_API_ISSUER"):
            self.assertIn(name, text)

    def test_signs_inside_out(self):
        code = script_code()
        signs = [m.start() for m in re.finditer(r"codesign --force", code)]
        self.assertGreaterEqual(len(signs), 3)
        resources = code.index("Contents/Resources")
        binary = code.index("Contents/MacOS/unanchored")
        entitlements = code.index("entitlements.plist")
        verify = code.index("codesign --verify")
        self.assertLess(resources, binary)
        self.assertLess(binary, verify)
        self.assertLess(entitlements, verify)
        # Developer ID: hardened runtime and a timestamp. Ad hoc: plain.
        self.assertIn('--options runtime --timestamp --sign "$UNANCHORED_SIGN_IDENTITY"', code)
        self.assertIn("--sign -", code)
        # deepest first: the Mach-O list is sorted by depth, longest path first
        self.assertIn("deepest", PACKAGE.read_text())

    @skipUnless(cargo(), "needs cargo")
    def test_rust_notices_lists_crates(self):
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([str(d) for d in CARGO_DIRS] + [env.get("PATH", "")])
        result = subprocess.run([sys.executable, str(NOTICES), str(TAURI)], env=env,
                                capture_output=True, text=True, timeout=600)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout
        match = re.search(r"(?m)^tauri 2\.\d+\.\d+ \((.*)\)$", out)
        self.assertTrue(match, "tauri is not listed")
        self.assertRegex(match.group(1), r"MIT|Apache-2\.0")
        section = out[match.start():].split("\n=====", 1)[0]
        self.assertRegex(section, r"Permission is hereby granted|Apache License")
        self.assertNotIn("unanchored 0.", out)          # the app itself is GPL, listed elsewhere
        self.assertNotIn(str(Path.home()), out)          # no builder paths in the bundle
        self.assertIn("serde ", out)
