# Desktop apps and an Unraid container

Date: 2026-12-14. Status: draft, waiting for approval.

## Why

Running Unanchored today takes Python, a virtual environment, Docker Desktop,
git and the right `.command` launcher for each job, and the launchers only
exist for macOS. Owners of an abandoned printer are not all developers. The
aim is ease of use: install Unanchored like any other app on Windows, macOS or
Linux, or run it as an always-on container on an Unraid home server.

## Goals

1. A desktop app for macOS, Windows and Linux. Download, install, open. No
   Python, Docker, git or terminal needed.
2. A Docker image with an Unraid template, for a home server that runs all the
   time and serves the dashboard to browsers on the LAN.
3. Both run the same core: today's Python tools and `Liberator.html`. A fix
   lands in both at once.
4. Every safety rule still holds: `safety.py` and `transport.py` remain the
   only path to the printer, nothing auto-retries, identifiers stay out of
   logs.
5. Works offline after install. The pinned printer protocol ships inside the
   app and the image.

## Non-goals

- Rewriting the core in Rust or any other language.
- A desktop app that connects to an Unraid instance. The two are separate ways
  to run Unanchored, and each person picks one.
- New printer features. This project packages what exists. The one new
  piece of UI is the desktop vendor login form, which replaces a terminal
  script (see [Vendor keys](#vendor-keys)).
- Mobile apps.
- Bundling the Obico failure watcher in the desktop app. It stays an optional
  Docker add-on.

## Anti-goals

These would make the project a failure even if the apps run:

- An app that contacts anything without the user asking: no telemetry, no
  automatic update checks, no vendor fallback.
- Losing the hardware-verified behaviour of the LAN session and camera.
- A container that exposes printer control to the LAN without authentication.
- Requiring Docker, Python or git on a desktop.

## Constraints

- AGPL-3.0-or-later for Unanchored. The pinned ankerctl is GPL-3.0 and ships
  inside both builds, so each release must carry its source and license (a
  link to the pinned commit plus the files in the bundle).
- Servers bind to loopback only (CLAUDE.md). The container is the one
  deliberate exception, with the conditions in [Container network
  access](#container-network-access). `docs/safety.md` changes with it.
- Raw device IDs, keys and profiles stay out of git, logs and reports.
- Print start and control are simulation-tested only. Docs keep saying so.
- No subscriptions. The apps are free, and the code is AGPL.

## Approaches

| | Approach | Trade-off |
|---|---|---|
| **Chosen** | **Tauri window plus a bundled Python core** | Reuses all existing code, including the hardware-verified protocol path, on the user's default desktop stack. Tauri provides installers and an updater. Costs 40 to 80 MB per platform, signing every embedded Python library on macOS, and managing a child process. |
| Rejected | Tauri with the core rewritten in Rust | One small native binary, but means reimplementing PPPP, encrypted MQTT and the vendor HTTP calls, and re-verifying all of it on hardware. Months before parity. |
| Rejected | All-Python app (pywebview or Briefcase) | No new language, but not the user's stack. The Linux window needs GTK or Qt, and installers and updates are weaker than Tauri's. |
| Dropped early | Electron | Heavy, not the user's stack, no advantage over Tauri here. |

Picked by the user on 2026-12-14: Tauri with a bundled Python core. Rust can
replace pieces later if the bundled runtime becomes the pain.

## How it works today

- `tools/slicer.py` is the app server. It serves `Liberator.html` and every
  `/printer/*` route on `127.0.0.1:4472`. Requests must carry
  `Host: 127.0.0.1:<port>`. Dashboard-only routes also need a matching
  `Origin` and an `X-Liberator` header.
- `docker/setup_server.py` (port 4471, in Docker) is the setup wizard and
  printer registry. On a Mac, Docker cannot reach the printer by UDP, so
  `Start-Mac-LAN.command` runs a native helper beside it.
- `tools/local.py` loads the pinned ankerctl at run time by cloning it with
  `git` from the sealed snapshot in `data/snapshot`.
- Paths are fixed: `ROOT / "data/..."` across the tools, and
  `~/Library/Application Support/ankerctl/default.json` for the vendor
  profile.
- Slicing needs UltiMaker Cura in `/Applications`. Timelapse needs FFmpeg.
  Notifications use `osascript` on macOS.

## Design

### 1. Core changes, shared by both builds

1. **One paths module** (`tools/paths.py`). `data_dir()` returns, in order:
   `--data`, the `UNANCHORED_DATA` environment variable, then the repo's
   `data/` (developer mode, unchanged). Every `ROOT / "data/..."` uses it.
   `ankerctl_profile()` uses `platformdirs` (already pinned) for the
   per-OS location, and keeps the macOS path as it is today. The other fixed
   `~/Library/Application Support` paths (`broker.HOME`, `dashboard.py`,
   `telemetry.py`) move to this module too.
2. **Vendored protocol.** At build time, CI extracts `cli/`, `libflagship/`
   and `ssl/ankermake-mqtt.crt` at the `sources.lock.json` commit from a
   sealed, verified snapshot, and writes a SHA-256 manifest. `local.protocol()`
   imports from that folder when present and its manifest checks out.
   Otherwise it uses today's git-bundle path. This keeps "load only from local
   media" and removes the git dependency.
3. **One entry point** (`tools/serve.py`):
   `serve --data DIR --bind ADDR --port N [--token-file F] [--lan]`. It starts
   today's `slicer.py` server and also mounts the setup and registry routes
   from `setup_server.py`, so one process does everything. It prints one line
   on stdout when ready: `{"ready": true, "port": N}`.
4. **No second interpreter.** `printer_link.run_session` starts
   `data/lan/bin/python` as a child process today. It uses `sys.executable`
   instead when that venv is absent, so the bundled runtime runs the session.
5. **Optional dependencies.** Cura, FFmpeg and native notifications are
   looked up per OS. When one is missing, the dashboard shows what it needs
   instead of failing. Slicing stays limited to Cura. FFmpeg is not optional
   in practice, because the camera stream needs it. It ships in the container
   and in the desktop app (see below).
6. **Local broker without Docker.** `broker.py` stops calling
   `docker compose` and the `openssl` CLI. It runs a bundled `mosquitto`
   binary as a child process, bound to loopback as today. It makes the
   certificates in Python with a pinned library. The existing relay stays as
   it is: it listens on the LAN on port 8789 and accepts only the saved
   printer's address. `compose.broker.yaml` stays for developers. Decided by
   the user: the broker ships in both builds from the first release.
7. **Tests.** Existing tests stay unchanged. New loopback tests cover the
   paths order, the vendored-protocol manifest check (pass and one changed
   byte), the ready line, LAN-mode auth, the vendor key import, and the
   broker starting and stopping its child process.

### Vendor keys

Camera and MQTT need the printer's keys from a one-time vendor login. Today
that is `Setup-Camera.command`: a terminal script, US region only. Decided by
the user:

- **Desktop:** a login form in the setup page. It offers the US and EU
  regions and calls the pinned ankerctl's `fetch_config_by_login` in the
  core. It is safe because the core only listens on `127.0.0.1`. The
  password is never stored or logged. Only the resulting profile is saved,
  with the existing warning shown first. An "Import default.json" button
  covers people who already have a profile.
- **Container:** import only. The setup page accepts an uploaded
  `default.json`, so a vendor password never crosses the LAN. The docs show
  how to make one with the desktop app or ankerctl.
- Both validate the profile's shape and write it with owner-only
  permissions.

### 2. Desktop app

- **Shell:** Tauri v2 in a new `desktop/` folder. It holds one webview window,
  no custom UI and no app logic.
- **Python:** a relocatable CPython 3.12 from python-build-standalone, plus
  the pinned wheels from `requirements-workflow.txt` and the core as plain
  `.py` files. *My call:* this rather than PyInstaller, because Windows
  antivirus often flags PyInstaller single-file executables, and plain files
  keep the AGPL source visible.
- **Lifecycle:** on launch, Tauri picks a free loopback port and runs
  `serve --bind 127.0.0.1 --port N --data <app data dir>`. It waits up to
  20 seconds for the ready line, then loads `http://127.0.0.1:N/`. On quit it
  stops the child: terminate, a grace period, then kill. Only one instance
  runs, and a second launch focuses the first window. If the core exits, the
  window shows the last 50 log lines with identifiers removed, plus a Restart
  button. It never restarts on its own.
- **Data:** the per-OS app data folder (for example
  `~/Library/Application Support/Unanchored`). Uninstalling leaves it in
  place. *My call:* the app starts empty and does not migrate the repo's
  `data/` folder. The docs explain which files to copy across (registry,
  macros, spools, upload key) for the few existing developer users.
- **FFmpeg:** bundled, using an LGPL build with its license and source link
  in the app. *My call*, because the camera is hardware-verified and must
  keep working without a separate install.
- **First run:** the setup wizard page. It finds the printer on the LAN,
  saves it, and offers the one-time vendor login for camera and MQTT keys
  with the existing warning. On macOS, the Local Network permission prompt
  appears on the first scan, and the page explains it.
- **Packages:** macOS universal `.dmg`, signed and notarized. Windows `.msi`,
  signed with the user's existing Azure code signing account. Linux
  `.AppImage` and `.deb`, unsigned.
- **Mosquitto:** bundled per OS (EPL-2.0/EDL-1.0, notices included). Built
  from a pinned source release in CI for macOS (universal) and Linux. The
  official Windows build is used if its checksum is pinned. Signed with the
  app on macOS and Windows.
- **Updates:** Tauri's updater with a signed manifest on GitHub Releases. It
  checks only when the user clicks "Check for updates". *My call*, to keep
  the no-unasked-network-traffic rule.

### 3. Unraid container

- **Image:** `docker/Dockerfile.server` uses `python:3.12-slim` pinned by
  digest, the pinned requirements, the core and the vendored protocol. It
  runs as a non-root user, with a read-only root filesystem and all
  capabilities dropped. `/data` is the one volume (Unraid appdata). It
  includes a healthcheck on `/health`.
- **Registry:** published to GHCR as `ghcr.io/casavargas/unanchored`, built by
  GitHub Actions for `amd64` and `arm64`.
- **Template:** `unraid/unanchored.xml`. Network `host` by default, with
  `br0` documented. It sets the port, the appdata path and the access token.
  Submitting to Community Applications comes after the first release.
- **Also in the image:** Mosquitto and FFmpeg from the pinned base image's
  packages.
- **No slicing:** the image has no Cura. Slicers send jobs through the
  existing OctoPrint-shaped upload host (`uploads.py`) with its API key.

### Container network access

LAN mode is the only exception to loopback binding. Rules:

- Off unless `--lan` is given. The image sets it, the desktop app never does.
- `--lan` refuses to start without an access token of at least 32 random
  characters. The template generates one on first start if the field is
  empty, writes it to `/data/access-token`, and the log says where to find it
  (never the token itself).
- Every route except `/health` needs the token: once through a sign-in page,
  then an `HttpOnly`, `SameSite=Strict` cookie. Upload-host requests keep
  their own API key.
- The `Host` check accepts the configured host names and addresses instead
  of only `127.0.0.1`. Dashboard routes keep the `Origin` and `X-Liberator`
  checks.
- Sign-in failures are rate-limited, with no lockout of the owner.
- Plain HTTP, decided by the user. The docs show how to put the container
  behind a reverse proxy Unraid users often run (SWAG, Nginx Proxy Manager)
  for HTTPS. This is acceptable because no vendor password goes through the
  container.
- `docs/safety.md` gains a section on this, changed in the same pull request.

## Build and release

- GitHub Actions on hosted runners (free for public repositories): macOS
  (universal), Windows and Ubuntu 22.04 for the desktop. Linux runners build
  the multi-arch container.
- Each job runs the unit tests, builds the core, starts the packaged core
  headless, and checks `/health` and the ready line before uploading.
- Releases are tagged `vX.Y.Z` with installers, the container image,
  checksums, and the source and license of the bundled ankerctl.
- Apple notarization credentials and the Azure code signing credentials live
  in repository secrets. The user adds them.

## Order of work

1. Core changes (section 1). Useful right away to developers.
2. Container and Unraid template. This exercises the core headless and is
   the simplest packaging.
3. macOS desktop app.
4. Windows and Linux desktop apps.
5. Updater, signing and release automation.

Each step ships as its own pull request with tests. Hardware checks happen at
steps 2 and 3: a LAN session and camera on a real M5 from the container on
Unraid and from the macOS app.

## Left to the builder

- The exact Tauri plugins, the window size and the icon set.
- Where the build-time snapshot comes from in CI: a cached sealed snapshot,
  or a fresh `preserve.py fetch` into a new folder, verified before use.
- How `serve.py` mounts the setup routes, as long as one process serves
  everything and no route loses a check.
- How the sign-in page looks, within `docs/design.md`.
- The pinned Python library for broker certificates.
- Whether the old `.command` launchers stay as developer shortcuts or are
  removed once the macOS app ships.
