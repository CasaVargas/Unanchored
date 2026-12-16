"""Create or verify an offline snapshot. Only fetch uses remote URLs."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "sources.lock.json"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def bundle_path(root, repo):
    return root / "repos" / (repo + ".bundle")


def export_path(root, name):
    return root / "exports" / (name + ".tar")


def export(stage, name, spec):
    """Archive selected paths of one commit without cloning the full history."""
    repo, sha = name.rsplit("@", 1)
    clone = stage / (repo + ".partial")
    # Lazy blob fetches can start auto gc in the background, which keeps
    # writing into .git while we clean up. Keep it off for this clone.
    quiet = ("gc.auto=0", "maintenance.auto=false")
    git("clone", "-q", *(a for c in quiet for a in ("--config", c)),
        "--filter=blob:none", "--no-checkout", f"https://github.com/{repo}.git", clone)
    git("-C", clone, "cat-file", "-e", sha + "^{commit}")
    out = stage / "export.tar"
    subprocess.check_call(["git", *(a for c in quiet for a in ("-c", c)), "-C", str(clone),
                           "archive", "--format=tar", "-o", str(out), sha, "--", *spec["paths"]])
    shutil.rmtree(clone, ignore_errors=True)   # inside fetch's temporary directory
    return out


def fetch(root, lock):
    root.mkdir(parents=True, exist_ok=True)
    if (root / "SHA256SUMS").exists():
        return verify(root, lock)
    with tempfile.TemporaryDirectory(dir=root) as temp:
        stage = Path(temp)
        for repo, sha in lock["sources"].items():
            out = bundle_path(root, repo)
            if out.exists():
                continue
            print("Mirroring", repo, flush=True)
            mirror = stage / (repo + ".git")
            git("clone", "-q", "--mirror", f"https://github.com/{repo}.git", mirror)
            git("-C", mirror, "cat-file", "-e", sha + "^{commit}")
            git("-C", mirror, "update-ref", "refs/heads/liberator-pinned/" + sha, sha)
            git("-C", mirror, "bundle", "create", stage / "tmp.bundle", "--all")
            out.parent.mkdir(parents=True, exist_ok=True)
            (stage / "tmp.bundle").replace(out)
        for name, expected in lock["assets"].items():
            out = root / "releases" / name
            if out.exists():
                continue
            repo, tag, file = name.rsplit("/", 2)
            url = f"https://github.com/{repo}/releases/download/{tag}/{file}"
            print("Downloading", name, flush=True)
            tmp = stage / "asset"
            with urllib.request.urlopen(url, timeout=120) as src, tmp.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            if digest(tmp) != expected:
                raise ValueError(f"Unexpected release bytes for {name}")
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp.replace(out)
        for name, spec in lock.get("exports", {}).items():
            out = export_path(root, name)
            if out.exists():
                continue
            print("Exporting", name, flush=True)
            tmp = export(stage, name, spec)
            if digest(tmp) != spec["sha256"]:
                raise ValueError(f"Unexpected export bytes for {name}")
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp.replace(out)
        shutil.copyfile(LOCK, root / LOCK.name)
        sums = verify(root, lock, sealing=True)
        (stage / "sums").write_text(sums)
        (stage / "sums").replace(root / "SHA256SUMS")


def verify(root, lock, sealing=False):
    paths = [root / LOCK.name]
    if json.loads(paths[0].read_text()) != lock:
        raise ValueError("Snapshot and checkout use different source locks")
    for name, expected in lock["assets"].items():
        path = root / "releases" / name
        if digest(path) != expected:
            raise ValueError(f"Release checksum mismatch for {name}")
        paths.append(path)
    for name, spec in lock.get("exports", {}).items():
        path = export_path(root, name)
        if digest(path) != spec["sha256"]:
            raise ValueError(f"Export checksum mismatch for {name}")
        with tarfile.open(path) as archive:
            names = archive.getnames()
        for wanted in spec["paths"]:
            if wanted == ".":           # whole commit; git archive drops the "./" prefix
                if not names:
                    raise ValueError(f"Export {name} is empty")
                continue
            if not any(n == wanted or n.startswith(wanted.rstrip("/") + "/") for n in names):
                raise ValueError(f"Export {name} lacks {wanted}")
        paths.append(path)
    for repo, sha in lock["sources"].items():
        path = bundle_path(root, repo)
        paths.append(path)
        with tempfile.TemporaryDirectory() as temp:
            git("-c", "protocol.allow=never", "-c", "protocol.file.allow=always",
                "clone", "-q", "--mirror", path, temp)
            git("-C", temp, "fsck", "--full", "--no-dangling")
            git("-C", temp, "cat-file", "-e", sha + "^{commit}")
    sums = "".join(f"{digest(p)}  {p.relative_to(root)}\n" for p in sorted(paths))
    if not sealing and sums != (root / "SHA256SUMS").read_text():
        raise ValueError("Snapshot checksum mismatch")
    extra = f" and {len(lock['exports'])} exports" if lock.get("exports") else ""
    print(f"Verified {len(lock['sources'])} Git restores, {len(lock['assets'])} assets{extra}")
    return sums


def use_lock(path):
    """Select the lock file. Each lock seals its own snapshot directory."""
    global LOCK
    LOCK = path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["fetch", "verify"])
    parser.add_argument("directory", type=Path, nargs="?", default=None)
    parser.add_argument("--lock", type=Path, default=LOCK,
                        help="source lock to use, e.g. extras.lock.json")
    args = parser.parse_args()
    use_lock(args.lock.resolve())
    if args.directory is None:
        args.directory = ROOT / ("data/snapshot" if LOCK.name == "sources.lock.json"
                                 else "data/" + LOCK.stem.split(".")[0])
    try:
        {"fetch": fetch, "verify": verify}[args.action](
            args.directory.resolve(), json.loads(LOCK.read_text()))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Preservation failed: {exc}\n")


if __name__ == "__main__":
    main()
