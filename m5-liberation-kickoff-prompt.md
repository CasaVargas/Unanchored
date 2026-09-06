# Claude Code Kickoff Prompt — "M5 Liberation"

Copy everything below the line into Claude Code from an empty project directory (e.g. `~/Projects/m5-liberation`) on a machine that lives on the same LAN as the printer.

---

You are setting up a project called **m5-liberation**: a fully local, cloud-free management stack for an AnkerMake M5 3D printer. Anker has abandoned this product line, so the goals are (1) remove all dependence on AnkerMake Studio and the AnkerMake cloud, and (2) archive everything needed to keep this printer alive indefinitely.

## Context

- Printer: AnkerMake M5 (stock firmware, Marlin 2.0.x fork, GPL source published by Anker).
- This machine is on the same LAN as the printer. The printer's IP should be treated as configurable, not hardcoded.
- I use Docker Compose for services, OrcaSlicer for slicing, and I want everything reproducible from this repo.
- The key community project is `Ankermgmt/ankermake-m5-protocol` on GitHub, which contains **ankerctl** — a CLI + web UI that speaks the M5's MQTT/PPPP protocols locally. It supports: web server control/monitoring, LAN printer discovery, G-code console over MQTT, camera capture, direct print-file upload, and receiving jobs from PrusaSlicer-derived slicers ("Send and Print" / physical printer upload).
- ankerctl bootstraps by importing `login.json` from an AnkerMake Studio/app installation (one-time credential harvest; username/password login is NOT supported). Locations vary by OS — check the repo README for exact paths and the `config import` command.

## Working rules

1. **Spec first.** Before writing any code or config, write `SPEC.md` describing the architecture, the phases below, decisions made, and open questions. Wait for my approval of SPEC.md before implementing.
2. **One commit per phase.** Initialize git. Each phase below is one commit with a clear message. Do not bundle phases.
3. **Never guess protocol details.** When you need specifics about ankerctl config, flags, ports, or the login.json import, read the actual upstream README/docs (clone the repo and read it) rather than inventing flags.
4. **Idempotent and documented.** Every script must be safe to re-run. The top-level README.md must let future-me rebuild this entire setup from scratch on a new machine.
5. **No cloud dependencies at runtime.** After the one-time login.json import, nothing in this stack may require AnkerMake/eufyMake servers.

## Phase 1 — Repo mirroring (insurance)

Create `mirror/mirror.sh` that clones or updates local mirrors (`git clone --mirror` / `git remote update`) of these GitHub repos into `mirror/repos/`:

- `Ankermgmt/ankermake-m5-protocol`
- `Ankermgmt/ankermake-m5-research` (verify exact name; mirror all repos in the Ankermgmt org if feasible via the GitHub API)
- `eufymake/eufyMake-Marlin` (the GPL M5 firmware source)

Also download release tarballs/assets where they exist into `mirror/releases/`. Add a README note in `mirror/` explaining why this exists (vendor is erasing AnkerMake from the internet). Add `mirror/repos/` and `mirror/releases/` to `.gitignore` but keep the scripts tracked.

## Phase 2 — ankerctl service

Create `ankerctl/docker-compose.yml` running ankerctl's web server:

- Use the upstream-recommended container approach if one exists (check the repo — there is Docker support); otherwise build from the mirrored source with a Dockerfile.
- Persist ankerctl config in a named volume or bind mount under `ankerctl/data/`.
- **Networking: use `network_mode: host`.** PPPP LAN discovery and MQTT to the printer rely on broadcast/direct LAN traffic; bridged NAT will break discovery. Document this tradeoff in the README.
- Write `ankerctl/BOOTSTRAP.md` documenting the one-time setup: where to find `login.json` on macOS and Windows, the exact `config import` command, and how to verify with `pppp lan-search`.

## Phase 3 — Slicer integration

Create `docs/orcaslicer-setup.md`: step-by-step for adding the M5 in OrcaSlicer as a physical printer pointed at the ankerctl web server (host/port), using the PrusaLink-style upload mechanism ankerctl exposes. Include the limitation that only "send and print immediately" works (no queueing on-printer). Include a sane starting M5 machine profile reference (Orca ships one — point to it rather than duplicating settings).

## Phase 4 — Ops niceties

- `scripts/print.sh <file.gcode>` — send a gcode file to the printer via ankerctl CLI.
- `scripts/status.sh` — quick printer status (MQTT monitor snapshot or web API query).
- `scripts/snapshot.sh` — grab a short camera capture to `captures/`.
- A `justfile` or `Makefile` tying it all together: `just mirror`, `just up`, `just print FILE=...`, `just status`.

## Phase 5 — README + runbook

Top-level `README.md`: architecture diagram (ASCII fine), quickstart, the bootstrap steps, troubleshooting section (printer not discovered → check same VLAN/subnet, host networking, printer awake; upload fails → web server running?, firewall). Note explicitly: firmware flashing and Klipper conversion are OUT of scope for this repo — link to the mirrored firmware source and stop there.

## Out of scope (do not do)

- Do not flash or modify printer firmware.
- Do not set up OctoPrint (may be a later phase; leave a stub note in SPEC.md).
- Do not attempt to bypass or crack authentication — the login.json import is the supported community method using my own account credentials.

Start now with SPEC.md and show it to me before implementing anything.
