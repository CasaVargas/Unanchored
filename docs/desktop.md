# The macOS app

On Windows, see [The Windows app](desktop-windows.md). On Linux, see
[The Linux app](desktop-linux.md).

Unanchored for macOS runs the same server and dashboard as the developer
tools, in one window. You do not need Python, Docker, Git or a terminal. The
server listens on this Mac only (`127.0.0.1`) and is never on your network.

**Status: untested on hardware.** Each build checks every binary and runs the
app's self-test, but the app has not been used with a real printer yet. Print start and printer
control are tested only against the simulator. See
[What is untested](#what-is-untested). The
[README](../README.md#what-works-today) lists what has run on real hardware.

## Install

1. Open `Unanchored-<version>-macos-universal.dmg`.
2. Drag **Unanchored** to **Applications**.
3. Open it from Applications.

You need macOS 12 or later, on Apple silicon or Intel. One app runs on both.

The app never checks for updates and sends nothing anywhere unless you ask.
Only one copy runs at a time. Opening it again brings the window back.

## First run

The window opens on the dashboard. Select **Printer setup**, next to
**Add or update M5**, to reach the setup page. **Dashboard**, at the top of
the setup page, takes you back.

1. **Allow Local Network.** macOS asks once whether Unanchored may find
   devices on your network. The setup page says:

   > macOS asks to let Unanchored find devices on your local network. Choose Allow, or the connection check can't reach your printer.

   If you chose Don't Allow, a check with no reply says:

   > No reply. If you chose Don't Allow, turn on Unanchored in System Settings, Privacy & Security, Local Network.

2. **Find and save the printer.** The printer must already be on Wi-Fi. Pick
   it from the search results and save it. **Add or update M5** on the
   dashboard does the same from an IP address.
3. **Camera keys.** The camera and **Monitor** need your printer's keys, and
   the dashboard's controls appear only after Monitor connects. On the setup
   page, under **Camera keys**, either:
   - **Sign in once.** A one-time vendor login. Your email and password go to
     the vendor once, from this Mac, and are not saved. This is the only time
     the app contacts the vendor, and only when you select Sign in.
   - **Import a profile.** If you already have `default.json` from ankerctl,
     import it. It is checked before it is saved.

   The keys are saved in a private ankerctl profile and backed up. Do not
   share it.

Then go back to the dashboard, select **Connect**, then **Monitor**.

## Data folder

Everything the app saves lives in:

    ~/Library/Application Support/Unanchored

The folder is private to your user (mode 0700). Nothing is written inside the
app itself. Deleting the app leaves this folder. Delete it by hand to remove
your printers, keys and history.

## Moving from the repo's `data/`

If you used the developer tools from a Git checkout, copy your files across.
Quit the app first. From the checkout's `data/` folder into
`~/Library/Application Support/Unanchored`, copy:

- `printer-setup/`
- `macros.json`
- `spools.json`
- `spool-log.jsonl`
- `heat-presets.json`
- `upload-key`
- `plan.json`
- `profiles/mine/`
- `notify.json`
- `homeassistant.json`

Copy only the ones you have. Do not copy `ankerctl/default.json`. Bring your
keys in through the setup page's **Import default.json** instead, so they are
checked and backed up.

Nothing is moved for you. The checkout's `data/` is left as it was.

## When the core stops

If the server inside the app stops, the window shows its last 50 log lines,
with serial numbers, MAC addresses, keys and tokens removed, and a
**Restart** button. The app never restarts it on its own. The log lines
usually say what went wrong, for example a data folder it cannot write to.

Quitting the app stops the server: it is asked to stop, given a short grace
period, then killed. Quitting sends nothing to the printer. A print already
running carries on.

## What's inside

The licences are in the app under `Unanchored.app/Contents/Resources/licenses`.

| Part | Licence | Source |
|---|---|---|
| Unanchored | AGPL-3.0-or-later | [CasaVargas/Unanchored](https://github.com/CasaVargas/Unanchored) |
| Python 3.12 (python-build-standalone) and the Python packages | PSF-2.0, with each package's own licence | `python-LICENSE.txt`, `python-components.txt`, `wheels/` |
| Mosquitto 2.0 | EPL-2.0 or EDL-1.0 | `mosquitto-SOURCE.txt` |
| OpenSSL 3.5 | Apache-2.0 | `openssl-LICENSE.txt` |
| FFmpeg 7.1, an LGPL build | LGPL-2.1-or-later | [FFmpeg/FFmpeg](https://github.com/FFmpeg/FFmpeg), with the exact commit in `ffmpeg-SOURCE.txt` |
| ankerctl printer protocol | GPL-3.0 | [Django1982/ankermake-m5-protocol](https://github.com/Django1982/ankermake-m5-protocol), with the exact commit in `ankerctl-SOURCE.txt` |
| Tauri and the other Rust crates | Mostly MIT or Apache-2.0 | `THIRD-PARTY-RUST.txt` |

Every native part is built from a pinned, checksummed source listed in
[`desktop.lock.json`](../desktop.lock.json).

## What is untested

- **No hardware check yet.** The app has not been run with a real M5. This is
  the last open item of issue #72.
- **Print start and control are simulation only**, as in the rest of
  Unanchored.
- **Intel Macs.** The Intel half of the app is checked only by `lipo` and the
  minimum macOS version of every binary, unless someone runs it on an Intel
  Mac.
- **macOS 12.** Checked the same way. CI runs on macOS 15.

## Building it yourself

On a Mac with Xcode's command line tools, Rust and Node:

    desktop/scripts/package_macos.sh

It builds the runtime and tools from the sealed desktop snapshot, assembles
and signs `Unanchored.app`, checks every binary and licence, runs the app's
`--self-test`, and writes `dist/Unanchored-<version>-macos-universal.dmg`.

Signing and notarization come only from these environment variables:

| Variable | What it does |
|---|---|
| `UNANCHORED_SIGN_IDENTITY` | A Developer ID Application identity in your keychain. Unset, the app is signed ad hoc and not notarized |
| `UNANCHORED_NOTARY_PROFILE` | A `notarytool` keychain profile, for notarizing on your own Mac |
| `APPLE_ID`, `APPLE_PASSWORD`, `APPLE_TEAM_ID` | An Apple ID with an app-specific password. CI uses these |
| `APPLE_API_KEY_PATH`, `APPLE_API_KEY_ID`, `APPLE_API_ISSUER` | An App Store Connect API key, instead of the other two |
| `UNANCHORED_LOCK_DIR` | The sealed desktop snapshot. Default `data/desktop` |
| `UNANCHORED_SNAPSHOT` | The sealed sources snapshot for the core. Default `data/snapshot` |
| `UNANCHORED_REBUILD=1` | Build the runtime and tools again even when they are up to date |

Notarizing needs the identity and one of: the profile, all three Apple ID
variables, or all three API key variables.

An unsigned (ad hoc) build is blocked by Gatekeeper the first time. Right-click
the app, choose **Open**, then **Open** again.
