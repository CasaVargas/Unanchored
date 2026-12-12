> Historical draft. The [current plan](README.md) and [offline tests](docs/offline.md)
> supersede the original numbering and assumptions below. The reference engine
> contacts vendor services even after onboarding. Full independence includes
> setup and recovery with no vendor account.

# SPEC — m5-liberation

A fully local, cloud-free management stack for an **AnkerMake M5** 3D printer, plus a
permanent archive of everything needed to keep the printer alive after Anker's
abandonment of the product line.

**Status:** DRAFT — awaiting approval before any implementation (per Working Rule 1).

---

## 1. Goals

1. Remove all runtime dependence on AnkerMake Studio and the AnkerMake / eufyMake cloud.
2. Archive (mirror) every community + vendor repo needed to keep this printer serviceable
   indefinitely, because the vendor is actively erasing AnkerMake from the internet.
3. Make the whole setup reproducible from this one repo on a fresh machine.

## 2. Non-goals (explicitly out of scope)

- **No firmware flashing / modification.** We mirror the GPL firmware source and stop there.
- **No Klipper conversion.**
- **No OctoPrint** in this pass — a stub note is left in §9 for a possible later phase.
- **No auth cracking / bypass.** The supported community bootstrap is a one-time import of
  *your own* `login.json` from an AnkerMake Studio install. Username/password login is not
  supported upstream and we will not attempt it.

## 3. The core engine: ankerctl (verified against upstream)

The stack is a thin, reproducible wrapper around **`ankerctl`** from
`Ankermgmt/ankermake-m5-protocol` (GPLv3). Facts below are read from the upstream README,
`documentation/install-from-docker.md`, and `docker-compose.yaml` — not guessed.

- **Web UI / job-ingest port:** `4470` (Flask). Env vars `FLASK_HOST`, `FLASK_PORT`.
- **Upstream image:** `ghcr.io/ankermgmt/ankermake-m5-protocol:latest` (compose also has
  `build: .` so it can build from source).
- **Config volume (in-container):** `/root/.config/ankerctl`.
- **Networking:** upstream compose sets `network_mode: host` — required because PPPP is an
  asymmetric UDP protocol needing real LAN broadcast/direct traffic.
- **Bootstrap:** `python3 ankerctl.py config import [path-to-login.json]`. With no path on
  macOS/Windows, the default location is auto-tried. `login.json` can also be uploaded
  through the web UI.
- **login.json default locations (verbatim from upstream):**
  - macOS: `$HOME/Library/Application Support/AnkerMake/AnkerMake_64bit_fp/login.json`
  - Windows: `%APPDATA%\AnkerMake\AnkerMake_64bit_fp\login.json`
  - Linux/Wine: `~/.wine/drive_c/users/$USER/AppData/Local/AnkerMake/AnkerMake_64bit_fp/login.json`
- **Relevant CLI (verbatim):**
  - `./ankerctl.py webserver run`
  - `./ankerctl.py pppp lan-search` — discover printers on the LAN
  - `./ankerctl.py mqtt monitor` — live status events
  - `./ankerctl.py mqtt gcode` — interactive gcode console
  - `./ankerctl.py pppp print-file <file.gcode>` — send a job
  - `./ankerctl.py pppp capture-video -m 4mb output.h264` — camera capture
  - `./ankerctl.py -p <index>` — select printer when multiple are configured
- **Slicer integration:** PrusaSlicer-derived slicers (incl. OrcaSlicer) send jobs to the
  ankerctl web server via the slicer's built-in physical-printer upload. **Only "Send and
  Print" (print immediately) works** — no on-printer queueing.
- **`config show`** prints account + printers (`sn` / `duid`); `user_id` is sensitive
  (acts as an MQTT password) and is partially redacted on screen.

## 4. ⚠️ Critical decision: where the stack runs (macOS Docker host-networking)

