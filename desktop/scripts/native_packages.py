"""The .rpm (Fedora, openSUSE) and Arch package of the Linux app, from the .deb's files.

package_linux.py calls this in the build container. All three packages hold the same
files; only the licence note is where each system keeps it. Reads and writes local
files only. Never contacts a printer or the network.
"""
from pathlib import Path
import shutil
import subprocess
import time

NAME = "unanchored"
LICENCE = f"usr/share/licenses/{NAME}/LICENSE"
# Arch names whole packages. For the .rpm, rpmbuild asks for each library the window
# program loads, which works on systems that name their packages differently.
ARCH_DEPENDS = ("dbus", "gcc-libs", "glibc>=2.35", "gtk3", "webkit2gtk-4.1", "xdg-utils")
# What the app brings itself is no business of the package manager: its Python's
# modules would become things that other packages can ask for.
SPEC = """\
%global __os_install_post %{{nil}}
%global debug_package %{{nil}}
%global _build_id_links none
%global _buildhost localhost
%global _binary_payload w19.zstdio
%global __requires_exclude_from ^/usr/lib/Unanchored/.*$
%global __provides_exclude_from ^/usr/lib/Unanchored/.*$

Name: {name}
Version: {version}
Release: 1
Summary: {summary}
License: AGPL-3.0-or-later
URL: {homepage}
Vendor: {publisher}
BuildArch: x86_64
Requires: libc.so.6(GLIBC_2.35)(64bit)
Requires: xdg-utils

%description
{description}

%install
cp -a {tree}/. %{{buildroot}}/

%files
%defattr(-,root,root,-)
/usr/bin/{name}
/usr/lib/Unanchored
/usr/share/applications/Unanchored.desktop
/usr/share/icons/hicolor/*/apps/{name}.png
/usr/share/licenses/{name}
"""


def run(command, **kwargs):
    subprocess.run([str(c) for c in command], check=True, **kwargs)


def tree(deb_root, out):
    """The files of the unpacked .deb, with the licence note where Fedora and Arch look for it."""
    shutil.copytree(Path(deb_root) / "usr", Path(out) / "usr", symlinks=True)
    note = Path(out) / LICENCE
    note.parent.mkdir(parents=True)
    shutil.move(Path(out) / f"usr/share/doc/{NAME}/copyright", note)
    shutil.rmtree(Path(out) / "usr/share/doc")
    return Path(out)


def fields(version, bundle):
    """What the packages say about themselves, from tauri.linux.conf.json's bundle part."""
    return {"name": NAME, "version": version, "summary": bundle["shortDescription"],
            "description": bundle["longDescription"], "homepage": bundle["homepage"],
            "publisher": bundle["publisher"]}


def rpm(files, about, work, out):
    work.mkdir(parents=True)
    spec = work / f"{NAME}.spec"
    spec.write_text(SPEC.format(**about, tree=files), encoding="utf-8")
    run(["rpmbuild", "-bb", "--quiet", "--define", f"_topdir {work}", spec])
    made = list((work / "RPMS").rglob("*.rpm"))
    if len(made) != 1:
        raise ValueError(f"expected one .rpm, found {len(made)}")
    shutil.copyfile(made[0], out)


def pkginfo(about, size, built):
    lines = [("pkgname", NAME), ("pkgbase", NAME), ("xdata", "pkgtype=pkg"),
             ("pkgver", f"{about['version']}-1"), ("pkgdesc", about["summary"]), ("url", about["homepage"]),
             ("builddate", built), ("packager", about["publisher"]), ("size", size), ("arch", "x86_64"),
             ("license", "AGPL-3.0-or-later"), *(("depend", name) for name in ARCH_DEPENDS)]
    return "".join(f"{key} = {value}\n" for key, value in lines)


def arch(files, about, out):
    """The archive that Arch's makepkg would make: the files, .PKGINFO and .MTREE, a list pacman checks."""
    size = sum(p.stat().st_size for p in files.rglob("*") if p.is_file() and not p.is_symlink())
    info, listing = files / ".PKGINFO", files / ".MTREE"
    info.write_text(pkginfo(about, size, int(time.time())), encoding="utf-8")
    owner = ("--uid", "0", "--gid", "0", "--uname", "root", "--gname", "root")
    run(["bsdtar", "-czf", listing.name, *owner, "--format=mtree",
         "--options=!all,use-set,type,uid,gid,mode,time,size,sha256,link", info.name, "usr"], cwd=files)
    run(["bsdtar", "--zstd", "--options=zstd:compression-level=19", "-cf", out, *owner,
         info.name, listing.name, "usr"], cwd=files)
    info.unlink()
    listing.unlink()
