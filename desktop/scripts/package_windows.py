"""Package the Unanchored Windows app: an .msi installer for 64-bit Windows.

    package_windows.py [--lock-dir DIR] [--snapshot DIR] [--tools DIR] [--sign] [--rebuild]

Runs on Windows with Visual Studio's C++ tools, Rust, Node and Git. LOCK-DIR is
the sealed desktop snapshot (desktop.lock.json), default data/desktop. SNAPSHOT
is the sealed sources snapshot for the core, default data/snapshot. TOOLS is
what build_tools_windows.py wrote on Linux, default desktop/build/tools-windows.

--sign signs every program in the app and the installer; sign_windows.py says
which environment variables that needs. Without it nothing is signed, and
Windows SmartScreen warns when the installer is opened.

The Python runtime is reused only when its inputs have not changed. --sign and
--rebuild always build it again. Each step stops the script on failure. Writes
under desktop/build, the Tauri target folder and dist. Never contacts a printer.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import check_windows  # noqa: E402
import licences  # noqa: E402
import package_steps  # noqa: E402
import sign_windows  # noqa: E402

DESKTOP = ROOT / "desktop"
BUILD = DESKTOP / "build"
STAGE = BUILD / "stage"
TAURI = DESKTOP / "src-tauri"
TARGET = "x86_64-pc-windows-msvc"
RELEASE = TAURI / "target" / TARGET / "release"


def step(text):
    print(f"\n== {text}", flush=True)


def plain_env():
    """The environment without the signing settings. Only the steps that sign get those."""
    return {k: v for k, v in os.environ.items() if k.upper() not in sign_windows.NAMES}


def run(command, env=None, **kwargs):
    subprocess.run([str(c) for c in command], check=True, env=env or plain_env(), **kwargs)


def script(name, *args, **kwargs):
    run([sys.executable, SCRIPTS / name, *args], **kwargs)


def fresh(folder):
    """An empty place for a build output. Only folders under desktop/build."""
    if BUILD not in folder.parents:
        raise ValueError(f"Not a build folder: {folder}")
    if folder.exists():
        shutil.rmtree(folder)
    return folder


def programs(folder):
    return sorted(p for p in folder.rglob("*") if p.is_file() and check_windows.is_program(p))


def rust_flags(home, cargo, root):
    """Panic locations name source files. rustc applies the last matching mapping,
    so the most specific comes last. The unit separator allows spaces in a path."""
    pairs = ((home, "/home"), (cargo, "/cargo"), (root, "/unanchored"))
    return "\x1f".join(f"--remap-path-prefix={old}={new}" for old, new in pairs)


def tauri_config(sign):
    """Extra settings for this build. The bundler calls the command once per file it makes."""
    if not sign:
        return {}
    return {"bundle": {"windows": {"signCommand": {
        "cmd": sys.executable, "args": [str(SCRIPTS / "sign_windows.py"), "%1"]}}}}


def unpack(msi, folder):
    """The installer's files, without installing anything (an administrative install)."""
    folder.mkdir(parents=True)
    # msiexec reads its command line itself, so the quotes go around the value only.
    subprocess.run(f'msiexec /a "{msi}" /qn TARGETDIR="{folder}"', check=True, timeout=600)
    found = list(folder.rglob("unanchored.exe"))
    if len(found) != 1:
        raise ValueError(f"The installer holds {len(found)} copies of unanchored.exe")
    return found[0].parent


def self_test(app):
    result = subprocess.run([str(app / "unanchored.exe"), "--self-test"], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=120)
    print(result.stdout + result.stderr, flush=True)
    if result.returncode or "self-test ok" not in result.stdout:
        raise ValueError(f"self-test failed with exit code {result.returncode}")