Upstream states plainly: **"Docker Installation ONLY works on Linux."** The reason:
`network_mode: host` is a Linux-kernel feature. On Docker Desktop for **macOS** (this
machine is `darwin`) containers run inside a helper **VM**, so "host" is the VM, not the
Mac — PPPP UDP broadcast discovery and MQTT to the printer will **not** work from a Mac
Docker container. This is the single biggest architectural risk and Phase 2 must not
paper over it.

**Proposed approach — support two run targets, pick per host:**

| Target | Run path | Host networking | Recommended for |
|---|---|---|---|
| **A. Linux host on the LAN** | `docker compose up` (Phase 2 as written) | ✅ real | The durable "service" deployment |
| **B. macOS (this machine)** | native Python venv: `ankerctl.py webserver run` | ✅ real (no container) | Local dev / immediate use on the Mac |

- Author the Phase 2 `docker-compose.yml` exactly as the kickoff specifies (`network_mode:
  host`), targeted at a Linux LAN host, and **document the macOS caveat loudly** in the
  README + BOOTSTRAP.
- Add a small **native fallback** for macOS (a `make`/`just` target that creates a venv
  from the mirrored source and runs the webserver) so the Mac is usable today without a
  Linux box.

**→ OPEN QUESTION 1 (see §8): which target is the real home for the service?** My default
recommendation: author both, document both, default `just up` on macOS to the native path
and on Linux to Docker.

## 5. Networking & configuration decisions

- **Printer address is not hardcoded.** ankerctl finds the printer via PPPP discovery
  (`pppp lan-search`) and the `duid` stored at import. We expose a single `.env`
  (`.env.example` tracked, `.env` gitignored) for the few knobs we control:
  `FLASK_HOST`, `FLASK_PORT`, and an optional `PRINTER_IP` override for scripts/docs.
- **Flask bind address:** upstream default is `127.0.0.1`. If you want to slice on a
  *different* machine and send jobs to this host, it must bind `0.0.0.0`. See OPEN
  QUESTION 2.
- **No cloud at runtime:** after the one-time `login.json` import, nothing in the stack
  contacts AnkerMake/eufyMake servers. (Note: the *import* step itself is the one moment
  Anker APIs are contacted, to fetch PPPP keys/printer list — this is unavoidable and
  one-time. Documented as such.)

## 6. Repository layout

```
m5-liberation/
├── SPEC.md                     # this file
├── README.md                   # Phase 5: architecture, quickstart, runbook, troubleshooting
├── .gitignore                  # ignores mirror/repos, mirror/releases, .env, data/, captures/
├── .env.example                # FLASK_HOST, FLASK_PORT, PRINTER_IP (tracked)
├── justfile                    # just mirror | up | print FILE=… | status  (Phase 4)
├── mirror/                     # Phase 1
│   ├── mirror.sh               # idempotent clone --mirror / remote update + release assets
│   ├── README.md               # why this exists (vendor erasure)
│   ├── repos/                  # (gitignored) bare mirrors
│   └── releases/               # (gitignored) downloaded release assets
├── ankerctl/                   # Phase 2
│   ├── docker-compose.yml      # network_mode: host, bind mount ./data, port 4470
│   ├── BOOTSTRAP.md            # one-time login.json import + verification
│   └── data/                   # (gitignored) ankerctl config volume
├── docs/                       # Phase 3
│   └── orcaslicer-setup.md     # add M5 as physical printer → ankerctl web server
├── scripts/                    # Phase 4
│   ├── print.sh                # send a gcode file
│   ├── status.sh               # printer status snapshot
│   └── snapshot.sh             # short camera capture → captures/
└── captures/                   # (gitignored) camera output
```

## 7. Phases (one git commit each, in order)

