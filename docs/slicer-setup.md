# Connecting slicers to the M5 (via ankerctl)

ankerctl exposes an **OctoPrint-compatible** print-host API on port **4470**. Any slicer
that can "upload to an OctoPrint host" can therefore send jobs to your AnkerMake/eufyMake
M5 through ankerctl. The pinned reference still uses cloud MQTT for status.

Verified on this setup: `GET http://127.0.0.1:4470/api/version` returns
`{"api":"0.1","server":"1.9.0","text":"OctoPrint 1.9.0"}` — that response is what a
slicer's **Test** button checks, so the connection tests green.

## Target selection in the pinned Python build

Use OctoPrint with `127.0.0.1:4470`. Set the slicer API key if the server
requires one. When multiple printers are configured, start ankerctl with
`PRINTER_INDEX` set to the intended zero-based index. Confirm its identity
before every transfer, especially after configuration changes. A missing or
invalid request index can fall back to the active printer. Separate ports
alone do not guarantee routing.

Upload without printing is supported by the v1.13.0 endpoint. Verify the file
on the device. Immediate printing can be refused when MQTT status is
unavailable. The version check only tests the local HTTP server. See the
[offline assessment](offline.md) before attempting a job.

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

Ready-made host presets are in [profiles](../profiles/README.md). Cura's
built-in and community M5 profiles, and eufyMake's PrusaSlicer bundle, leave out
`M4899 T3`. Without it, the printer stays in its slow legacy motion mode. See
[print quality](print-quality.md).

## Where to get M5 machine profiles

Use a real M5 profile rather than inventing bed size / start-gcode:
- **OrcaSlicer:** built in ("AnkerMake M5" vendor preset) — nothing to download.
- **PrusaSlicer / SuperSlicer:** `Ankermgmt/prusaslicer-ankermake-ce-profiles`, or
  eufyMake's own `eufymake/eufyMakePrusaSlicer-settings`.
- **Cura:** built in (AnkerMake M5 / M5C), or `Ankermgmt/cura-ankermake-ce-profiles`.

The Phase 0 backup includes the two Ankermgmt profile repositories. The extras
snapshot adds `eufymake/eufyMakePrusaSlicer-settings`. The slicer snapshot
(`slicers.lock.json`) keeps the OrcaSlicer 2.5.3 installers for macOS and Linux.
For diagnostics run the [offline checks](offline.md). HTTP 409 on the
printer status endpoint means the reference lacks a recent MQTT update.
