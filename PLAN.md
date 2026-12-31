# Offline M5 job preview

Give the existing model view a local file workflow before enabling printer writes.
Keep the single HTML file usable from disk and Docker. No upload, execution,
printer access or implied print readiness.

- [x] Parse bounded plain G-code, tracking positioning, extrusion modes, resets
      and retractions. Reject unsupported geometry and show errors.
- [x] Render extrusion paths by Z, with rotation, zoom, dimensions and a
      selected-level view. Hide simulated readings while inspecting a job.
- [x] Test parsing, verify the running UI and document limits.

## Local Mac slicing

- [x] Use installed CuraEngine and stock M5 definition for a centered, single
      PLA STL. Reject oversized models and invalid engine output.
- [x] Provide a loopback-only launcher, slice settings, preview and download.
      Leave Docker and printer state alone.
- [x] Exercise the real engine, server and browser with a generated cube.

## Connected Mac workflow

- [x] Reuse saved identities locally, allow adding an M5, and verify a direct
      LAN session against the selected identity. Keep raw IDs out of storage.
- [x] Connect from the slicer and transfer only the exact previewed slice
      with explicit replacement consent. No print start or assumed idle state.
- [x] Test failures and simulated transfer, document hardware status.

## Camera, monitoring and print actions

- [x] Match the selected LAN identity to an authorized local M5 profile.
      Decode live H.264 to an in-memory camera view, expire stale frames and
      stop on disconnect. Offer an explicit profile setup route.
- [x] Show fresh local broker notices and allow targeted pause, resume and
      stop only with a fresh matching state. Keep telemetry optional.
- [x] Separate upload from deliberate print start. Bind start confirmation
      to one verified device and the latest slice. Never auto-retry.
- [x] Verify with simulated media, transport and browser tests. No physical
      job changes during development.

## Managed local MQTT

- [x] Generate private per-device TLS material outside git. Run Mosquitto
      with separate loopback listeners for printer and authenticated app.
      Restrict the LAN relay to the saved M5 IP and scope topics to its profile.
- [x] Add in-app setup, status, stop and recovery. Check TLS, ACLs and
      subscription before offering a printer-only DNS change.
- [x] Inspect UniFi routing. With explicit approval, set only the US MQTT
      hostname site-wide. Verified gateway DNS and rollback preflight.
- [ ] Await an idle M5 restart to verify real local notices. Vendor MQTT
      is affected for every client using the gateway override.

## Local failure watch

- [x] Score Unanchored's own camera frames with the pinned Obico model. Open
      the camera only while a job is reported and release it afterwards.
- [x] Pause or stop on request through the monitor's command path, with a
      watcher-only rule that accepts progress notices as running-job evidence.
      Confirm the new state, resend at most three times, report blind periods.
- [x] Verify with the real model in Docker, recorded frames and the real
      slicer handler. No physical printer involved.
- [ ] Hardware run: M5 camera view, progress notice cadence, obeyed pause.

## Full printer management

Research and the ranked roadmap are in
[docs/research-printer-management.md](docs/research-printer-management.md).
Nothing below has run on a printer. Each slice ships as its own draft pull
request with simulator tests and a manual M5 checklist. Slice numbers match
the roadmap table. Issue numbers are in brackets, grouped in six
milestones on GitHub.

- [x] Research other projects, the published firmware and the LAN protocol.
      Challenge the claims. Write the feature matrix, risks, architecture
      and roadmap.
