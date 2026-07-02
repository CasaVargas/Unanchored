# Connecting slicers to the M5 (via ankerctl)

ankerctl exposes an **OctoPrint-compatible** print-host API on port **4470**. Any slicer
that can "upload to an OctoPrint host" can therefore send jobs to your AnkerMake/eufyMake
M5 through ankerctl — no cloud, no AnkerMake Studio.

Verified on this setup: `GET http://127.0.0.1:4470/api/version` returns
`{"api":"0.1","server":"1.9.0","text":"OctoPrint 1.9.0"}` — that response is what a
slicer's **Test** button checks, so the connection tests green.

## The one rule that applies to every slicer

In the slicer's **physical printer / print-host** settings:

| Field | Value |
|---|---|
| Host Type | **OctoPrint** |
| Hostname / IP / URL | `127.0.0.1:4470` (same machine) — or `THIS-MAC-LAN-IP:4470` (see below) |
| API key | **leave blank** (unless you set one via `ankerctl.py config set-password`) |

Then **Test** → should go green → slice → **Upload and Print** (a.k.a. "Send and Print").

### Two hard limitations (not bugs — how the protocol works)
- **Print-immediately only.** There is no on-printer job queue. "Upload and Print" starts
  the print now; plain "Upload" (store only) is not supported for a later start from the
  slicer. To print files already on a USB drive, use ankerctl's own **GCode** tab.
- **One printer at a time.** You have two printers on the account (Casey's Old AnkerMake at
  `192.168.1.185`, AnkerMake M5 at `192.168.1.115`). A slicer upload goes to whichever
  printer is **selected in the ankerctl navbar** (top-left dropdown). Switch it there
  before sending, and confirm on the **Home** tab that the right printer picked up the job.

## Local machine vs. slicing from another computer

- **Slicer runs on this Mac** (where ankerctl runs): use `127.0.0.1:4470`. Works as-is.
- **Slicer runs on another computer on your LAN:** ankerctl currently binds to
  `127.0.0.1` (localhost only), so a remote slicer can't reach it. Start it bound to all
  interfaces and point the slicer at this Mac's LAN IP:

  ```sh
  FLASK_HOST=0.0.0.0 ./run.sh
  ```
  Then in the slicer use `THIS-MAC-LAN-IP:4470` (e.g. `192.168.1.x:4470`). Only do this on
  a trusted LAN — it exposes the control UI to your whole network. Optionally protect it
  with `./vendor/ankerctl/.venv/bin/python vendor/ankerctl/ankerctl.py config set-password`
  and put that same key in the slicer's API-key field.

## Per-slicer notes

All of these use the OctoPrint host settings above; only the menu path differs.

### OrcaSlicer (best-tested, has a built-in M5 profile)
1. Add a printer → pick **AnkerMake M5** from Orca's built-in vendor list (gives you a
   sane machine profile, bed size, start/end gcode — don't hand-roll these).
2. Printer settings → **Connection** → Host Type **OctoPrint**, URL `127.0.0.1:4470`,
   API key blank → **Test**.
3. Slice → **Print** (uploads and starts). Creality Print, QIDIStudio, and ELEGOO Cura
   are OrcaSlicer forks — identical steps.

### PrusaSlicer / SuperSlicer
1. Printer Settings → **Physical Printer** → *Add* → set **Print Host Upload** → Host Type
   **OctoPrint**, Hostname `127.0.0.1:4470`, API key blank → **Test**.
2. For the machine profile (bed, nozzle, gcode flavor = Marlin), import an M5 profile —
   see "Where to get profiles" below; don't guess bed size/start-gcode.
3. Slice → the print-host **upload** icon → **Upload and Print**. (Hint: `Ctrl+Shift+G`
   slices and opens the upload dialog.)

### Bambu Studio
Bambu Studio is Orca-derived and can target a generic print host, but it's the least-tested
of the bunch and steers hard toward Bambu hardware. If it gives you trouble, use OrcaSlicer
instead — same engine, cleaner third-party-printer support.

### Cura (needs a plugin)
Cura has no built-in OctoPrint upload. Install the **OctoPrint Connection** plugin from
Cura's Marketplace, restart, then Settings → Printer → **Connect OctoPrint** → add
`127.0.0.1:4470`, API key blank. Use a Cura M5 profile (see below).

## Where to get M5 machine profiles

Use a real M5 profile rather than inventing bed size / start-gcode:
- **OrcaSlicer:** built in ("AnkerMake M5" vendor preset) — nothing to download.
- **PrusaSlicer / SuperSlicer:** `Ankermgmt/prusaslicer-ankermake-ce-profiles`, or
  eufyMake's own `eufymake/eufyMakePrusaSlicer-settings`.
- **Cura:** `Ankermgmt/cura-ankermake-ce-profiles`.

(These repos are part of the Phase-1 mirror set, so you'll have local copies.)

## Verify / troubleshoot

- Quick check without a slicer: `curl -s http://127.0.0.1:4470/api/version` → should return
  the OctoPrint JSON above.
- **Test fails / connection refused:** is `./run.sh` running? Right host — `127.0.0.1`
  locally, LAN IP + `FLASK_HOST=0.0.0.0` remotely? Firewall on the Mac blocking 4470?
- **Test passes but print doesn't start:** wrong printer selected in the ankerctl navbar,
  or the printer is asleep/offline (check the Home tab — PPPP badge must be green).
- **"Upload" without printing does nothing useful:** expected — only Upload-and-Print is
  supported (see limitations above).
