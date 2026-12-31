# The Linux app

Unanchored for Linux is the [macOS app](desktop.md) on Linux: the same server
and dashboard, in one window. You do not need Python, Docker, Git or a
terminal. The server listens on this computer only (`127.0.0.1`) and is never
on your network.

**Status: early hardware check passed.** The connection, the camera and
**Monitor** worked with one M5, in the AppImage and the Arch package on
Manjaro. Every build also installs and opens the packages on clean systems. See
[What is untested](#what-is-untested).

## Install

You need a 64-bit Intel or AMD computer with glibc 2.35 or newer: Ubuntu 22.04,
Debian 12, Fedora 36, or anything later.

**Debian and Ubuntu:** install the `.deb`. It brings what it needs from your
system.

    sudo apt install ./Unanchored-<version>-linux-x64.deb

Then open **Unanchored** from your applications. `sudo apt remove unanchored`
removes it.

**Fedora:** install the `.rpm`. `sudo dnf remove unanchored` removes it.

    sudo dnf install ./Unanchored-<version>-linux-x64.rpm

**openSUSE:** the same `.rpm`. `sudo zypper remove unanchored` removes it.

    sudo zypper install --allow-unsigned-rpm ./Unanchored-<version>-linux-x64.rpm

**Arch and Manjaro:** install the Arch package. `sudo pacman -R unanchored`
removes it.

    sudo pacman -U ./Unanchored-<version>-linux-x64.pkg.tar.zst

**Other systems:** use the AppImage, one file that runs without installing.

    chmod +x Unanchored-<version>-linux-x64.AppImage
    ./Unanchored-<version>-linux-x64.AppImage

If it says that FUSE is missing, add `--appimage-extract-and-run` to the
second line.

The packages are not signed. The app never checks for updates.

## First run

Setup works as in [the macOS app](desktop.md#first-run), with one difference:
Linux does not ask before an app looks for devices on your network.

If you turn on the local broker and your system has a firewall, allow TCP port
8789 from your home network: the printer has to reach this computer there. With
`ufw`, and your own network's address:

    sudo ufw allow from 192.168.1.0/24 to any port 8789 proto tcp

## Data folder

Everything the app saves lives in:

    ~/.local/share/Unanchored

Or under `XDG_DATA_HOME`, if you set it. The folder is private to your user
(mode 0700). Nothing is written inside the app itself. Removing the app leaves
this folder. Delete it by hand to remove your printers, keys and history.
WebKitGTK keeps its files in `~/.local/share/com.casavargas.unanchored`.

To bring files over from a Git checkout, copy the ones listed in
[Moving from the repo's `data/`](desktop.md#moving-from-the-repos-data) into
that folder.

## What differs from the Mac

- **Slicing** uses CuraEngine from UltiMaker Cura's official AppImage. Keep it
  in `~/Downloads` or `~/Applications` and make it executable. Cura 5.14 needs
  glibc 2.38 (Ubuntu 24.04) or newer. Everything else works without Cura.
- **Timelapse videos** are VP9 in an `.mp4` file. Browsers and VLC play it,
  QuickTime does not. See [Timelapse](timelapse.md).

## What's inside

The same parts as [the macOS app](desktop.md#whats-inside), plus libvpx (BSD)
for VP9. The licences are in the app's `licenses` folder:
`/usr/lib/Unanchored/licenses`. Mosquitto and FFmpeg are
compiled for this app from the pinned, checksummed sources in
[`desktop.lock.json`](../desktop.lock.json).

The `.deb`, `.rpm` and Arch package hold the same files and use your system's
WebKitGTK and GTK. The AppImage brings its own, from Ubuntu 22.04, so it gets
their security fixes only when a new version of the app comes out. Use the
package for your system when there is one. Inside the AppImage,
`usr/lib/Unanchored/licenses/appimage-packages.txt` lists the exact versions
and `usr/share/doc` holds their licences. Their source packages are in
`Unanchored-<version>-linux-x64-sources.tar`, next to the AppImage.

To look inside an AppImage without running it, add `--appimage-extract`.

## What is untested

- **Other printers and networks.** The check covers one M5 on one network.
- **The `.deb` and `.rpm` with a real printer.** They hold the same app as the
  AppImage and the Arch package.
- **Print start and control are simulation only**, as in the rest of
  Unanchored.
- **The local broker with a real printer.**
- **A range of desktops and graphics cards.** The builds open the window on a
  pretend screen, without a graphics card.
- **ARM computers.** There is no build for them.

## Building it yourself

You need Docker, Git and Python 3. Everything else is in the build container,
an Ubuntu 22.04:

    python3 tools/preserve.py fetch data/snapshot
    python3 tools/preserve.py fetch data/desktop --lock desktop.lock.json
    docker build --pull -t unanchored-linux - < desktop/Dockerfile.linux
    docker run --rm --init --user "$(id -u):$(id -g)" -v "$PWD:/src" unanchored-linux

The script checks every program, library and licence, runs the app's
`--self-test`, and writes the packages and the sources to `dist`.

To install and open a package in a clean container, as CI does:

    docker run --rm -v "$PWD:/src:ro" debian:12 \
      /src/desktop/scripts/try_linux.sh /src/dist/Unanchored-<version>-linux-x64.deb
