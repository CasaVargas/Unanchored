"""Write the licence notices for the Rust crates the desktop shell is built from.

    rust_notices.py CRATE-DIR [OUT]     default OUT: standard output

Reads `cargo metadata` for the macOS targets (arm64 and x86_64), walks the
dependency graph from the crate (normal and build dependencies, not dev) and
copies each crate's licence files from Cargo's local source cache. No paths of
the build machine appear in the output. Uses Cargo.lock as it is (--locked).
Writes only OUT. Never contacts a printer.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

TARGETS = ("aarch64-apple-darwin", "x86_64-apple-darwin")
CARGO_DIRS = (Path.home() / ".cargo/bin", Path("/opt/homebrew/opt/rustup/bin"))
LICENCE_PREFIXES = ("license", "licence", "copying", "notice", "copyright", "unlicense")
RULE = "=" * 72


def cargo():
    found = shutil.which("cargo")
    if found:
        return found
    for folder in CARGO_DIRS:
        if (folder / "cargo").is_file():
            return str(folder / "cargo")
    raise ValueError("cargo not found. Install Rust or add it to PATH.")


def metadata(crate_dir):
    command = [cargo(), "metadata", "--format-version", "1", "--locked",
               "--manifest-path", str(Path(crate_dir) / "Cargo.toml")]
    for target in TARGETS:
        command += ["--filter-platform", target]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise ValueError("cargo metadata failed: " + result.stderr.strip()[-2000:])
    return json.loads(result.stdout)


def shipped(meta):
    """Packages reachable from the root by normal or build dependencies, root excluded."""
    nodes = {node["id"]: node for node in meta["resolve"]["nodes"]}
    root = meta["resolve"]["root"]
    seen, todo = set(), [root]
    while todo:
        node = nodes[todo.pop()]
        for dep in node["deps"]:
            kinds = {kind["kind"] for kind in dep["dep_kinds"]}
            if kinds - {"dev"} and dep["pkg"] not in seen:
                seen.add(dep["pkg"])
                todo.append(dep["pkg"])
    seen.discard(root)
    packages = [p for p in meta["packages"] if p["id"] in seen]
    return sorted(packages, key=lambda p: (p["name"], p["version"]))


def licence_files(package):
    folder = Path(package["manifest_path"]).parent
    found = []
    if package.get("license_file"):
        found.append(folder / package["license_file"])
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.name.lower().startswith(LICENCE_PREFIXES) and path not in found:
            found.append(path)
    return [path for path in found if path.is_file()]


def notices(crate_dir):
    meta = metadata(crate_dir)
    packages = shipped(meta)
    missing = []
    parts = ["Third-party Rust crates in Unanchored",
             "",
             "The desktop shell is built from these crates (macOS, arm64 and x86_64).",
             "Each crate's licence files follow its name, version and licence.",
             f"{len(packages)} crates.", ""]
    for package in packages:
        licence = package.get("license") or "see licence file"
        parts += [RULE, f"{package['name']} {package['version']} ({licence})"]
        if package.get("repository"):
            parts.append(package["repository"])
        files = licence_files(package)
        if not files:
            missing.append(f"{package['name']} {package['version']}")
            parts.append("This crate has no licence file. Its licence is the one named above.")
        for path in files:
            text = path.read_text(encoding="utf-8", errors="replace").rstrip()
            parts += [f"---- {path.name} ----", text]
        parts.append("")
    return "\n".join(parts) + "\n", missing


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("crate_dir", type=Path)
    parser.add_argument("out", type=Path, nargs="?")
    args = parser.parse_args(argv)
    try:
        text, missing = notices(args.crate_dir)
    except (ValueError, OSError, KeyError) as error:
        sys.exit(f"Cannot write the Rust notices: {error}")
    for name in missing:
        print(f"note: {name} has no licence file", file=sys.stderr)
    if args.out is None:
        sys.stdout.write(text)
    else:
        tmp = args.out.with_name(args.out.name + ".tmp")
        tmp.write_text(text)
        os.replace(tmp, args.out)


if __name__ == "__main__":
    main()
