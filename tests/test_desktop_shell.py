"""Desktop shell configuration: static checks only. No build, no window, no network."""
import json
from pathlib import Path
import plistlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from unittest import TestCase, skipUnless

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop/scripts"))
import licences  # noqa: E402
import package_steps  # noqa: E402
import rust_notices  # noqa: E402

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
        result = subprocess.run(["bash", "-n", str(PACKAGE)], capture_output=True, text=True)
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
                     "APPLE_API_KEY_PATH", "APPLE_API_KEY_ID", "APPLE_API_ISSUER"):
            self.assertIn(name, text)

    def test_refuses_whitespace_in_build_paths(self):
        code = script_code()
        self.assertIn("contains whitespace", code)
        self.assertLess(code.index("contains whitespace"), code.index("RUSTFLAGS"))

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


STUB_CODESIGN = """#!/bin/sh
printf '%s\\n' "$*" >> "$CODESIGN_LOG"
case "$1" in
  -dv) printf 'Executable=%s\\nflags=0x10000(runtime)\\nTimestamp=1 Jan 2027\\nTeamIdentifier=%s\\n' "$3" "$STUB_TEAM" >&2 ;;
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
        stub = Path(tmp, "stub")
        stub.mkdir()
        (stub / "codesign").write_text(STUB_CODESIGN)
        (stub / "codesign").chmod(0o755)
        return app, stub

    def sign(self, tmp, identity, team="TEAMSTUB"):
        app, stub = self.make_app(tmp)
        log = Path(tmp, "codesign.log")
        env = dict(os.environ, PATH=f"{stub}:{os.environ['PATH']}", CODESIGN_LOG=str(log),
                   STUB_TEAM=team, PYTHON=sys.executable)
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
        self.assertEqual(len(checked), 4)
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
    GOOD = "flags=0x10000(runtime)\nTimestamp=1 Jan 2027\nTeamIdentifier=TEAMSTUB\n"

    def test_parse(self):
        self.assertEqual(package_steps.signature_problems({"a": self.GOOD, "b": self.GOOD}), [])
        no_runtime = self.GOOD.replace("0x10000(runtime)", "0x0(none)")
        no_stamp = self.GOOD.replace("Timestamp=1 Jan 2027\n", "")
        other = self.GOOD.replace("TEAMSTUB", "OTHERTEAM")
        problems = package_steps.signature_problems(
            {"a": self.GOOD, "b": no_runtime, "c": no_stamp, "d": other})
        self.assertTrue(any("b" in p and "runtime" in p for p in problems))
        self.assertTrue(any("c" in p and "timestamp" in p for p in problems))
        self.assertTrue(any("Team" in p for p in problems))
