"""Which Ubuntu packages an AppImage took its libraries from, and their sources.

The AppImage holds WebKitGTK, GTK and what they need, copied from the machine that
built it. Their licences ask for the licence texts and, for the LGPL and GPL ones,
the source code of the exact versions. Reads dpkg's own lists. Only `download` uses
the network: Ubuntu's archive, through apt, which checks its signatures. Never
contacts a printer.
"""
from pathlib import Path
import shutil
import subprocess

DPKG = Path("/var/lib/dpkg/info")
LIBRARIES = "/usr/lib/x86_64-linux-gnu/"
# Not from a package: the app itself, in its own folder and as one program.
OURS = ("usr/lib/Unanchored/", "usr/bin/unanchored")
# Since Ubuntu merged these folders into /usr, dpkg's lists still name some files by the old path.
MERGED = ("/bin/", "/sbin/", "/lib/", "/lib64/")


def usr(path):
    return "/usr" + path if path.startswith(MERGED) else path


def owners(folder=DPKG):
    """Every installed file's package: {"/usr/lib/...": "libgtk-3-0:amd64"}."""
    found = {}
    for listing in sorted(Path(folder).glob("*.list")):
        for line in listing.read_text(encoding="utf-8").splitlines():
            found[usr(line)] = listing.name.removesuffix(".list")
    return found


def is_elf(path):
    with open(path, "rb") as stream:
        return stream.read(4) == b"\x7fELF"


def bundled(appdir, owned):
    """The packages the files in an AppDir come from: {package: [files]}. A program or
    library with no known package is an error: its source would be missing."""
    appdir = Path(appdir)
    by_name = {}
    for path, package in owned.items():
        by_name.setdefault(path.rsplit("/", 1)[1], []).append(package)
    found, unknown = {}, []
    for path in sorted((appdir / "usr").rglob("*")):
        rel = path.relative_to(appdir).as_posix()
        if path.is_symlink() or not path.is_file() or rel.startswith(OURS):
            continue
        # linuxdeploy puts every library straight into usr/lib.
        package = owned.get("/" + rel)
        if is_elf(path):
            package = package or owned.get(LIBRARIES + path.name)
            named = set(by_name.get(path.name, ()))
            if not package and len(named) == 1:
                package = named.pop()
            if not package:
                unknown.append(rel)
        if package:
            found.setdefault(package, []).append(rel)
    if unknown:
        raise ValueError("no Ubuntu package holds:\n" + "\n".join(unknown))
    return found


def versions(packages):
    """{package: (version, source package, source version)} of installed packages."""
    form = "${binary:Package}\t${Version}\t${source:Package}\t${source:Version}\n"
    text = subprocess.run(["dpkg-query", "--show", f"--showformat={form}", *packages],
                          capture_output=True, text=True, check=True).stdout
    found = {}
    for line in text.splitlines():
        name, *rest = line.split("\t")
        found[name if name in packages else name.split(":")[0]] = tuple(rest)
    return found


def listing(packages, known):
    """The version list for the app's licences folder."""
    lines = ["Ubuntu 22.04 packages in this AppImage", "",
             "WebKitGTK, GTK and the libraries they need, unchanged except for the folder they",
             "look in for each other. Each package's licence is in the AppImage under",
             "usr/share/doc/<package>/copyright. The licences that those files name by a path in",
             "/usr/share/common-licenses are in the folder common-licenses next to this list.",
             "The source packages are in the file that ends in -sources.tar, published next to",
             "the AppImage.", ""]
    for package in sorted(packages):
        version, source, source_version = known[package]
        lines.append(f"{package.split(':')[0]} {version} (source: {source} {source_version})")
        lines += [f"    {name}" for name in packages[package] if not name.startswith("usr/share/")]
    return "\n".join(lines) + "\n"


def licences(appdir, packages, docs=Path("/usr/share/doc")):
    """Put each package's copyright file where its users expect it."""
    for package in packages:
        name = package.split(":")[0]
        target = Path(appdir) / "usr/share/doc" / name / "copyright"
        if target.is_symlink() or target.exists():
            target.unlink()
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(docs / name / "copyright", target)


def download(known, out):
    """The source packages of these versions, from Ubuntu's archive, into out."""
    wanted = sorted({f"{source}={version}" for _, source, version in known.values()})
    try:
        subprocess.run(["apt-get", "source", "--download-only", "--only-source", "-qq", *wanted],
                       cwd=out, check=True)
    except subprocess.CalledProcessError as error:
        raise ValueError("Ubuntu's archive does not have every source package. When the build "
                         "image is old, build it again to get the current versions") from error
    for name in wanted:
        source, version = name.split("=")
        # A file name leaves out the epoch, the part before the colon.
        if not (Path(out) / f"{source}_{version.split(':')[-1]}.dsc").is_file():
            raise ValueError(f"no source package for {name}")