- [x] 13 (#21) Preset fix and lint: Orca `version` key, PrusaSlicer parent name.
- [x] 1 (#9) Safety core and simulator: one command table, per-model limits,
      `experiments/printer_sim.py`, one transport interface.
- [x] 2 (#10) Probe and read-only console over MQTT 1043, with a saved report.
- [x] 3 (#11) Temperatures and fan, presets and Cooldown.
- [x] 4 (#12) Move and home, with a homed interlock. Position comes from
      `M114`, never from the `G28` reply. Home and a Z jog ran on one real M5.
- [x] 5 (#13) Live tuning: speed, flow, Z babystep, save. Send only. `M851`
      cannot be read on a real M5. The status reply's Z value follows `M290` on one real M5
      and is shown as the Z offset. Nothing tested during a print.
- [x] 6 (#14) Levelling with progress. No mesh view: the mesh cannot be read
      over MQTT on a real M5. Untested on hardware.
- [x] 7 (#15) Console and macros with the denylist on by default. Typed
      sends, unlock and macros are untested on hardware.
- [x] 8 (#16) Print control tidy-up. Stop never sends restart. Untested on
      hardware. The working 1008 payload form is still to be found.
- [x] 9 (#17) Slicer upload endpoint. Never auto-start. Checked with curl,
      not yet from a real slicer.
- [x] 10 (#18) Host file library with a metadata card. Parsers tested on
      sample comments, not yet on real slicer exports.
- [x] 11 (#19) Printer files: list and print stored. Simulator only. The
      message shapes are unconfirmed for the M5.
- [x] 12 (#20) Firmware settings: single-value edits, guarded save, local
      log. No reading: `M503` returns 11 useful bytes on a real M5. Simulator only.
- [x] 14 (#22) Profile studio: resolve and compare. Tested on made-up
      presets only, not on real slicer profiles.
- [x] 15 (#23) Profile studio: edit and export. No slicer has imported an
      export yet.
- [x] 16 (#24) Calibration kit. No generated file has been printed.
- [x] 17 (#25) Notifications and history. Replayed telemetry only. Records
      only while Monitor is on.
- [x] 18 (#26) Timelapse. Made-up frames only. No real print captured.
- [x] 19 (#27) Spool ledger and print plan. Simulated prints only. Spoolman
      sync is a later step.
- [x] 20 (#28) Home Assistant, read-only. Stand-in broker only. No Home
      Assistant has read it.
- [x] 21 (#29) M5C transport. Simulation only. Needs an M5C tester. LAN send
      and start still accept the M5 only.

## Firmware and Wi-Fi without the vendor

Research summary in [docs/firmware-and-wifi.md](docs/firmware-and-wifi.md).

- [x] Survey community work on Bluetooth Wi-Fi setup and the update package
      (OpenPolyPrint, M5-Open). Add the factory-reset warning.
- [x] Spec the update package capture: [docs/ota-capture.md](docs/ota-capture.md).
- [ ] Record one real hub update-check reply on an M5, identifiers removed.
- [ ] Build `tools/ota_capture.py` with loopback tests against that reply.
- [ ] Decide whether installing a saved, unchanged, vendor-signed package is in
      scope. M5-Open v0.3.0 confirms the USB factory-mode path for its own
      package. Still waiting on a report of a vendor-signed package.
- [ ] Optional importer that makes `default.json` from a printer's `nvs_app`
      file, for owners with no vendor account left. Read-only, Mac side.
      Spec: [docs/superpowers/specs/2026-12-16-nvs-import-design.md](docs/superpowers/specs/2026-12-16-nvs-import-design.md).
- [ ] Bluetooth provisioning, once the session key derivation is known.

## Native apps

Spec: [docs/superpowers/specs/2026-12-14-native-apps-design.md](docs/superpowers/specs/2026-12-14-native-apps-design.md).
Part 1 makes the Python core packageable. Nothing here changes a printer
command rule. Servers still bind to loopback only.

- [x] Part 1, core: a paths module, the protocol code vendored, an importable
      server with `/health` and the setup routes, `tools/serve.py` with a
      ready line, broker certificates made in Python, a native Mosquitto
      runner, and vendor sign-in or import of camera keys with backups. The
      native broker was tested only on a Mac with Homebrew Mosquitto, against
      the handshake test. Vendor sign-in has not been tried against the real
      vendor or a printer. Neither has run with a printer.
- [x] Part 2, code: LAN mode (`--lan`) with host check, access token, sign-in
      and rate limit; camera keys by import only; server image and Unraid
      template; CI that publishes the image on `v*` tags; docs in
      [docs/unraid.md](docs/unraid.md). Unit tested only.
- [ ] Part 2, hardware check: LAN session and camera on a real M5 from the
      container on Unraid.
- [ ] Part 2, owner steps: tag `v0.1.0` to publish the image, make the GHCR
      package public once, then submit to Community Applications after the
      hardware check.
- [x] Part 3, code: the core quits when its parent goes away, Local Network
      hints on the setup page, a pinned desktop lock, universal Python,
      Mosquitto and LGPL FFmpeg, a bundle checker, the Tauri shell, packaging
      with signing and notarization, macOS CI and docs in
      [docs/desktop.md](docs/desktop.md). Self-test at build time only. Signed and
      notarized builds wait for the owner's secrets.
- [ ] Hardware check: macOS app with a real M5.
- [ ] Part 4: Windows and Linux apps.
      - [x] The Windows app: an `.msi`, built, installed, opened and
            uninstalled on GitHub Actions. See [`docs/desktop-windows.md`](docs/desktop-windows.md).
      - [x] Check a Windows user name with non-ASCII letters (broker files,
            camera keys and the data folder).
      - [ ] Check the Windows app with a real printer.
      - [x] The Linux app: a `.deb` and an AppImage, built, installed, opened and
            removed on GitHub Actions. See [`docs/desktop-linux.md`](docs/desktop-linux.md).
      - [x] An `.rpm` and an Arch package with the same files as the `.deb`.
      - [x] Check the AppImage and the Arch package with a real M5: connection,
            camera and Monitor.
      - [ ] Check the `.deb` and `.rpm` with a real printer.
- [ ] Part 5: updater, signing and release automation.