- **Phase 1 — Repo mirroring (insurance).** `mirror/mirror.sh` enumerates the **Ankermgmt**
  org via `gh api orgs/Ankermgmt/repos` and `git clone --mirror` / `git remote update`
  each into `mirror/repos/`; plus a tracked, configurable list of **eufyMake** firmware
  repos (verified present: `eufyMake-Marlin`, `eufyMake-Marlin-M5C`,
  `eufyMake-Marlin-for-Competition`, `eufyMakePrusaSlicer-settings`, `eufyMake-linux-sdk`,
  `eufyMake-PrusaSlicer-Release`). Download release assets into `mirror/releases/` where
  they exist (via `gh release download` / API). Idempotent, re-runnable. `mirror/README.md`
  explains the why. `mirror/repos/` + `mirror/releases/` gitignored, scripts tracked.
- **Phase 2 — ankerctl service.** `ankerctl/docker-compose.yml` per §3/§4 (host networking,
  bind-mount `./data` → `/root/.config/ankerctl`, port 4470, pin to a released image tag not
  bare `latest` for reproducibility, with `build:` fallback to mirrored source).
  `ankerctl/BOOTSTRAP.md` with the exact `config import` command, per-OS `login.json` paths,
  and `pppp lan-search` verification. Native-macOS fallback documented here too.
- **Phase 3 — Slicer integration.** `docs/orcaslicer-setup.md`: add the M5 in OrcaSlicer as
  a physical printer pointed at the ankerctl web server (host:4470), using the PrusaLink-style
  upload; state the "Send and Print only" limitation; point to Orca's built-in M5 profile
  rather than duplicating settings.
- **Phase 4 — Ops niceties.** `scripts/print.sh`, `scripts/status.sh`, `scripts/snapshot.sh`
  (thin wrappers over the ankerctl CLI, resolving Docker-vs-native automatically) + a
  `justfile` (`just mirror | up | print FILE=… | status`).
- **Phase 5 — README + runbook.** Top-level `README.md`: ASCII architecture diagram,
  quickstart, bootstrap steps, troubleshooting (not discovered → same VLAN/subnet, host
  networking, printer awake; upload fails → webserver running?, firewall). Explicit note:
  firmware flashing + Klipper are out of scope; link to mirrored firmware source and stop.

## 8. Open questions (need your input before/while implementing)

1. **Service home (from §4):** Do you want the Docker stack to actually run on a **Linux
   box on the printer's LAN** (durable service), or is this **Mac** the host (→ native
   venv path is primary, Docker is documented-but-not-the-runtime)? *Default if you don't
   answer: author both; `just up` auto-selects native on macOS, Docker on Linux.*
2. **Flask bind address:** bind `127.0.0.1` (only slice on the same host — safest) or
   `0.0.0.0` (let other LAN machines send jobs — more convenient, slightly more exposed)?
   *Default: `127.0.0.1`, documented how to open it up.*
3. **GitHub remote:** you said "start a GitHub repository." Want me to `gh repo create` a
   **private** `m5-liberation` remote and push per-phase commits, or keep it local-only for
   now? *Default: local commits only; I'll offer to create/push the remote after approval.*
4. **Image pinning:** OK to pin ankerctl to a specific released tag/digest for
   reproducibility (with a documented update path), rather than `:latest`? *Default: yes,
   pin.*

## 9. Later / stubbed (not this pass)

- **OctoPrint** integration (kickoff leaves this as possibly-later): stub only.
- **Home Assistant** add-on (`ankermgmt-hassio-addons` exists and will be mirrored) — could
  be a future phase for dashboarding.

## 10. Verification plan (how "done" is proven per phase)

- P1: `mirror.sh` run twice → second run is a no-op update; `mirror/repos/` contains bare
  clones of all Ankermgmt repos + the eufyMake firmware set.
- P2: `docker compose config` validates; on a Linux LAN host `docker compose up` serves
  `http://<host>:4470`; `pppp lan-search` finds the printer. On macOS: native webserver
  serves 4470 and `pppp lan-search` finds the printer.
- P3: OrcaSlicer physical-printer test connection to `http://<host>:4470` succeeds.
- P4: `just status` returns a live snapshot; `just print FILE=…` starts a print.
- P5: README quickstart followed on a clean checkout reproduces the working stack.
