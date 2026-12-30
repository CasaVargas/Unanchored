"""Desktop shell configuration: static checks only. No build, no window, no network."""
import io
import json
from pathlib import Path
import plistlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from unittest import TestCase, skipUnless
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop/scripts"))
import check_windows  # noqa: E402
import licences  # noqa: E402
import package_steps  # noqa: E402
import package_windows  # noqa: E402
import rust_notices  # noqa: E402
import sign_windows  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TAURI = ROOT / "desktop/src-tauri"
PACKAGE = ROOT / "desktop/scripts/package_macos.sh"
NOTICES = ROOT / "desktop/scripts/rust_notices.py"
ON_MAC = sys.platform == "darwin" and shutil.which("cc") is not None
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
        self.assertIn('"xdg-open"', main)
        # neither the browser nor the core gets the AppImage's own environment
        self.assertIn("appimage::clean(&mut cmd)", main)
        self.assertIn("appimage::clean(&mut cmd)", (TAURI / "src/core.rs").read_text())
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
                 'sign_app "$APP"', "check_bundle.py", "--self-test", "hdiutil create",
                 "notarytool submit", "stapler staple", "stapler validate"]
        places = []
        for step in steps:
            self.assertIn(step, code)
            places.append(code.index(step))
        self.assertEqual(places, sorted(places))
        self.assertTrue(PACKAGE.read_text().startswith("#!/bin/bash"))
        self.assertIn("set -euo pipefail", code)
        self.assertIn("-volname Unanchored", code)
        self.assertIn("-format UDZO", code)
        self.assertIn("macos-universal.dmg", code)
        self.assertIn("ln -s /Applications", code)
        self.assertIn("codesign --verify --deep --strict", code)
        self.assertIn("--output-format json", code)
        self.assertIn("Accepted", code)
        self.assertIn("notarytool log", code)
        self.assertIn("spctl -a -vvv -t open --context context:primary-signature", code)
        self.assertIn("npm ci", code)
        self.assertNotIn("node_modules/@tauri-apps/cli ]", code)     # npm ci every run
        self.assertNotRegex(code, r"\bsed\b")
        self.assertTrue(os.access(PACKAGE, os.X_OK))

    def test_script_parses(self):
        # By its full path: Windows would start its own bash.exe (WSL) before Git's.
        bash = shutil.which("bash") or "bash"
        result = subprocess.run([bash, "-n", PACKAGE.as_posix()], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_no_secrets_in_script(self):
        text = PACKAGE.read_text()
        self.assertNotIn("Developer ID", script_code())
        self.assertNotIn("BEGIN", text)
        self.assertNotRegex(text, r"\.p8\b")
        self.assertNotRegex(text, r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-")
        # a team ID: ten capitals and digits with at least one digit
        self.assertNotRegex(text, r"\b(?=[A-Z0-9]*[0-9])[A-Z0-9]{10}\b")
        for value in re.findall(r"--sign\s+([^\s)]+)", script_code()):
            self.assertIn(value, ('-', '"$UNANCHORED_SIGN_IDENTITY"'))
        for name in ("UNANCHORED_SIGN_IDENTITY", "UNANCHORED_NOTARY_PROFILE",
                     "APPLE_API_KEY_PATH", "APPLE_API_KEY_ID", "APPLE_API_ISSUER",
                     "APPLE_ID", "APPLE_PASSWORD", "APPLE_TEAM_ID"):
            self.assertIn(name, text)
        # The org-wide Apple ID login, as the other CasaVargas Tauri apps use it.
        self.assertIn('--apple-id "$APPLE_ID" --password "$APPLE_PASSWORD" --team-id "$APPLE_TEAM_ID"',
                      script_code())

    def test_refuses_whitespace_in_build_paths(self):
        code = script_code()
        self.assertIn("contains whitespace", code)
        self.assertLess(code.index("contains whitespace"), code.index("RUSTFLAGS"))

    @skipUnless(cargo(), "needs cargo")
    def test_rust_notices_lists_crates(self):
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([str(d) for d in CARGO_DIRS] + [env.get("PATH", "")])
        result = subprocess.run([sys.executable, str(NOTICES), str(TAURI)], env=env,
                                capture_output=True, text=True, encoding="utf-8", timeout=600)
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
        self.assertIn("Licence texts", out)              # some crates ship no licence file
        self.assertIn("Mozilla Public License Version 2.0", out)


def fake_crate(root, name, files=()):
    folder = Path(root, name)
    folder.mkdir()
    (folder / "Cargo.toml").write_text("")
    for file in files:
        (folder / file).write_text(f"{file} of {name}\n")
    return str(folder / "Cargo.toml")


class LicenceTexts(TestCase):
    def test_crate_without_file_gets_canonical_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            packages = [
                {"name": "own", "version": "1.0.0", "license": "MIT", "license_file": None,
                 "authors": [], "manifest_path": fake_crate(tmp, "own", ["LICENSE-MIT"])},
                {"name": "bare", "version": "0.2.0", "license": "MIT OR Apache-2.0",
                 "license_file": None, "authors": ["Jane Doe <jane@example.org>"],
                 "manifest_path": fake_crate(tmp, "bare")},
            ]
            text, missing = rust_notices.render(packages)
        self.assertEqual(missing, ["bare 0.2.0"])
        bare = text[text.index("bare 0.2.0"):].split("\n=====", 1)[0]
        self.assertIn("Copyright (c) Jane Doe", bare)
        self.assertNotIn("jane@example.org", bare)
        self.assertIn("Permission is hereby granted", bare)
        appendix = text[text.index("Licence texts"):]
        self.assertIn("Apache License", appendix)
        self.assertEqual(text.count("TERMS AND CONDITIONS FOR USE"), 1)
        self.assertIn("LICENSE-MIT of own", text)

    def test_unknown_licence_without_file_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            packages = [{"name": "odd", "version": "1.0.0", "license": "Odd-1.0",
                         "license_file": None, "authors": [],
                         "manifest_path": fake_crate(tmp, "odd")}]
            with self.assertRaisesRegex(ValueError, "Odd-1.0"):
                rust_notices.render(packages)

    def test_spdx_ids(self):
        self.assertEqual(licences.spdx_ids("(MIT OR Apache-2.0) AND Zlib"),
                         ["MIT", "Apache-2.0", "Zlib"])
        self.assertEqual(licences.spdx_ids("BSD-3-Clause/MIT"), ["BSD-3-Clause", "MIT"])
        for spdx in ("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "Zlib", "0BSD",
                     "MPL-2.0", "bzip2-1.0.6", "blessing"):
            self.assertTrue(licences.text(spdx).strip())

    def write_wheel(self, site, name, metadata, files=None):
        info = Path(site, f"{name}.dist-info")
        info.mkdir(parents=True)
        (info / "METADATA").write_text(metadata)
        for rel, body in (files or {}).items():
            (info / rel).parent.mkdir(parents=True, exist_ok=True)
            (info / rel).write_text(body)

    def test_wheel_licences(self):
        with tempfile.TemporaryDirectory() as tmp:
            site, out = Path(tmp, "site"), Path(tmp, "out")
            self.write_wheel(site, "own-1.0", "Name: own\n", {"licenses/LICENSE": "own text"})
            self.write_wheel(site, "bare-2.0", "Name: bare\nAuthor: Ann Smith\nLicense: MIT\n")
            self.write_wheel(site, "apache-3.0", "Name: apache\nLicense: Apache 2.0\n"
                             "Classifier: License :: OSI Approved :: Apache Software License\n")
            notes = licences.wheel_licences(site, out)
            self.assertEqual((out / "own-1.0/LICENSE").read_text(), "own text")
            bare = (out / "bare-2.0/LICENSE.txt").read_text()
            self.assertIn("Copyright (c) Ann Smith", bare)
            self.assertIn("Permission is hereby granted", bare)
            self.assertIn("Apache License", (out / "apache-3.0/LICENSE.txt").read_text())
            self.assertEqual(len(notes), 2)
            self.write_wheel(site, "odd-1.0", "Name: odd\nLicense: Odd licence\n")
            with self.assertRaisesRegex(ValueError, "odd-1.0"):
                licences.wheel_licences(site, Path(tmp, "out2"))

    def test_licence_name_collision_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b, out = Path(tmp, "a"), Path(tmp, "b"), Path(tmp, "out")
            for folder in (a, b):
                folder.mkdir()
                (folder / "x-LICENSE.txt").write_text(folder.name)
            licences.copy_flat([a], out)
            with self.assertRaisesRegex(ValueError, "x-LICENSE.txt"):
                licences.copy_flat([b], out)

    def test_python_components(self):
        with tempfile.TemporaryDirectory() as tmp:
            python = Path(tmp, "python")
            dynload = python / "lib/python3.12/lib-dynload"
            dynload.mkdir(parents=True)
            (python / "lib/libpython3.12.dylib").write_text("")
            (dynload / "_ctypes.cpython-312-darwin.so").write_text("")
            (dynload / "_bz2.cpython-312-darwin.so").write_text("")
            text = licences.python_components(python)
        self.assertIn("libffi", text)
        self.assertIn("OpenSSL", text)
        self.assertIn("bzip2", text)
        self.assertIn("Julian R Seward", text)
        self.assertNotIn("mpdecimal", text)          # _decimal was not shipped
        self.assertNotIn("SQLite", text)
        self.assertNotRegex(text, r"\bTcl\b|\bTk\b")
        import check_bundle
        self.assertIn("python-components.txt", check_bundle.REQUIRED_LICENCES)


class BuildStamp(TestCase):
    def test_rebuild_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, src = Path(tmp, "runtime"), Path(tmp, "input.txt")
            src.write_text("one")
            self.assertEqual(package_steps.decide(out, [src]), "build")       # no output
            out.mkdir()
            self.assertEqual(package_steps.decide(out, [src]), "build")       # no stamp
            package_steps.stamp(out, [src])
            self.assertEqual(package_steps.decide(out, [src]), "reuse")
            self.assertEqual(package_steps.decide(out, [src], force=True), "build")
            src.write_text("two")
            self.assertEqual(package_steps.decide(out, [src]), "build")       # input changed
            with self.assertRaises(ValueError):
                package_steps.decide(out, [Path(tmp, "missing")])

    def test_script_stamps_inputs_and_forces_signed_builds(self):
        code = script_code()
        self.assertIn("package_steps.py\" decide", code)
        self.assertIn("package_steps.py\" stamp", code)
        self.assertIn("desktop.lock.json", code)
        self.assertRegex(code, r'force=.*UNANCHORED_SIGN_IDENTITY|UNANCHORED_SIGN_IDENTITY.*force')
        # decide's errors must stop the script: never inside a [ ] test
        self.assertNotRegex(code, r'\[ "\$\(decide')
        self.assertRegex(code, r'(?m)^runtime_plan="\$\(decide ')
        self.assertRegex(code, r'(?m)^tools_plan="\$\(decide ')
        for name in ("runtime_inputs", "tools_inputs"):
            block = code[code.index(name + "=("):]
            self.assertIn("tools/preserve.py", block[:block.index(")")])


# Real `codesign -dv --verbose=4` output of a notarized Developer ID app on this
# Mac (the authority name and Team ID replaced). Flags sit inside the
# CodeDirectory line; "Executable Segment flags=0x1" is not the code flags.
REAL_DV = """Executable=/Applications/Example.app/Contents/MacOS/Example
Identifier=com.example.app
Format=app bundle with Mach-O thin (arm64)
CodeDirectory v=20500 size=640 flags=0x10000(runtime) hashes=9+7 location=embedded
VersionPlatform=1
VersionMin=786432
VersionSDK=1703936
Hash type=sha256 size=32
CandidateCDHash sha256=ccb89179432ea4e4c90d7cc3333058eddc870a85
Hash choices=sha256
CMSDigestType=2
Executable Segment base=0
Executable Segment limit=16384
Executable Segment flags=0x1
Page size=4096
CDHash=ccb89179432ea4e4c90d7cc3333058eddc870a85
Signature size=9012
Authority=Developer ID Application: Example Corp (ABCDE12345)
Authority=Developer ID Certification Authority
Authority=Apple Root CA
Timestamp=Dec 9, 2026 at 1:13:26 AM
Notarization Ticket=stapled
Info.plist entries=39
TeamIdentifier=ABCDE12345
Runtime Version=26.0.0
Sealed Resources version=2 rules=13 files=3268
Internal requirements count=1 size=180
"""
NOTARIZED_APPS = ("/Applications/Visual Studio Code.app", "/Applications/Google Chrome.app",
                  "/Applications/Firefox.app", "/Applications/Slack.app")


STUB_CODESIGN = """#!/bin/sh
printf '%s\\n' "$*" >> "$CODESIGN_LOG"
case "$1" in
  -dv) sed "s/ABCDE12345/$STUB_TEAM/" "$STUB_DV" >&2 ;;
esac
exit 0
"""


@skipUnless(ON_MAC, "needs cc")
class SignFakeApp(TestCase):
    def make_app(self, tmp):
        source = Path(tmp, "main.c")
        source.write_text("int main(void) { return 0; }\n")
        app = Path(tmp, "Fake.app")
        targets = [app / "Contents/MacOS/unanchored", app / "Contents/Resources/bin/tool",
                   app / "Contents/Resources/python/lib/deep/mod.so"]
        for target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.check_call(["cc", "-arch", "arm64", "-arch", "x86_64",
                               "-mmacosx-version-min=12.0", "-o", str(targets[0]), str(source)])
        shutil.copy2(targets[0], targets[1])
        shutil.copy2(targets[0], targets[2])
        (app / "Contents/Resources/readme.txt").write_text("not code")
        (app / "Contents/Info.plist").write_bytes(
            plistlib.dumps({"CFBundleExecutable": "unanchored", "CFBundleIdentifier": "com.example.fake"}))
        stub = Path(tmp, "stub")
        stub.mkdir()
        (stub / "codesign").write_text(STUB_CODESIGN)
        (stub / "codesign").chmod(0o755)
        return app, stub

    def sign(self, tmp, identity, team="TEAMSTUB"):
        app, stub = self.make_app(tmp)
        log = Path(tmp, "codesign.log")
        dv = Path(tmp, "dv.txt")
        dv.write_text(REAL_DV)
        env = dict(os.environ, PATH=f"{stub}:{os.environ['PATH']}", CODESIGN_LOG=str(log),
                   STUB_TEAM=team, STUB_DV=str(dv), PYTHON=sys.executable)
        env.pop("UNANCHORED_SIGN_IDENTITY", None)
        if identity:
            env["UNANCHORED_SIGN_IDENTITY"] = identity
        result = subprocess.run([str(PACKAGE), "--sign-only", str(app)], env=env,
                                capture_output=True, text=True, timeout=120)
        calls = log.read_text().splitlines() if log.exists() else []
        return app, result, calls

    def test_identity_signs_inside_out_with_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, result, calls = self.sign(tmp, "Test Signer")
        self.assertEqual(result.returncode, 0, result.stderr)
        signs = [c for c in calls if c.startswith("--force")]
        targets = [c.rsplit(" ", 1)[1] for c in signs]
        self.assertEqual([Path(t).name for t in targets],
                         ["mod.so", "tool", "unanchored", "Fake.app"])
        for call in signs:
            self.assertIn("--options runtime --timestamp --sign Test Signer", call)
            self.assertNotIn("--deep", call)
        self.assertIn("--entitlements", signs[2])
        self.assertTrue(any(c.startswith("--verify --deep --strict") for c in calls))
        checked = [c for c in calls if c.startswith("-dv")]
        # each of the four, once per slice (codesign -dv shows only one slice)
        self.assertEqual(len(checked), 8)
        for arch in ("arm64", "x86_64"):
            self.assertEqual(sum(f"--arch {arch} " in c for c in checked), 4)
        self.assertGreater(calls.index(checked[0]), calls.index(signs[-1]))

    def test_ad_hoc_signs_plain(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, result, calls = self.sign(tmp, None)
        self.assertEqual(result.returncode, 0, result.stderr)
        signs = [c for c in calls if c.startswith("--force")]
        self.assertEqual(len(signs), 4)
        for call in signs:
            self.assertIn("--sign -", call)
            self.assertNotIn("--options runtime", call)
            self.assertNotIn("--deep", call)
        self.assertFalse([c for c in calls if c.startswith("-dv")])

    def test_signature_check_fails_without_team(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, result, calls = self.sign(tmp, "Test Signer", team="not set")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Team", result.stderr)


class SignatureCheck(TestCase):
    GOOD = REAL_DV

    def test_parse_real_output(self):
        self.assertEqual(package_steps.signature_problems({"a": self.GOOD, "b": self.GOOD}), [])
        no_runtime = self.GOOD.replace("flags=0x10000(runtime)", "flags=0x2(adhoc)")
        no_stamp = self.GOOD.replace("Timestamp=Dec 9, 2026 at 1:13:26 AM\n", "")
        other = self.GOOD.replace("TeamIdentifier=ABCDE12345", "TeamIdentifier=FGHIJ67890")
        problems = package_steps.signature_problems(
            {"a": self.GOOD, "b": no_runtime, "c": no_stamp, "d": other})
        self.assertTrue(any(p.startswith("b:") and "runtime" in p for p in problems))
        self.assertTrue(any(p.startswith("c:") and "timestamp" in p for p in problems))
        self.assertTrue(any("Team" in p for p in problems))
        self.assertFalse(any(p.startswith("a:") for p in problems))

    def test_segment_flags_are_not_code_flags(self):
        only_segment = self.GOOD.replace(
            "CodeDirectory v=20500 size=640 flags=0x10000(runtime) hashes=9+7 location=embedded\n", "")
        problems = package_steps.signature_problems({"x": only_segment})
        self.assertTrue(any("runtime" in p for p in problems))

    @skipUnless(sys.platform == "darwin" and any(Path(a).is_dir() for a in NOTARIZED_APPS),
                "needs a notarized app in /Applications")
    def test_real_notarized_app_passes(self):
        app = next(a for a in NOTARIZED_APPS if Path(a).is_dir())
        self.assertEqual(package_steps.check_signatures([app]), [])


WORKFLOW = ROOT / ".github/workflows/desktop-macos.yml"


def workflow_steps(workflow=WORKFLOW):
    """(name, text) for each step of a workflow's jobs."""
    steps, current = [], None
    in_steps = False
    for line in workflow.read_text().splitlines():
        if line == "    steps:":
            in_steps = True
        elif re.match(r"  \w", line):
            in_steps = False
        elif in_steps and line.startswith("      - "):
            current = [line]
            steps.append(current)
        elif in_steps and current is not None:
            current.append(line)
    out = []
    for lines in steps:
        text = "\n".join(lines)
        match = re.search(r'name:\s*"?([^"\n]+)"?', text)
        out.append((match.group(1) if match else "", text))
    return out


class MacosWorkflow(TestCase):
    def test_macos_workflow_pins(self):
        uses = re.findall(r"(?m)^\s*(?:-\s+)?uses:\s*(.*)$", WORKFLOW.read_text())
        self.assertTrue(uses)
        for value in uses:
            self.assertRegex(value, r"^\S+@[0-9a-f]{40}\s+#\s*v\d")

    def test_macos_workflow_permissions(self):
        text = WORKFLOW.read_text()
        self.assertRegex(text, r"(?m)^permissions:\n  contents: read\n")
        self.assertNotRegex(text, r"(?m)^\s+(contents: write|packages: write|id-token: write)")

    def test_macos_workflow_no_pull_request_target(self):
        self.assertNotIn("pull_request_target", WORKFLOW.read_text())

    def test_secrets_only_in_signing_steps(self):
        steps = workflow_steps()
        self.assertTrue(steps)
        using = [name for name, text in steps if "secrets." in text]
        self.assertEqual(len(using), 3, using)
        for name, text in steps:
            if "secrets." in text:
                self.assertTrue(name.startswith("Signing:"), name)
        self.assertNotIn("secrets.", WORKFLOW.read_text().split("    steps:")[0])
        # The gate: only v* tag pushes and manual runs, never a pull request.
        # Later steps need its output.
        gate = dict(steps)["Signing: check for secrets"]
        self.assertIn("if: github.event_name == 'workflow_dispatch' || "
                      "(github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v'))", gate)
        self.assertNotIn("pull_request", gate)
        # The shared CasaVargas org secrets, the same names Tauri reads.
        names = set(re.findall(r"secrets\.(\w+)", WORKFLOW.read_text()))
        self.assertEqual(names, {"APPLE_CERTIFICATE", "APPLE_CERTIFICATE_PASSWORD",
                                 "APPLE_ID", "APPLE_PASSWORD", "APPLE_TEAM_ID"})
        for name in ("Signing: import the certificate", "Signing: notary login"):
            self.assertIn("steps.signing.outputs.enabled == 'true'", dict(steps)[name])
        # Secret values go through env, never straight into a command line.
        for name, text in steps:
            for line in text.splitlines():
                if "secrets." in line:
                    self.assertRegex(line, r"^\s+[A-Z_0-9]+: \$\{\{ secrets\.\w+ \}\}$", name)

    def test_keychain_deleted_always(self):
        cleanup = dict(workflow_steps())["Signing: clean up"]
        self.assertIn("if: always()", cleanup)
        self.assertIn("security delete-keychain", cleanup)
        self.assertIn("signing.p12", cleanup)
        text = WORKFLOW.read_text()
        self.assertIn("chmod 600", text)
        self.assertIn("::add-mask::", text)
        self.assertNotIn("echo \"$APPLE_PASSWORD\"", text)

    def test_macos_workflow_runs_tests_before_packaging(self):
        names = [name for name, _ in workflow_steps()]
        self.assertLess(names.index("Unit tests"), names.index("Package the app"))
        self.assertLess(names.index("Rust tests"), names.index("Package the app"))
        self.assertLess(names.index("Verify the desktop snapshot"), names.index("Package the app"))


WINDOWS_WORKFLOW = ROOT / ".github/workflows/desktop-windows.yml"


class WindowsWorkflow(TestCase):
    def setUp(self):
        self.text = WINDOWS_WORKFLOW.read_text()
        self.steps = workflow_steps(WINDOWS_WORKFLOW)

    def test_pins_and_permissions(self):
        uses = re.findall(r"(?m)^\s*(?:-\s+)?uses:\s*(.*)$", self.text)
        self.assertTrue(uses)
        for value in uses:
            self.assertRegex(value, r"^\S+@[0-9a-f]{40}\s+#\s*v\d")
        self.assertRegex(self.text, r"(?m)^permissions:\n  contents: read\n")
        self.assertNotRegex(self.text, r"(?m)^\s+(contents: write|packages: write|id-token: write)")
        self.assertNotIn("pull_request_target", self.text)

    def test_secrets_only_in_signing_steps(self):
        using = [name for name, text in self.steps if "secrets." in text]
        self.assertEqual(using, ["Signing: check for secrets", "Signing: package the app and sign it"])
        self.assertEqual(self.text.count("secrets."), sum(t.count("secrets.") for _, t in self.steps))
        gate = dict(self.steps)["Signing: check for secrets"]
        self.assertIn("if: github.event_name == 'workflow_dispatch' || "
                      "(github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v'))", gate)
        self.assertNotIn("pull_request", gate)
        self.assertIn("if: steps.signing.outputs.enabled == 'true'",
                      dict(self.steps)["Signing: package the app and sign it"])
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", self.text)), set(sign_windows.NAMES))
        for name in using:
            for line in dict(self.steps)[name].splitlines():
                if "secrets." in line:
                    self.assertRegex(line, r"^\s+([A-Z_]+): \$\{\{ secrets\.\1 \}\}$")

    def test_checks_come_before_the_upload(self):
        names = [name for name, _ in self.steps]
        for before, after in (("Unit tests", "Package the app"), ("Rust tests", "Package the app"),
                              ("Verify the desktop snapshot", "Package the app"),
                              ("Package the app", "Install, open and uninstall the app"),
                              ("Install, open and uninstall the app", "Upload the installer")):
            self.assertLess(names.index(before), names.index(after))


class WindowsPackage(TestCase):
    def test_signing_settings_reach_only_the_signing_steps(self):
        with patch.dict(os.environ, {"AZURE_CLIENT_SECRET": "x", "KEPT": "y"}):
            env = package_windows.plain_env()
        self.assertNotIn("AZURE_CLIENT_SECRET", env)
        self.assertEqual(env["KEPT"], "y")

    def test_sign_command_only_when_signing(self):
        self.assertEqual(package_windows.tauri_config(False), {})
        command = package_windows.tauri_config(True)["bundle"]["windows"]["signCommand"]
        self.assertEqual(command["args"][-1], "%1")
        self.assertTrue(Path(command["args"][0]).is_file())

    def test_signing_names_what_is_missing(self):
        env = {name: "x" for name in sign_windows.NAMES}
        self.assertEqual(sign_windows.missing(env), [])
        env["AZURE_CLIENT_SECRET"] = ""
        self.assertEqual(sign_windows.missing(env), ["AZURE_CLIENT_SECRET"])

    def test_signing_library_must_match_its_checksum(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(sign_windows.urllib.request, "urlopen", return_value=io.BytesIO(b"other")):
            with self.assertRaisesRegex(ValueError, "Unexpected bytes"):
                sign_windows.library(tmp)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_installer_settings(self):
        config = json.loads((TAURI / "tauri.windows.conf.json").read_text())["bundle"]
        self.assertEqual(config["targets"], ["msi"])
        self.assertTrue((TAURI / "icons/icon.ico").read_bytes().startswith(b"\0\0\1\0"))


def pe(*dlls, machine=0x8664):
    """A small 64-bit Windows program that loads these DLLs."""
    table, names = b"", b""
    base, start = 0x1000, 0x1000 + 20 * (len(dlls) + 1)
    for dll in dlls:
        table += struct.pack("<IIIII", 0, 0, 0, start + len(names), 0)
        names += dll.encode() + b"\0"
    body = table + bytes(20) + names
    optional = struct.pack("<H", 0x20B) + bytes(110) + struct.pack("<IIII", 0, 0, base if dlls else 0, 40)
    header = (b"PE\0\0" + struct.pack("<HHIIIHH", machine, 1, 0, 0, 0, len(optional), 0) + optional
              + b".idata\0\0" + struct.pack("<IIII", len(body), base, len(body), 0x400) + bytes(16))
    return (b"MZ" + bytes(58) + struct.pack("<I", 64) + header).ljust(0x400, b"\0") + body


class WindowsLicences(TestCase):
    def test_components_follow_the_shipped_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("python.exe", "python312.dll", *(c[1] for c in licences.WINDOWS_PYTHON_COMPONENTS)):
                path = Path(tmp, name)
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"")
            text = licences.python_components(tmp)
            Path(tmp, "DLLs/_bz2.pyd").unlink()
            self.assertNotIn("bzip2 (", licences.python_components(tmp))
        for name, _, spdx, *_ in licences.WINDOWS_PYTHON_COMPONENTS:
            self.assertIn(f"{name} ({spdx})", text)
        self.assertIn("Visual C++ runtime", text)
        self.assertNotIn("macOS", text)


class WindowsCheck(TestCase):
    def app(self, tmp):
        app = Path(tmp)
        for name in check_windows.REQUIRED:
            path = app / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(pe("KERNEL32.dll") if name.endswith(".exe") else b"text")
        for name in (*check_windows.REQUIRED_LICENCES, "wheels/a/LICENSE"):
            path = app / "licenses" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("licence")
        return app

    def check(self, change):
        with tempfile.TemporaryDirectory() as tmp:
            app = self.app(tmp)
            change(app)
            return check_windows.check(app, builder=[b"C:\\Users\\Builder"])

    def test_a_good_app_passes(self):
        def shipped(app):
            (app / "python/python312.dll").write_bytes(pe("api-ms-win-crt-runtime-l1-1-0.dll"))
            (app / "python/python.exe").write_bytes(pe("python312.dll", "VERSION.dll"))
        self.assertEqual(self.check(shipped), [])

    def test_wheels_may_name_their_own_cargo_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = self.app(tmp)
            wheel = app / check_windows.WHEELS / "a.txt"
            wheel.parent.mkdir(parents=True)
            wheel.write_text("c:\\users\\ci\\.cargo d:\\checkout")
            problems = check_windows.check(app, [b"c:\\users\\ci\\.cargo", b"d:\\checkout"])
            self.assertEqual(len(problems), 1, problems)
            self.assertIn("checkout", problems[0])
            (app / "core/x.txt").write_text("c:\\users\\ci\\.cargo")
            self.assertEqual(len(check_windows.check(app, [b"c:\\users\\ci\\.cargo"])), 1)

    def test_problems_are_found(self):
        cases = {
            "loads libgcc_s_seh-1.dll": lambda a: (a / "bin/ffmpeg.exe").write_bytes(pe("libgcc_s_seh-1.dll")),
            "not a 64-bit x86": lambda a: (a / "bin/ffmpeg.exe").write_bytes(pe(machine=0xAA64)),
            "bin/ffmpeg.exe: not a Windows program": lambda a: (a / "bin/ffmpeg.exe").write_bytes(b"\x7fELF" * 99),
            "python/python.exe: missing": lambda a: (a / "python/python.exe").unlink(),
            "bytecode": lambda a: (a / "core/x.pyc").write_bytes(b"x"),
            "builder's path": lambda a: (a / "core/x.txt").write_text("from c:\\users\\builder\\src"),
            "mingw-w64-NOTICE.txt: missing": lambda a: (a / "licenses/mingw-w64-NOTICE.txt").unlink(),
            "cannot be read": lambda a: (a / "bin/ffmpeg.exe").write_bytes(pe("a.dll")[:80]),
        }
        for text, change in cases.items():
            with self.subTest(text):
                problems = self.check(change)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(text, problems[0])
