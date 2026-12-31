"""Write the licence notices for the Rust crates the desktop shell is built from.

    rust_notices.py [--windows | --linux] CRATE-DIR [OUT]     default OUT: standard output

Reads `cargo metadata` for the macOS targets (arm64 and x86_64), or for
Windows or Linux, walks the
dependency graph from the crate (normal and build dependencies, not dev) and
copies each crate's licence files from Cargo's local source cache. A crate
without a licence file gets the canonical text of each licence it names (from
desktop/licences, with its authors as the copyright holders); a licence with no
canonical text is an error. No paths of the build machine appear in the output. Uses Cargo.lock as it is (--locked).
Writes only OUT. Never contacts a printer.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import licences  # noqa: E402

TARGETS = ("aarch64-apple-darwin", "x86_64-apple-darwin")
WINDOWS_TARGETS = ("x86_64-pc-windows-msvc",)
LINUX_TARGETS = ("x86_64-unknown-linux-gnu",)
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


def metadata(crate_dir, targets=TARGETS):
    command = [cargo(), "metadata", "--format-version", "1", "--locked",
               "--manifest-path", str(Path(crate_dir) / "Cargo.toml")]
    for target in targets:
        command += ["--filter-platform", target]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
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


def authors(package):
    names = [re.sub(r"\s*<[^>]*>", "", a).strip() for a in package.get("authors") or []]
    names = [n for n in names if n]
    return ", ".join(names) or f"the {package['name']} authors"


def render(packages, system="macOS, arm64 and x86_64"):
    """The notices text for these cargo metadata packages, and the crates without a licence file."""
    missing, appendix = [], []
    parts = ["Third-party Rust crates in Unanchored",
             "",
             f"The desktop shell is built from these crates ({system}).",
             "Each crate's licence files follow its name, version and licence.",
             "A crate that ships no licence file gets the standard text of its licence.",
             f"{len(packages)} crates.", ""]
    for package in packages:
        licence = package.get("license") or "see licence file"
        parts += [RULE, f"{package['name']} {package['version']} ({licence})"]
        if package.get("repository"):
            parts.append(package["repository"])
        files = licence_files(package)
        for path in files:
            text = path.read_text(encoding="utf-8", errors="replace").rstrip()
            parts += [f"---- {path.name} ----", text]
        if not files:
            missing.append(f"{package['name']} {package['version']}")
            ids = licences.spdx_ids(package.get("license"))
            if not ids:
                raise ValueError(f"{package['name']} {package['version']} has no licence file "
                                 "and names no licence")
            parts.append("This crate ships no licence file. Standard text of its licence:")
            for spdx in ids:
                licences.text(spdx)                     # fails when there is no canonical text
                if spdx in licences.TEMPLATED:
                    parts += [f"---- {spdx} ----", licences.render(spdx, authors(package)).rstrip()]
                else:
                    parts.append(f"---- {spdx}: see Licence texts at the end ----")
                    appendix.append(spdx)
        parts.append("")
    appendix = list(dict.fromkeys(appendix))
    if appendix:
        parts += [RULE, "Licence texts", ""]
        for spdx in appendix:
            parts += [RULE, spdx, "", licences.text(spdx).rstrip(), ""]
    return "\n".join(parts) + "\n", missing


def notices(crate_dir, windows=False, linux=False):
    if linux:
        return render(shipped(metadata(crate_dir, LINUX_TARGETS)), "Linux, x86_64")
    if windows:
        return render(shipped(metadata(crate_dir, WINDOWS_TARGETS)), "Windows, x86_64")
    return render(shipped(metadata(crate_dir)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("crate_dir", type=Path)
    parser.add_argument("out", type=Path, nargs="?")
    system = parser.add_mutually_exclusive_group()
    system.add_argument("--windows", action="store_true", help="The crates of the Windows app.")
    system.add_argument("--linux", action="store_true", help="The crates of the Linux app.")
    args = parser.parse_args(argv)
    try:
        text, missing = notices(args.crate_dir, args.windows, args.linux)
    except (ValueError, OSError, KeyError) as error:
        sys.exit(f"Cannot write the Rust notices: {error}")
    for name in missing:
        print(f"note: {name} has no licence file; used the standard text", file=sys.stderr)
    if args.out is None:
        sys.stdout.reconfigure(encoding="utf-8")     # Windows would use its own code page
        sys.stdout.write(text)
    else:
        tmp = args.out.with_name(args.out.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, args.out)


if __name__ == "__main__":
    main()