def package(lock_dir, snapshot, tools, sign=False, rebuild=False):
    if sys.platform != "win32":
        raise ValueError("Runs on Windows only")
    if not (lock_dir / "desktop.lock.json").is_file():
        raise ValueError(f"no sealed desktop.lock.json in {lock_dir}")
    if not (tools / "bin/mosquitto.exe").is_file():
        raise ValueError(f"no tools in {tools}. Run build_tools_windows.py on Linux and copy its output there")
    absent = sign_windows.missing() if sign else []
    if absent:
        raise ValueError("--sign needs " + ", ".join(absent))
    npm = shutil.which("npm")
    if not npm:
        raise ValueError("npm not found. Install Node")
    version = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))["version"]

    step("1/8 stage the core")
    script("stage_core.py", "--snapshot", snapshot, "--out", fresh(BUILD / "core-stage"))

    step("2/8 Python runtime")
    runtime = BUILD / "runtime"
    inputs = [lock_dir / "desktop.lock.json", SCRIPTS / "build_runtime_windows.py",
              SCRIPTS / "build_runtime.py", ROOT / "tools/preserve.py",
              DESKTOP / "requirements-windows.txt", DESKTOP / "requirements-windows-build.txt"]
    if package_steps.decide(runtime, inputs, force=sign or rebuild) == "reuse":
        print(f"Reusing {runtime} (inputs unchanged)")
    else:
        script("build_runtime_windows.py", "--lock-dir", lock_dir, "--out", fresh(runtime))
        package_steps.stamp(runtime, inputs)

    step("3/8 assemble the stage")
    fresh(STAGE).mkdir(parents=True)
    shutil.copytree(BUILD / "core-stage/core", STAGE / "core")
    shutil.copytree(runtime / "python", STAGE / "python")
    shutil.copytree(tools / "bin", STAGE / "bin")
    script("licences.py", "assemble", STAGE / "licenses", "--python", STAGE / "python",
           "--from", BUILD / "core-stage/core/licenses", "--from", tools / "licenses")
    # The webview2-com-sys crate links Microsoft's loader in, without its licence file.
    (STAGE / "licenses/webview2-loader-LICENSE.txt").write_text(
        licences.render("BSD-3-Clause", "Microsoft Corporation"), encoding="utf-8")
    script("rust_notices.py", "--windows", TAURI, STAGE / "licenses/THIRD-PARTY-RUST.txt")

    if sign:
        step("4/8 sign the programs in the stage")
        sign_windows.sign(programs(STAGE))
    else:
        step("4/8 not signed (no --sign)")

    step("5/8 tauri build")
    env = dict(os.environ) if sign else plain_env()
    env.pop("RUSTFLAGS", None)
    cargo = env.get("CARGO_HOME") or Path.home() / ".cargo"
    env["CARGO_ENCODED_RUSTFLAGS"] = rust_flags(Path.home(), cargo, ROOT)
    bundles = RELEASE / "bundle/msi"
    if bundles.exists():
        shutil.rmtree(bundles)
    config = BUILD / "tauri.sign.json"
    config.write_text(json.dumps(tauri_config(sign)), encoding="utf-8")
    run([npm, "ci"], cwd=DESKTOP)
    run([npm, "run", "tauri", "build", "--", "--target", TARGET, "--bundles", "msi",
         "--config", config], cwd=DESKTOP, env=env)
    made = list(bundles.glob("*.msi"))
    if len(made) != 1:
        raise ValueError(f"expected one installer in {bundles}, found {len(made)}")

    step("6/8 unpack and check the installer")
    app = unpack(made[0], fresh(BUILD / "unpacked"))
    problems = check_windows.check(app)
    if problems:
        raise ValueError("the app has problems:\n" + "\n".join(problems))
    if sign:
        tool = sign_windows.signtool()
        unsigned = [str(p) for p in (*programs(app), made[0]) if not sign_windows.signed(tool, p)]
        if unsigned:
            raise ValueError("not signed:\n" + "\n".join(unsigned))
    print(f"Checked {len(programs(app))} programs, the licences and every file for build paths")

    step("7/8 self-test")
    self_test(app)

    step("8/8 keep the installer")
    msi = ROOT / "dist" / f"Unanchored-{version}-windows-x64.msi"
    msi.parent.mkdir(exist_ok=True)
    shutil.copy2(made[0], msi)
    print(f"{msi} ({msi.stat().st_size / 1e6:.0f} MB)")
    return msi


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lock-dir", type=Path, default=ROOT / "data/desktop")
    parser.add_argument("--snapshot", type=Path, default=ROOT / "data/snapshot")
    parser.add_argument("--tools", type=Path, default=BUILD / "tools-windows")
    parser.add_argument("--sign", action="store_true")
    parser.add_argument("--rebuild", action="store_true")
    args = parser.parse_args(argv)
    try:
        package(args.lock_dir.resolve(), args.snapshot.resolve(), args.tools.resolve(),
                args.sign, args.rebuild)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"package_windows: {error}")


if __name__ == "__main__":
    main()
