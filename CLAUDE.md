# AnkerMake Liberator

Keeps a stock AnkerMake/eufyMake M5 (and M5C) usable without vendor servers,
accounts or internet. README.md is the user guide and the source of truth for
what has and has not been verified on real hardware. Read it before claiming a
feature works.

## Layout

- `tools/` — Python CLIs and loopback servers. Each file's docstring states its
  safety scope (for example "No control or publishing"). Keep to it.
  - `preserve.py` offline snapshot fetch/verify (Phase 0)
  - `local.py`, `printer_link.py` direct LAN sessions with a stock M5
  - `slicer.py` Mac slicer and send UI on 127.0.0.1:4472 (needs Cura on a Mac)
  - `live.py`, `telemetry.py`, `dashboard.py`, `broker.py` camera and MQTT
  - `gcode_check.py`, `filament_preset.py`, `preset_lint.py` print-quality helpers
  - `profiles.py` resolves OrcaSlicer and PrusaSlicer presets through their
    parents and compares two. Read-only.
  - `profile_edit.py` saves your own presets under `data/profiles/mine` and
    exports `.orca_filament`, `.orca_printer` and a PrusaSlicer bundle to
    `data/exports`. Writes nowhere else.
  - `safety.py` the one table that allows, confirms or refuses a printer
    command. `transport.py` one guarded, never-retried command path. Every
    new control goes through both. `docs/safety.md` describes the rules.
    Change the table and the doc together.
  - `console.py` guarded G-code console with a timed unlock, and the probe
    report. `macros.py` saved macros in `data/macros.json`. Unlock never
    applies to a macro.
  - `control.py` nozzle, bed and fan control with host-side presets.
  - `motion.py` home, jog and motors off. Position comes from `M114` only.
  - `tuning.py` speed, flow, Z babystep and save. The Z total is host-side.
  - `levelling.py` starts auto levelling (MQTT 1007) and tracks progress.
  - `settings.py` single-value firmware setters (M851 Z, M900 K, M203, M201
    for X and Y) and M500. No reading. Logs writes to `data/settings-log.jsonl`.
  - `stored.py` lists files on the printer (MQTT 1009) and starts one (1010,
    wait for 1044, then 1008 value 1). No delete.
  - `job.py` pause, resume and stop (MQTT 1008 values 2, 3, 4). Never 0.
  - `packet.py` per-model MQTT packet choices and a plain copy of the 64-byte
    (M5) and 24-byte (M5C) formats for tests. The live path uses the pinned
    codec. M5C is simulation only. Change it and `docs/m5c.md` together.
  - `homeassistant.py` publishes read-only sensors to the user's own MQTT
    broker. Opt-in. Publish-only client, no subscribe, no control entities,
    no serial or device ID in topics or payloads.
  - `spools.py` filament ledger in `data/spools.json` with Spoolman field
    names. `plan.py` ordered list of library files. Staging needs a bed-clear
    tick that expires and only sets the current job. Neither starts a print.
  - `timelapse.py` saves camera frames under `data/timelapse` while the
    camera view is open and renders them with FFmpeg. Opt-in. Never opens
    the camera itself.
  - `history.py` turns monitor values into print events and a log in
    `data/history.jsonl`. `notify.py` sends events to macOS, ntfy, Gotify or
    a webhook, off by default, once each, settings in `data/notify.json`.
    Neither sends anything to a printer.
  - `calibration.py` generates calibration G-code into `data/uploads` and
    maps a result to preset settings. Never contacts a printer. Change it
    and `docs/calibration.md` together.
  - `uploads.py` OctoPrint-shaped upload host for slicers. Stores and checks
    files under `data/uploads`. Never contacts a printer.
  - `watch.py` failure detection against a local Obico ML API
  - `audit.py`, `start_reference.py` reference comparison on an isolated LAN
- `docker/` — setup wizard (`setup_server.py`, `setup.html`) built by
  `Dockerfile` and `compose.yaml`, served on 127.0.0.1:4471.
- `Liberator.html` — standalone offline dashboard and G-code viewer. Single
  file, must keep working when opened from disk. `docs/design.md` is the
  source of truth for its look. Change the doc first. Every panel carries a
  `data-page` attribute that puts it on one of the rail's pages.
