<p align="center"><img src="docs/brand/icon-orange-256.png" width="120" height="120" alt="Unanchored icon: an inverted anchor drawn as a printer nozzle over three printed layers"></p>

# Unanchored

**Keep your AnkerMake M5 printing after the cloud is gone.**

Unanchored keeps a stock AnkerMake (now eufyMake) **M5** usable with no vendor
account, no vendor servers and no internet. It runs on your own computer and
talks to the printer over your LAN. Nothing here flashes or modifies firmware.
The printer stays stock.

![Unanchored's Print page in the dark theme, connected to a simulated M5](docs/img/print-dark.png)

*The Print page. This is the simulated M5 from the project's lab, not a real
printer.*

Free and open source under the AGPL-3.0 license. No account, no subscription, no
telemetry. The dashboard binds to `127.0.0.1`.

> **Status: experimental.** The LAN session and the live camera work on a
> stock M5. Starting, pausing and stopping a print, and the other printer
> controls, have only been tested in simulation. The honest state of every
> feature is in [What works today](#what-works-today).

**Current status** — Ten upstream source histories and 30 release assets have
passed offline recovery checks. On a stock M5, we verified a LAN session, live camera
frames and temperatures via optional vendor MQTT. Print start and control
have only been tested in simulation. The reference engine still uses vendor MQTT and HTTPS.
The connection tools have not been run against an M5C. M5C support is built in
simulation only and needs a tester: see [docs/m5c.md](docs/m5c.md). The G-code check,
presets and guides cover both models.

## Why

Anker paused the AnkerMake line in 2025. The printers still work, but they
lean on an app, an account and servers that nobody has promised to keep
running. Unanchored is for owners of an M5 or M5C who want to keep printing
after those are gone, including after a cold start or a replacement of the
host computer.

It does three jobs:

- **Preserves** the firmware, slicer profiles, protocol research and open
  source tools the printer depends on, pinned by commit and SHA-256 so the
  copy can be verified offline.
- **Helps you print well** with a G-code check, a filament preset generator, a
  print-quality guide and local failure detection. None of these need an
  account, and the first two need only Python.
- **Connects to the printer over your LAN** for setup, camera, monitoring and
  sending jobs. This part is experimental and Mac-first.

| | |
|---|---|
| ![The Library page: a sliced model drawn on an M5 bed, with a layer slider](docs/img/viewer-dark.png) | ![The Tinker page: temperature, fan, jog, bed levelling and the guarded console](docs/img/control-dark.png) |
| The G-code viewer and file library. It opens from disk with no server. | Tinker, with the guarded console. Simulation only so far. |

Both from the same simulated lab setup.

## Help wanted: a report from a real printer

The most useful thing anyone can add is a report from real hardware. If you
own an M5 or an M5C and can spare twenty minutes, each control has a short
manual checklist in its guide, and the list of what still needs a printer is in
[pain points](docs/pain-points.md#left-for-later-in-priority-order). M5C
support is built in simulation only and needs a tester: see
[docs/m5c.md](docs/m5c.md). Open an issue with what worked and what did not.

## The name

Formerly AnkerMake Liberator. "Anker" is German for anchor: this cuts the
printer loose. Some file names, settings keys and MQTT topics still say
`Liberator` so that existing setups keep working.

## Contents

- [What works today](#what-works-today)
- [Quick start](#quick-start)
- [The `M4899 T3` speed mode](#the-m4899-t3-speed-mode)
- [What is preserved](#what-is-preserved)
- [Tools](#tools)
- [Guides](#guides)
- Step by step: [slice, watch and print](#connect-watch-and-print-on-a-mac),
  [add an M5](#add-an-m5-on-a-mac), [dashboard](#open-the-dashboard),
  [monitor](#monitor-incoming-readings),
  [print quality](#print-quality-and-slicer-profiles),
  [preserve](#phase-0--preserve)
- [Development](#development) and [license](#license)

## What works today

| Without the vendor cloud | State |
|---|---|
| Offline archive of sources, firmware images and slicer profiles | Works. Verified offline |
| Check a sliced file against M5 or M5C firmware limits | Works. Not yet run on real slicer output from each slicer |
| Filament presets from your own calibration, for OrcaSlicer and PrusaSlicer | Works. Slicer import dialogs untested |
| Send from any slicer through the ankerctl OctoPrint-compatible API | Works, but the pinned ankerctl still uses vendor MQTT for status |
| Find a printer on the LAN and keep a local registry | Works on a stock M5 |
| Direct LAN session with the printer | Works on a stock M5, from a Mac and from Linux |
| Live camera in the browser | Works on a stock M5. First setup contacts the vendor once for keys. The setup page can now get the keys by vendor sign-in or by importing a file, and it backs them up. Sign-in has not been tried against the real vendor or a printer |
| Temperatures and progress | Verified through vendor MQTT. The local broker awaits a hardware check |
| Upload and start a print directly | Simulation only |
| Print-failure alerts from the camera | Model runs locally. Can pause a failing print through local MQTT if you turn that on. Tested with recorded frames, not yet on an M5 |
| macOS app: one window, no Python, Docker or Git | Built, with a self-test at every build. Not run with a printer. Intel and macOS 12 checked only by build checks. See [The macOS app](docs/desktop.md) |
| Windows app: the same window, as an `.msi` | Built, installed and opened by every build. Live status and the camera worked on one PC with one M5. See [The Windows app](docs/desktop-windows.md) |
| Linux app: the same window, as a `.deb`, `.rpm`, Arch package and AppImage | Built, installed and opened by every build. Live status and the camera worked in the AppImage and the Arch package on one PC with one M5. See [The Linux app](docs/desktop-linux.md) |
| Run on an Unraid server, behind an access token | Built. Unit tested only. Not run on Unraid, not run with a printer. See [Run on Unraid](docs/unraid.md) |
| Wi-Fi setup for a new or reset printer | Not possible yet. Needs the vendor app once. [Do not factory reset](docs/firmware-and-wifi.md#do-not-factory-reset) |
| Full firmware update offline | Not possible yet. Only motion controller images are published. Saving your own update package is [planned](docs/ota-capture.md) |
| Klipper conversion, firmware changes | Out of scope |

[Pain points](docs/pain-points.md) has the full survey of owner problems, the
open source answer for each and what is still open.

## Quick start

**On a Mac, the app is the easy way.** Open the DMG, drag Unanchored to
Applications and open it. It needs macOS 12 or later. See
[The macOS app](docs/desktop.md). Untested with a real printer.

**On Windows,** open the `.msi`. It needs 64-bit Windows 10 or 11. See
[The Windows app](docs/desktop-windows.md). Checked with one M5 so far.

**On Linux,** install the package for Debian, Ubuntu, Fedora, openSUSE or Arch,
or run the AppImage elsewhere. See [The Linux app](docs/desktop-linux.md). Checked with one M5 so
far.

From source, you need Python 3.10 or newer and Git. The first three steps need no printer,
no Docker and no Python packages.

1. **Get the code.**

       git clone https://github.com/CasaVargas/Unanchored.git
       cd Unanchored

2. **Make your offline archive while the downloads still exist.** This needs
   internet once, then verifies with none.

       python3 tools/preserve.py fetch
       python3 tools/preserve.py verify

   Copy `data/` to separate offline media. See [What is preserved](#what-is-preserved).

   Developers can run the whole app from one process with
   `python3 tools/serve.py` (add `--data DIR` for its state, `--port 0` for a free port).

3. **Check a sliced file before you print it.**

       python3 tools/gcode_check.py part.gcode --model m5     # or m5c

4. **Pick a slicer.** OrcaSlicer has M5 and M5C profiles built in and is the
   recommended choice. Follow [print quality](docs/print-quality.md) to
   calibrate, then import a host preset from [profiles](profiles/README.md).

5. **Connect the printer** (Mac). With the printer already on Wi-Fi,
   double-click **Start-Liberator.command** to [add it](#add-an-m5-on-a-mac),
   then **Start-Slicer.command** to [slice, watch and send](#connect-watch-and-print-on-a-mac).
   On other systems, [Liberator.html](Liberator.html) opens straight from disk
   as an offline G-code viewer.

**Run on Unraid.** A container image and template run the same server on
your home network behind an access token. See [Run on Unraid](docs/unraid.md).
Untested on a real Unraid server or printer.

An M5 also prints from a USB-C flash drive with no network at all. Steps are
in [firmware and Wi-Fi](docs/firmware-and-wifi.md#printing-with-no-network-at-all).
The M5C has no screen, so that route is M5 only.

## The `M4899 T3` speed mode

This is the most useful thing we found in the published firmware source, and
it is easy to miss.

In the published M5 firmware source, the printer boots into a slow legacy
motion mode: 250 mm/s and 2500 mm/s² limits
and the older pressure advance. The Anker command `M4899 T3` switches it to
600 mm/s and 6000 mm/s², S-curve acceleration and the newer pressure advance.
**The setting is not saved. It resets at every boot**, so it has to be sent at
the start of each print.

| Slicer profile | Sends `M4899 T3` |
|---|---|
| OrcaSlicer built-in Anker profiles | Yes |
| Ankermgmt PrusaSlicer community profiles (AMCE) | Yes |
| Cura built-in AnkerMake M5 and M5C definitions | No |
| Ankermgmt Cura community profile | No |
| eufyMake's own PrusaSlicer bundle (0.1.1) | No |

If your profile is in a "No" row, add this as the first line of the printer's
start G-code:

    M4899 T3

`tools/gcode_check.py` warns when a file starts printing without it. Calibrate
pressure advance after the command has run, because the firmware uses a
different algorithm in that mode. This comes from reading
`eufymake/eufyMake-Marlin`, and shipped firmware may differ from that source,
so confirm on your printer. Details are in
[print quality](docs/print-quality.md#machine-facts-that-slicers-get-wrong).

Related firmware facts: the M5 bed is 235 × 235 mm and the M5C bed is
220 × 220 mm, both 250 mm tall. The firmware refuses nozzle targets above
260 °C (M5) or 310 °C (M5C) and bed targets above 100 °C or 115 °C. Input
shaping is not built in, so `M593` is ignored.

## What is preserved

Each lock file pins exact commits and SHA-256 values and seals its own
directory, so adding one never invalidates another.

| Lock file | Fetch with | Contents |
|---|---|---|
| `sources.lock.json` | `python3 tools/preserve.py fetch` | Full Git history of ten repositories: both ankerctl Python forks, the Go remake, ankerctl-ng, the Ankermgmt protocol research and hardware documentation, eufyMake Marlin (M5 firmware source), the Ankermgmt PrusaSlicer and Cura profiles, and transwarp. Plus 30 release assets, including six Marlin firmware archives (v2.0.44 to v3.0.46) and the AMCE profile releases |
| `extras.lock.json` | `python3 tools/preserve.py fetch --lock extras.lock.json` | M5C Marlin source, eufyMake's PrusaSlicer vendor profiles, the AnkerMake Studio source and OrcaSlicer's Anker profiles (about 170 MB) |
| `slicers.lock.json` | `python3 tools/preserve.py fetch --lock slicers.lock.json` | OrcaSlicer 2.5.3 installers for macOS and Linux with the matching Anker profiles (about 570 MB). No Windows installer |

Run the same command with `verify` in place of `fetch` to check a snapshot
with no network. Never regenerate checksums to silence a failure.

Know the limits. The firmware archives hold only the motion controller image.
The printer's Linux system board is updated by a vendor over-the-air package
that is not published, so there is no full offline firmware update. GitHub
issues, Windows builds, Python package indexes and FFmpeg are not in the
snapshot. [Recovery instructions](docs/preservation.md) list the exact scope
and how to restore the reference source.

## Tools

Each tool is one Python file that runs with `python3 tools/<name>.py --help`.

**G-code check**, `tools/gcode_check.py`. Reads one local file and never
contacts the printer. It exits with 1 when the printer would refuse or crash
on the file: extrusion outside the bed, a Z move above 250 mm, a slicer bed
size that doesn't match the model (an M5 file on an M5C), or a temperature
above the firmware limit. It warns on a missing `M4899 T3`, `M593`, a
non-Marlin flavor and extrusion before heating. Add `--json` for the full
report.

**Filament presets**, `tools/filament_preset.py`. Turns your calibration
results into an OrcaSlicer preset and, where a community base exists, a
PrusaSlicer preset in `data/presets/`. Each one inherits the stock filament
profile and changes only the values you give. Values outside the firmware
limits are refused. No pre-tuned values are shipped.

    python3 tools/filament_preset.py "Brand PLA Black (M5)" --material pla \
      --nozzle-temp 215 --bed-temp 60 --flow-ratio 0.97 \
      --pressure-advance 0.035 --retraction-length 1.2 --max-volumetric-speed 14

PrusaSlicer can only inherit from an installed vendor bundle. If you imported
`AMCE_config_bundle.ini` instead, add `--prusa-bundle path/to/AMCE_config_bundle.ini`
and the tool writes a complete preset from the matching filament in your file.

**Preset check**, `tools/preset_lint.py`. Reads OrcaSlicer `.json` and
PrusaSlicer `.ini` presets and exits with 1 when a slicer would refuse or
misread one: no version, a value that is not text, a name that differs from
the file name, or a temperature above the firmware limit. Point it at your
slicer's profile folder to check that parent presets exist. The rules come
from reading slicer source. No slicer was run to confirm them.

    python3 tools/preset_lint.py data/presets/*.json data/presets/*.ini

**Failed-print watcher**, `tools/watch.py`. Scores camera frames with the
open source Obico model running in Docker on your own computer, and alerts you
when a print looks like spaghetti. It can run a command of your choice, such
as a desktop notification. It only alerts by default. With `--on-failing pause`
it also pauses the print through your local MQTT broker. The pause has been
tested in simulation, not yet on an M5. On a Mac, **Start-Watch.command** does
both steps below and asks whether to pause.

    docker compose -f compose.watch.yaml up -d --build
    python3 tools/watch.py --liberator --on-failing pause

The first build downloads about 200 MB of model weights, then runs offline.
Setup is in [failure detection](docs/failure-detection.md).

**Slicer host presets**, [profiles](profiles/README.md). OrcaSlicer and
PrusaSlicer presets that add the local upload host on top of each slicer's own
M5 or M5C profile. They contain no tuned print settings.

**Everything else.** `tools/preserve.py` builds and verifies the archive.
`tools/slicer.py`, `tools/local.py`, `tools/printer_link.py`, `tools/live.py`,
`tools/telemetry.py`, `tools/broker.py` and `tools/dashboard.py` are the LAN,
camera and monitoring pieces behind the Mac launchers described below.

## Guides

| Guide | Read it for |
|---|---|
| [Pain points](docs/pain-points.md) | What M5 and M5C owners run into, what Unanchored covers and what is still open |
| [Printer management research](docs/research-printer-management.md) | What a stock printer accepts over the LAN, firmware command support, risks and the roadmap. Research only, nothing built yet |
| [Rooted M5](docs/rooted-host.md) | Read real settings and the bed mesh straight from the motion board on a printer the owner rooted with M5-Open. Read-only, no flashing. Run on one M5 |
| [Firmware settings](docs/firmware-settings.md) | Single-value changes to probe Z offset, linear advance and X/Y limits, with a guarded save and a local log. No reading. Simulator only so far |
| [Files on the printer](docs/printer-files.md) | Listing onboard and USB files and starting one with a typed confirmation. Simulator only so far |
| [Design](docs/design.md) | How the dashboard should look: dark and light colours, layout and which panel lives on which page |
| [M5C support](docs/m5c.md) | What is built for the M5C, what is unknown, and a checklist for an M5C owner. Simulation only |
| [Home Assistant](docs/home-assistant.md) | Read-only sensors published to your own MQTT broker. No control |
| [Spools and print plan](docs/spools.md) | A filament ledger and a list of next prints. Never starts a print |
| [Timelapse](docs/timelapse.md) | Camera frames saved during a print and joined into a video. M5 only, untested on hardware |
| [Print history and notifications](docs/history.md) | A log of prints and optional macOS, ntfy, Gotify or webhook notices. Only while Monitor is on |
| [Calibration kit](docs/calibration.md) | Generated pressure advance, max flow and temperature tower prints. Untested on hardware |
| [Profile studio](docs/profile-studio.md) | Where each slicer setting comes from, what differs between two presets, and making and exporting your own |
| [File library](docs/file-library.md) | Stored G-code with the slicer's time, filament, layers and picture, the check result, Open and Delete |
| [Slicer upload](docs/slicer-setup.md) | Sending from OrcaSlicer or PrusaSlicer to Unanchored's own upload host, which stores and checks files and never prints |
| [Pause, resume and stop](docs/print-control.md) | What the three buttons send, why there is no emergency stop, the command form test, and the manual M5 checklist |
| [Bed levelling](docs/levelling.md) | Starting auto levelling, progress, why there is no mesh view, and the manual M5 checklist |
| [Live tuning](docs/tuning.md) | Speed and flow overrides, Z babystep, saving, what the numbers mean, and the manual M5 checklist |
| [Home and jog](docs/motion.md) | Home, jog and motors off from the dashboard, how position and print state are known, and the manual M5 checklist |
| [Temperature and fan](docs/control.md) | Nozzle, bed and fan from the dashboard, presets, Cooldown and the manual M5 checklist |
| [Console and macros](docs/console.md) | The guarded G-code console, unlock, saved macros, the probe report and the manual M5 checklist |
| [The macOS app](docs/desktop.md) | Install, first run, the data folder, moving from `data/`, licences and building it yourself. Untested with a printer |
| [The Windows app](docs/desktop-windows.md) | Install, first run, the firewall question, the data folder, signing and building it yourself |
| [The Linux app](docs/desktop-linux.md) | Install, first run, the data folder, licences and sources, and building it yourself |
| [Run on Unraid](docs/unraid.md) | The container, host names, access token, sign-in, camera keys and reverse proxies. Untested on Unraid |
| [Command safety](docs/safety.md) | Which commands Unanchored sends, confirms, or refuses, and the limits per model |
| [Print quality](docs/print-quality.md) | Slicer choice, calibration order, a symptom and fix table, clearing a clog |
| [Slicer setup](docs/slicer-setup.md) | Sending jobs from OrcaSlicer, PrusaSlicer or Cura |
| [Failure detection](docs/failure-detection.md) | Running the watcher |
| [Firmware and Wi-Fi](docs/firmware-and-wifi.md) | What can't be done offline yet, what to do now, USB-drive printing |
| [Preservation](docs/preservation.md) | Snapshot scope, verification and restore |
| [Local transport](docs/local.md), [stock M5](docs/stock-m5.md) | The direct LAN client and how the stock printer talks |
| [Telemetry](docs/telemetry.md) | Local MQTT, broker options and the live dashboard |
| [Offline test procedure](docs/offline.md) | Comparing the reference on an isolated LAN |

The sections below are the step-by-step instructions for each part.

## Connect, watch and print on a Mac

Double-click **Start-Slicer.command** with Python 3.10+. Leave Terminal open.
Slicing STL files needs UltiMaker Cura in /Applications (tested with Cura
5.14.1). On Linux, keep its official AppImage in Downloads, ~/Applications or
/opt and make it executable. Cura 5.14.1 needs glibc 2.38 or newer, so it does
not slice on Ubuntu 22.04 or Debian 12. Without Cura the server still starts
and **Slice STL** answers "Install UltiMaker Cura to slice here." The printer
setup page is also served at [/setup](http://127.0.0.1:4472/setup), with the
same checks as the Docker setup page. Slicing is tested on macOS and Linux only.
At [the local slicer](http://127.0.0.1:4472/) select **Slice STL**, choose a
trusted STL in millimeters, adjust layer height, line infill and supports,
then **Slice and preview**. Inspect layers and **Download G-code** before
leaving the preview. Ctrl-C stops the server. This launcher runs independently
of Docker. The standalone HTML and Docker viewers cannot run CuraEngine.

A single mesh is centered in its supplied orientation. Input and output
are each limited to 32 MiB, with a two-minute engine timeout and the preview
limits below. Files are processed in a temporary directory on this Mac.
For printer access, prepare the [local transport](docs/local.md) first.
With an empty native registry the launcher copies saved entries from the
running local Docker Compose service when available. Later edits are local
to data/printer-setup. To update an IP, use **Add or update M5** and confirm
the device. Use a trusted LAN. Discovery is not cryptographic authentication.

### Camera and monitoring

Install FFmpeg and prepare the [transport](docs/local.md) with
`requirements-workflow.txt` in place of `requirements-local.txt`.
With no profile, run **Setup-Camera.command** once for the US region.
This optional step uses the pinned ankerctl CLI to contact the vendor
and store a private profile in the Mac user's Application Support folder.
Do not share the profile. The app matches the saved device identity before
using its keys. The setup page can also sign in once or import a
default.json, and keeps the old file as a backup. See
[camera keys](docs/local.md#camera-keys). Read the [broker options](docs/telemetry.md#slicer-monitor).

- **Open camera** streams LAN video to this tab. Hiding the tab releases the
  camera. Close it before connecting or transferring. No recording is made.
- Choose **Vendor MQTT · Internet** and **Monitor** for vendor readings, or
  use **Broker setup → Start broker** for local MQTT. The printer needs
  separate DNS routing to send notices locally. No automatic vendor fallback. The camera
  works independently. Pause, resume and stop require a matching print state
  less than 60 seconds old, which Unanchored asks the printer for. There is no
  emergency stop. See the [print control guide](docs/print-control.md).
- **Bed levelling** appears once the monitor is subscribed. It replaces the
  saved mesh and is untested on a real M5. See the
  [levelling guide](docs/levelling.md).
- **Live tuning** appears once the monitor is subscribed. Speed, flow and Z
  babystep. One babystep ran on a real M5, nothing during a print. See the
  [tuning guide](docs/tuning.md).
- **Move** appears once the monitor is subscribed. Home and jog are refused
  during a print. Home and a Z jog ran on one real M5 from a script. See the
  [motion guide](docs/motion.md).
- **Temperature and fan** appears once the monitor is subscribed. Heating
  asks for confirmation. It is untested on a real M5. See the
  [control guide](docs/control.md).
- **Console** appears once the monitor is subscribed. Lines that heat, move
  or save ask first. Risky lines stay locked. Macros are saved on this
  computer. Typed sends and macros are untested on a real M5. See the
  [console guide](docs/console.md).
- The direct LAN session and slicer do not need an account.

### Send a job

The quick way: on the **Print** page, press **Print** next to a file in your
library and confirm **Bed is clear, start print**. Unanchored makes that file
the job, opens a LAN session and asks the M5 to start, in one go. Only files
that passed the G-code check can be printed this way. Stay with the machine.

The step-by-step way, from the Library and Settings pages:

1. Select the M5 and click **Connect**. This verifies identity, establishes
   a short session and closes it. The printer's idle state is unknown.
2. Slice and inspect the job. Only the latest server-generated slice is
   eligible for transfer. Existing G-code files are preview-only.
3. Reconnect after five minutes. Both send options can replace the previous
   upload. Back it up and verify the machine is idle and the bed is clear.
   **Transfer to M5** sends data only. Storage after disconnect is unverified.
4. **Send and print** uploads the slice and asks the M5 to start in the same
   session after data acknowledgment. It requires the checkbox and typing
   PRINT. Stay with the machine. Check it directly before retrying any failure.
   The printer may have acted even if a response was lost.

If Docker times out or a direct Python invocation reports no route to host,
launch via Terminal using `open Start-Slicer.command` and check macOS Local
Network permissions. This Mac completed an M5 session using that launch path.

This experimental preset uses Cura's M5 definition plus explicit CLI
settings for 1.75 mm PLA, 0.4 mm nozzle, 210 °C nozzle, 60 °C bed,
0.20 mm first layer and skirt. It does not load your Cura desktop settings.
The output has been tested with a generated cube, not a physical M5.
Check material, orientation, supports, and machine start/end commands before use.

## Add an M5 on a Mac

![Unanchored printer setup](Setup-preview.png)

Install [Docker Desktop for Mac](https://www.docker.com/products/docker-desktop/).
In the project folder, double-click **Start-Liberator.command** or run

    bash Start-Liberator.command

The launcher starts Docker Desktop, builds the image and opens
[local setup](http://127.0.0.1:4471/). The first build needs internet to
download the Python base image. Once built, run `docker compose up -d --no-build`
and open that address to start offline. Stop the separate live dashboard first
if it's using port 4471.

1. **Brand-new printer** walks you through the [official app pairing steps](https://support.eufymake.com/s/article/AnkerMake-App).
   Unanchored cannot provision stock Wi-Fi over Bluetooth yet. The app may require
   an account. Skip this step if the M5 is already on Wi-Fi.
2. **Already connected** asks for the M5's private IPv4 address from your router.
   Unanchored sends a discovery request only to that IP on UDP 32108. A compatible
   reply cannot prove the model. Confirm the address belongs to your M5.
3. Name the printer and save within two minutes. Unanchored checks the identity
   again. Use **Check now** to retry later. If DHCP changes the IP, add the new
   address to update the matching entry.

### LAN connections

Saving opens the connection dashboard. Previously saved printers appear here
when you reopen the app. Select **Start monitor** for an immediate identity
check and a new check every 15 seconds. Only one printer per tab is monitored.
The monitor stops on a failed check or when the tab becomes hidden. Each bar
represents one of the last 24 checks in this view. Duration includes the full
browser request. Only the last successful match time persists across reloads.

![LAN connection monitor with a simulated M5 during testing](LAN-preview.png)

Setup runs locally without a broker. It sends no print commands and makes no
changes to the printer's own cloud connections. **G-code preview & demo** opens the offline viewer. Saving an address does not supply the keys needed for live telemetry.

The UI is bound to the Mac's loopback address. The Compose volume stores names,
addresses, device ID hashes and last successful check times. Use **Forget** to
remove an entry. `docker compose down` stops the service and keeps the volume.

If there is no reply, wake the M5, check the address, confirm LAN access for
Docker Desktop in macOS Privacy & Security and check for guest network isolation.
With the container running, use `bash Check-Printer.command 192.168.1.50`
(substitute your printer IP) to compare the same UDP check on macOS and inside
Docker. This needs Python 3 on the Mac. Neither check saves the printer or
prints the device ID. A timeout means no response arrived from the expected IP.

### When the Mac gets a reply and Docker times out

From the project folder run

    bash Start-Mac-LAN.command

Keep Terminal open while using the browser. Wait for **Mac LAN active**, then
select **Already connected**, enter the printer IP and save. This mode uses
Python 3 on the Mac for discovery, confirmation and **Check now**. The helper
passes the device identity hash or error through Docker Compose's local command
stream. The relay listens only on loopback inside the container. Docker publishes no extra port. The UI and registry stay in the
same container service and volume. The direct Docker diagnostic in
`Check-Printer.command` still bypasses the helper.

Press Ctrl-C to disconnect the helper. Docker stays up and returns to direct
checks. Run the Mac launcher above again after a container restart or whenever
you need the helper.

To compare with a native check, run `docker compose stop` followed by
`python3 docker/setup_server.py` (Python 3.10+). Open the same URL. This uses
a separate registry in `data/printer-setup/`. Press Ctrl-C before restarting Docker.

## Open the dashboard

![Unanchored demo with an interactive spiral vase and simulated M5 readings](Liberator-preview.png)

Double-click [Liberator.html](Liberator.html) in your checkout or run
`open Liberator.html` from Terminal on a Mac. It works offline with no server
or Python installation. Rotate the demo vase, scrub layers, or change the
temperature chart interval. Demo geometry and temperatures are simulated.

Choose **Open G-code** to inspect a sliced job without sending it anywhere.
Rotate, zoom or scrub through distinct extrusion heights. Select **Only show
selected level** to isolate one height. XY span includes purge lines and
skirts. The plate is illustrative. This is not a compatibility or safety check.

Use plain single-tool millimeter G-code (.gcode, .gc, .gco) with explicit
G0/G1 moves, G90/G91 positioning, M82/M83 extrusion and G92 E resets.
The viewer assumes zero at home and ignores other M commands. Arcs,
continuous-Z extrusion and coordinate offsets are unsupported. Limits are
32 MiB, one million extrusion segments and 10,000 distinct heights.
Large jobs may slow rotation and loading.

**Load report** opens a saved JSON result from the [telemetry reader](docs/telemetry.md).
Redirect that command's output into `data/report.json` when collecting readings.
The report replaces the demo with a single read-only snapshot. Keep your
printer profile and keys private. Nothing is uploaded or sent to a printer.

## Monitor incoming readings

Select **Try monitor** in the standalone dashboard for a changing simulation.
Use **Model view** to return to the vase. No broker is needed for either preview.

![Simulated monitor with temperature history and data source](Monitor-preview.png)

For an existing local broker receiving M5 notices, follow the
[live dashboard setup](docs/telemetry.md#live-dashboard). The local server
displays incoming readings and never starts a print. The printer-to-broker
connection still needs hardware validation.

## Print quality and slicer profiles

Start with [print quality](docs/print-quality.md) for slicer choice, the
calibration order and fixes for adhesion, stringing, clogs and warping.
[Profiles](profiles/README.md) has OrcaSlicer and PrusaSlicer presets with the
Unanchored upload host already set. Check a sliced file against the printer's
bed size and firmware limits before sending it.

    python3 tools/gcode_check.py part.gcode --model m5

Turn calibration results into slicer presets with `tools/filament_preset.py`.
[Local failure detection](docs/failure-detection.md) scores camera frames with
a pinned open source model on your computer. **Start-Watch.command** alerts you
and can pause a failing print through local MQTT, without the vendor app.
[Firmware and Wi-Fi](docs/firmware-and-wifi.md) covers what can and can't be
done without vendor servers, including USB-drive printing.

[Pain points](docs/pain-points.md) tracks which common problems Unanchored
covers and what is still open.

## Phase 0 — Preserve

Use Python 3.10+ and Git. Extract the recovery ZIP under `data/` or run
`python3 tools/preserve.py fetch` once online. Then disconnect and run

    python3 tools/preserve.py verify

Add the M5C firmware, eufyMake's PrusaSlicer profiles, AnkerMake Studio source
and OrcaSlicer's Anker profiles
with `python3 tools/preserve.py fetch --lock extras.lock.json`, which writes a
separate snapshot to `data/extras`. See [recovery instructions](docs/preservation.md) for the exact scope, integrity
checks and a source restore with the transwarp dependency.

Keep OrcaSlicer itself with
`python3 tools/preserve.py fetch --lock slicers.lock.json`. It writes the pinned
2.5.3 macOS and Linux installers and the matching Anker profiles to
`data/slicers` (about 570 MB).

## Local MQTT telemetry — current experiment

Start with the [MQTT test guide](docs/telemetry.md). You can check an
existing Mac profile without network access or the recovery ZIP.

    python3 tools/telemetry.py --check-profile --printer 0

A separate lab runs a real local Mosquitto broker and a simulated M5.
Live hardware telemetry still needs a verified local source of notices.

## Phase 1B — Direct local client

[Prepare the local environment and test a stock M5](docs/local.md). This
client runs independently of the reference web server. Start with the
simulator and the identity-only command on an isolated trusted LAN.

    data/lan/bin/python experiments/lan_lab.py
    data/lan/bin/python tools/local.py identify --printer 0

Do not run the reference server alongside it. Status remains unknown and
print execution is disabled.

## Phase 1 — Reference comparison on an isolated LAN

Read [the test procedure](docs/offline.md) first. Block WAN on **both** the Mac
and the printer, preserve their LAN connection and cold start both. Use an idle
M5 with an existing ankerctl configuration. Stop any other instance. On Apple
Silicon, use the correct zero-based printer index in both terminals.

    python3 tools/start_reference.py --wan-blocked --printer 0

In another terminal, after at least 75 seconds, run

    python3 tools/audit.py --cold-isolated --printer 0 --discover --camera

The flags record your confirmation. They do not enforce isolation. The
reference process can attempt outbound connections. Stop it before restoring
WAN. The optional discovery step can update saved printer IPs. Camera checks
discard the image. Reports in `data/reports/` omit credentials and identifiers.
No diagnostic sends a print, heating, motion or G-code command.

The existing `run.sh` is a separate legacy launcher that can download dependencies
and use vendor services. Keep it out of isolated testing.

## Development

    python3 -m unittest discover -s tests -v
    node --test tests/gcode.test.cjs

The Python tests need Python 3.10+ and Git and no extra packages. The Node
test covers the G-code parser in `Liberator.html` and needs Node 18 or newer.
One slicer test is skipped unless Cura is installed. To run one file,
use `python3 -m unittest tests.test_gcode_check -v`.

The tests use temporary local repositories and a loopback HTTP fixture.
Further work will compare engines and replace remaining online requirements.
Slicer setup is covered [here](docs/slicer-setup.md).

Reports from real hardware are the most useful contribution right now. The
list of what still needs a printer is at the end of
[pain points](docs/pain-points.md#left-for-later-in-priority-order).
[Safety](docs/safety.md) has the rules every printer command follows.

## License

Copyright © 2026 Casa Vargas LLC. The code and documents in this repository
are under the [GNU Affero General Public License v3.0 or later](LICENSE)
(AGPL-3.0-or-later). You may use, change and share Unanchored, including for
money, as long as you pass on the full source of your version under the same
license. That includes running a changed version as a service for others.

Earlier commits, before the license change on 2026-12-14, were published
under the MIT license. Copies made from those commits keep it.

Unanchored does not include the printer protocol code. For LAN sessions it
loads the pinned ankerctl fork (`Django1982/ankermake-m5-protocol`) from your
own snapshot at run time. That code is GPL-3.0, which can be combined with
AGPL-3.0 code. This is a plain reading, not legal advice.

The upstream projects that the snapshot preserves, and that the watcher
builds, keep their own licenses. OrcaSlicer, the Ankermgmt PrusaSlicer
profiles, the eufyMake PrusaSlicer sources and Obico are AGPL-3.0. Cura is
LGPL-3.0. The eufyMake Marlin source is published under the GPL. Keep those
license files with any copy you make.

Unanchored is not affiliated with Anker, AnkerMake or eufyMake.

## More from Casa Vargas

Unanchored is free and stays free. Casa Vargas LLC also makes:

- [Nimbus](https://casavargas.app/nimbus/): a Mac app to browse, mount and
  sync more than 50 cloud storage providers through rclone. Open source.
- [Deckle](https://github.com/CasaVargas/deckle): a morning newspaper for
  your Kindle, Kobo or reMarkable, built on your own computer. Open source.
- [DebridDownloader](https://github.com/CasaVargas/DebridDownloader): a
  desktop client for Real-Debrid, TorBox, Premiumize and AllDebrid. Open
  source.
- [Beltr](https://beltr.app): karaoke for your desktop, with AI.
