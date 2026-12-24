# The Windows app

Unanchored for Windows is the [macOS app](desktop.md) on Windows: the same
server and dashboard, in one window. You do not need Python, Docker, Git or a
terminal. The server listens on this PC only (`127.0.0.1`) and is never on your
network.

**Status: untested on hardware.** Every build installs the app on a clean
Windows machine, runs its self-test, opens the window and uninstalls it. It has
not been used with a real printer, or on an everyday PC. See
[What is untested](#what-is-untested).

## Install

1. Open `Unanchored-<version>-windows-x64.msi`.
2. Allow the change when Windows asks. The app installs for every user of the
   PC, in `C:\Program Files\Unanchored`.
3. Open **Unanchored** from the Start menu.

You need 64-bit Windows 10 or 11 on an Intel or AMD processor.

An installer that is not signed makes SmartScreen say "Windows protected your
PC". Select **More info**, then **Run anyway**, only if you got the file from
this project.

The window uses Microsoft's WebView2, which Windows 11 and most Windows 10 PCs
already have. If it is missing, the installer downloads it from Microsoft. That
is the only thing the installer downloads. The app never checks for updates.

## First run

Setup works as in [the macOS app](desktop.md#first-run), with one difference:
Windows does not ask before an app looks for devices on your network.

If you turn on the local broker, Windows Firewall asks whether `mosquitto.exe`
or `python.exe` may accept connections. Allow it on **private networks**: the
printer has to reach this PC on port 8789. Your home network must be set to
**Private** in Windows, or the printer stays blocked.

## Data folder

Everything the app saves lives in:

    %LOCALAPPDATA%\Unanchored

That is inside your own user folder, which other users of the PC cannot read.
Nothing is written inside the app itself. Uninstalling leaves this folder.
Delete it by hand to remove your printers, keys and history. WebView2 keeps its
cache in `%LOCALAPPDATA%\com.casavargas.unanchored`.

To bring files over from a Git checkout, copy the ones listed in
[Moving from the repo's `data/`](desktop.md#moving-from-the-repos-data) into
that folder.

## What differs from the Mac

- **Slicing** uses CuraEngine from an installed UltiMaker Cura, the newest one
  found in Program Files.
- **Timelapse videos** use Windows' own H.264 encoder. When a PC has none, the
  video is made in the older MPEG-4 format.

## What's inside

The same parts as [the macOS app](desktop.md#whats-inside), plus Microsoft's
Visual C++ runtime and WebView2 loader. The licences are in the app's
`licenses` folder. Mosquitto and FFmpeg are compiled for this app from the
pinned, checksummed sources in [`desktop.lock.json`](../desktop.lock.json). No
ready-made copies are downloaded.

## What is untested

- **No hardware check yet.** The app has not been run with a real M5.
- **Print start and control are simulation only**, as in the rest of
  Unanchored.
- **Windows 10 and 11 PCs.** The builds run on Windows Server 2025.
- **The firewall question.** Build machines do not show it.

## Building it yourself

It takes two steps, because Mosquitto and FFmpeg are compiled on Linux. On
Linux (WSL works), with `mingw-w64`, `cmake`, `make`, `nasm` and `perl`:

    python3 tools/preserve.py fetch data/desktop --lock desktop.lock.json
    python3 desktop/scripts/build_tools_windows.py

Then on Windows, with Visual Studio's C++ tools, Python 3.12, Rust, Node and
Git, and `desktop/build/tools-windows` copied over:

    git config --global core.autocrlf false
    python tools/preserve.py fetch data/snapshot
    python tools/preserve.py fetch data/desktop --lock desktop.lock.json
    python desktop/scripts/package_windows.py

Set `core.autocrlf` before you clone. The script checks every program, licence
and file, runs the app's `--self-test`, and writes
`dist/Unanchored-<version>-windows-x64.msi`.

With `--sign`, the programs and the installer are signed through
[Azure Artifact Signing](https://learn.microsoft.com/azure/artifact-signing/).
The settings come only from these environment variables. GitHub Actions reads
them from secrets with the same names, on `v*` tags and manual runs only:

| Variable | What it is |
|---|---|
| `AZURE_TENANT_ID` | The Microsoft Entra tenant |
| `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` | An app registration with the "Artifact Signing Certificate Profile Signer" role |
| `AZURE_SIGNING_ENDPOINT` | The signing account's address, for example `https://eus.codesigning.azure.net` |
| `AZURE_SIGNING_ACCOUNT` | The signing account's name |
| `AZURE_SIGNING_PROFILE` | The certificate profile's name |

Without all six, the build still works and the installer is not signed.