- `experiments/` — loopback-only labs with simulated printers.
  `printer_sim.py` is the in-memory M5 and M5C that control tests run against.
  `console_lab.py` serves the dashboard on 127.0.0.1:4473 with that simulator.
- `profiles/` — OrcaSlicer and PrusaSlicer presets that only add the upload host.
- `docs/` — one topic per file. `pain-points.md` tracks coverage and open gaps.
- `*.command` — macOS double-click launchers. `run.sh` is a legacy online
  launcher, keep it out of isolated testing.
- `compose.broker.yaml`, `compose.watch.yaml` — Mosquitto and Obico ML API.
- `data/`, `vendor/`, `captures/` — gitignored runtime state, snapshots,
  profiles and keys. Never commit anything from them.
- `SPEC.md`, `m5-liberation-kickoff-prompt.md` — historical. `PLAN.md` is the
  running checklist.

## Tests

    python3 -m unittest discover -s tests -v
    node --test tests/gcode.test.cjs

Standard library only, no install needed. They use temporary local repos and
loopback fixtures, never a printer or the network. `test_slicer.test_m5_cube`
skips without Mac Cura. `test_printer_link.test_explicit_start_only` fails
intermittently (409 instead of 400, roughly one run in six), so rerun it before
treating that as a regression. There is no CI.

Runtime dependencies are pinned in `requirements-local.txt`,
`requirements-telemetry.txt` and `requirements-workflow.txt` (each includes the
previous one). On a Mac they are installed into a venv at `data/lan`.

## Preservation and lock files

    python3 tools/preserve.py fetch  [directory] [--lock FILE]   # online, once
    python3 tools/preserve.py verify [directory] [--lock FILE]   # offline

- `sources.lock.json` (default) pins commit SHAs under `sources` and release
  asset SHA-256 values under `assets`. Snapshot goes to `data/snapshot`.
- `extras.lock.json` adds M5C Marlin, eufyMake PrusaSlicer settings and Studio
  source, plus `exports`: a path-limited `git archive` of OrcaSlicer's Anker
  profiles with a pinned SHA-256. Snapshot goes to `data/extras`.
- Any other lock goes to `data/<name before the first dot>`, so a
  `slicers.lock.json` seals to `data/slicers`.

Each lock seals its own directory. Fetch mirrors every repo into a Git bundle,
downloads assets, copies the lock in and writes `SHA256SUMS` last. That file is
the seal. Once it exists, fetch only verifies and never updates. Because locks
seal separately, adding a new lock file leaves existing snapshots verifiable.

Rules:

- Do not add entries to `sources.lock.json`. That would invalidate every
  existing sealed snapshot. Put new material in a separate lock file.
- Never regenerate a checksum to make a failure pass. A new capture goes in a
  new directory (`fetch data/next`).
- Verify must work with no network. Only `fetch` may use remote URLs.

## Printer facts (from the published firmware)

| | M5 | M5C |
|---|---|---|
| Bed | 235 × 235 mm | 220 × 220 mm |
| Max nozzle | 260 °C | 310 °C |
| Max bed | 100 °C | 115 °C |

- `M4899 T3` at print start switches from legacy limits (250 mm/s) to the
  600 mm/s mode. It is not saved and resets every boot. Orca and AMCE
  PrusaSlicer profiles send it. Cura and the eufyMake PrusaSlicer bundle do not.
- No input shaping. `M593` is ignored. `LIN_ADVANCE` and arc support are on.
- `tools/gcode_check.py` encodes these limits and `docs/print-quality.md`
  explains them. Change both together.

## Safety conventions

- Servers bind to loopback only. No automatic fallback to vendor services.
- Nothing starts, pauses or stops a print without an explicit, confirmed user
  action bound to one verified device. Never auto-retry a print action.
- Raw device IDs, keys and profiles stay out of git, logs and reports.
- Print start and control are only tested in simulation. Say so in docs rather
  than implying hardware validation.
- Docs use plain, short sentences and state what is unverified.

## Claude cloud sessions

- The GitHub API returns 403 for third-party repos. Plain `git clone` of public
  repos works, and so do direct release-asset download URLs.
- Docker is available after `sudo dockerd`. Image builds that run pip need the
  proxy CA from `~/.ccr/ca-bundle.crt` added to the image.
- Mac-only paths (Cura slicing, `.command` launchers, real LAN sessions) cannot
  run here. Use the simulators in `experiments/` and the unit tests.
