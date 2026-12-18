# Research: full local printer management

Written 2026-12-13. This is the research behind the roadmap for turning
Unanchored into one place to run an M5 or M5C: move, heat, level, tune, print,
manage files and manage slicer profiles. It records what other projects do,
what the published firmware supports, what is risky, and a plan in slices.

**Nothing in this document was tested on a printer.** It comes from reading
source code and other people's reports. The firmware on your printer may differ
from the published source. Each slice in the roadmap ends with a manual test
checklist for a real M5.

## How to read the confidence tags

Every printer-facing claim carries one tag.

| Tag | Meaning |
|---|---|
| **V** | Verified on a stock printer by someone. The note says who and how strong |
| **F** | Seen in the published firmware source (M5 `V8111_V3.0.75`, M5C `V8110_V3.0.21`) |
| **C** | Seen in open client source (ankerctl and forks). Code that sends a command is not proof the printer obeys it |
| **G** | Guess or inference. Not established |

"V (weak)" means one person, one printer, firmware version not recorded.

The Linux board inside the printer bridges MQTT to the motion controller. Its
software is closed. Every "the firmware has no filter" claim covers the motion
controller only.

## Summary

1. **G-code passthrough exists and is the main lever.** MQTT command 1043 sends
   one G-code line to Marlin. Basic use is verified on both models (V). Almost
   every control in ankerctl is G-code over 1043.
2. **Replies are unreliable.** Long replies are cut (V). `M503` returns a slice.
   A full settings editor cannot be built on it. Short single-line queries are
   the safe pattern.
3. **There is no proven fast stop.** In the M5 source `M112` and `M410` compile
   to nothing (F). On the M5C `M112` halts the controller until a power cycle
   (F). The only stop with hardware evidence is MQTT 1008 value 4 (V, weak),
   with unknown delay. The UI must say this and must never look like an
   emergency stop it cannot deliver.
4. **Several innocent-looking commands write EEPROM.** `G29` always saves (F).
   `M420 V` with an invalid mesh resets the mesh and saves (F). `G36` saves (F).
5. **Control needs MQTT, and MQTT needs keys.** PPPP on the LAN carries upload,
   camera and light only (C). Control and telemetry go over MQTT, through the
   vendor broker or a local broker. The local broker works on one reported M5
   (V, weak). Unanchored's own local broker still awaits its hardware check.
6. **Do not fake Moonraker.** Mainsail, Fluidd and Mobileraker need 75 to 106
   RPC methods, Klipper commands and 250 ms status pushes. Mimic the two
   OctoPrint upload routes for slicers and keep Unanchored's own small API.
7. **Unanchored is AGPL-3.0-or-later, so code can be reused.** Nearly every
   project here is GPL-3.0 or AGPL-3.0. Their code may be copied with its
   copyright and licence notices kept. Protocol facts, endpoint shapes and
   numbers can be reimplemented freely.

## Projects surveyed

Activity is the date of the last commit on the default branch, read on
2026-12-13. "Ideas only" was the rule when this survey was written.
Since 2026-12-14 Unanchored is AGPL-3.0-or-later, so it can take
code from every GPL, LGPL and AGPL project below, keeping their notices.

### AnkerMake-specific

| Project | Licence | Last commit | Borrow | Worth taking |
|---|---|---|---|---|
| Django1982/ankermake-m5-protocol (ankerctl fork) | GPL-3.0 | 2026-12-07 | Ideas only | G-code console, jog, mesh reader, Z offset flow, stored-file print, offline broker notes |
| Django1982/ankerctl_go_remake | GPL-3.0 | 2026-12-07 | Ideas only | Error notice names (1085, 1086). Its wiki protocol page contradicts its own code |
| jr551/ankerctl-ng | GPL-3.0 | 2026-10-15 | Ideas only | PPPP keepalive: Wi-Fi power save drops sessions silently |
| Ankermgmt/ankermake-m5-protocol (original) | GPL-3.0 | 2024-01-29, dormant | Ideas only | Baseline. Issue 48 documents reply truncation. PR 145 documents the M5C packet format |
| Ankermgmt/ankermake-m5-research | none | 2023-04-04, dormant | Facts only | Protocol notes. Contains typos |
| sondregronas/ankermake-hass-component | GPL-3.0 | 2026-09-13 | Ideas only | Best list of observed notices 1055 to 1098 |
| eufymake/eufyMake-PrusaSlicer-Release (vendor slicer) | AGPL-3.0 | 2025-03-24 | Ideas only | Event enum for notice 1000, vendor pressure advance values. Network layer is a closed plugin |
| eufymake/eufyMake-Marlin (M5 firmware) | GPL-3.0 | 2023-09-28 | Ideas only | Ground truth for G-code support |
| eufymake/eufyMake-Marlin-M5C | GPL-3.0 | 2024-08-30 | Ideas only | Same for the M5C |
| Klipper on M5 | — | forum thread, 2023 | — | One attempt on a spare mainboard. No config published. Out of scope |

No OctoPrint plugin for these printers was found.

### Printer hosts and interfaces

| Project | Licence | Last commit | Borrow | Worth taking |
|---|---|---|---|---|
| OctoPrint | AGPL-3.0 | 2026-12-10 | Ideas only | Command classes, 409 guards while printing, upload API shape |
| Bed Level Visualizer | MIT | 2026-12-06 | Yes, with notice | Mesh value regex, temperature report quieting with `M155` |
| EEPROM Marlin Editor | AGPL-3.0 | 2023-12-27 | Ideas only | Read, diff, write changed groups, then `M500` behind a confirm |
| Terminal Commands Extended | AGPL-3.0 | 2026-04-20 | Ideas only | Saved commands as data with `confirm`, `input`, `message` |
| Moonraker | GPL-3.0 | 2026-12-02 | Ideas only | Upload response shape, job queue rules, history |
| Mainsail | GPL-3.0 | 2026-12-13 | Ideas only | Presets with a fixed Cooldown button, slider lock, Z offset panel, maintenance reminders |
| Fluidd | GPL-3.0 | 2026-12-12 | Ideas only | Jog disabled until homed, cold-extrude guard with tooltip |
| KlipperScreen | AGPL-3.0 | 2026-12-11 | Ideas only | Preheat table, fine-tune panel |
| Mobileraker | non-commercial, not open | 2026-12-13 | No | Shows a client needs about 75 Moonraker methods |
| PrusaLink and Prusa-Link-Web | GPL-3.0 | 2026-12-10 | Ideas only | Small flat REST API for a Marlin-family printer |
| Repetier-Server | proprietary | not checked | No | Not read |

### Slicers and profiles

| Project | Licence | Last commit | Borrow | Worth taking |
|---|---|---|---|---|
| OrcaSlicer | AGPL-3.0 | 2026-12-13 | Ideas only | Preset format, calibration test mechanics |
| PrusaSlicer | AGPL-3.0 | 2026-11-24 | Ideas only | INI bundle format. Version 3.0 alpha moves to YAML |
| SuperSlicer | AGPL-3.0 | 2026-12-12 | Ideas only | Calibration flow ideas |
| Cura | LGPL-3.0 | 2026-12-10 | Reference by id | Definition and container stack format |
| Ankermgmt PrusaSlicer and Cura profiles | AGPL-3.0, LGPL-3.0 | 2023 | Ideas only | Already preserved |
| Ellis pressure advance tool, Marlin K-factor tool | GPL-3.0 | 2024, maintained | Ideas only | Pattern geometry is free to reimplement |
| Teaching Tech calibration | CC BY-SA 4.0 | 2026-02-14 | Ideas only | Poor fit for code |

Profile files in AGPL repositories are AGPL text too. Unanchored's presets
inherit by name and hold only the user's numbers, which is safe.

### Ecosystem

| Project | Licence | Last commit | Borrow | Worth taking |
|---|---|---|---|---|
| Spoolman | MIT | active | Yes, with notice | Field names and the `use` endpoint, for a compatible local ledger |
| klipper_estimator | MIT | active | Yes, with notice | Trapezoid planner model |
| ntfy, Gotify, apprise | Apache/GPL dual, MIT, BSD-2 | active | Protocols only needed | Self-hosted notification targets reachable with plain HTTP |
| Obico | AGPL-3.0 | active | Ideas only | Already used through its container |
| OctoEverywhere | AGPL-3.0 | active | Ideas only | Event logic: collapsed progress milestones, first-layer-done, bed cooled |
| Octolapse, moonraker-timelapse | AGPL-3.0, GPL-3.0 | 2026, 2023 | Ideas only | ffmpeg render settings. Position-synced capture is not possible here |
| Continuous Print, OctoFarm, FDM Monster | AGPL-3.0 | 2024, 2022, active | Ideas only | Bed-clear confirmation before the next job |
| PrintTimeGenius, PrintJobHistory | AGPL-3.0 | 2026, 2022 | Ideas only | Correct estimates from history |

`tools/watch.py` mirrors Obico's smoothing constants and formula from AGPL
source. Its docstring already says so. Weigh this when choosing a licence.

## What the printer accepts over the LAN

### Transports

| Transport | Carries | Needs | Confidence |
|---|---|---|---|
| PPPP (UDP 32108) | Discovery, file upload, start-on-upload, camera, light | Device ID only for the session. Camera needs the profile keys | V for discovery, upload-and-print and camera. One session at a time (V) |
| MQTT (TLS 8789) | Telemetry, print control, G-code passthrough, home, level, stored files | Per-printer AES key from a one-time vendor login, plus a broker | V through the vendor broker. V (weak) through a local broker for telemetry and pause, resume, stop |

Control over PPPP does not work. Print control sent that way returns an error
(V, weak). No telemetry is known on PPPP (C).

G-code passthrough through a **local** broker has not been demonstrated by
anyone (G). It is the single most important thing to confirm on hardware.

### MQTT commands that matter

| Code | Name | Payload | Use | Confidence |
|---|---|---|---|---|
| 1000 | Event notify | `{value}` | Print state | C. Value 8 was disputed: ankerctl says aborted, the vendor header says print heating. M5-Open's static analysis of one printer program agrees with the vendor header: 0 idle, 1 printing, 2 paused, 3 stopped, 4 completed, 5 levelling, 6 downloading, 7 level heating, 8 print heating, 9 preheat, 10 print download, 11 calibrating, 12 calibrate heating, 13 extrude heating, 14 extruding, 15 slicing. **One M5 (2026-12-18) reported 8 while heating for a LAN-started print, then 1, then 4 when it finished.** `tools/telemetry.py` still shows 8 and 4 as unknown, and shows 3 as printing, which this list calls stopped |
| 1001 | Print schedule | time, total, progress 0 to 10000 | Progress | C |
| 1003, 1004 | Nozzle, bed temperature | current and target in 1/100 °C | Telemetry | V for notices through vendor MQTT (Unanchored). Set form never used by an open client (G) |
| 1007 | Auto level | `{value: 0}` | Start levelling. Printer reports 50 progress points | C to start. V (weak) for progress |
| 1008 | Print control | 1 start, 2 pause, 3 resume, 4 stop, 5 print again, 6 cloud download and print | Job control | V (weak) for 2, 3 and 4. ankerctl sends both a flat and a nested payload every time, so the working form is unknown. M5-Open's static analysis of one printer program says the flat form (or an array of flat objects) is what the printer parses, and that `userId` and `adminUserId` are optional (M5-Open's older protocol note says `userId` is required). It also says **5 restarts the last job and 0 does nothing** on that build, while Django1982 saw 0 restart a print in February 2026. Firmware versions may differ, so treat **both 0 and 5 as restart** |
| 1009 | File list | 1 onboard, 0 USB | List stored files | V (weak, model not stated) |
| 1010 + 1008 value 1 | Select and start stored file | path, then start | Print a stored file | V (weak, model not stated) |
| 1021 | Z offset | `{value}`, assumed 0.01 mm | Read Z offset | V (weak) for reading. Unit is C |
| 1026 | Home | 0 = X and Y, 2 = all | Home | V (weak, model not stated) |
| 1027 | Status query | none | Ask for state notices | C |
| 1043 | G-code | `{cmdData, cmdLen}`, reply `{resData, resLen}` | Passthrough | V on M5 and M5C for basic use |
| 1052 | Layer | current and total layer | Telemetry | C |
| 1085, 1086 | Error codes | code and level | Runout or jam notices | C. Unanchored does not read them yet |

Commands a console and API must never send: 1029 factory reset, 1011 firmware
update, 1037 motor lock, 1042 advanced parameters, 2018 factory test, and 1034
rename, which is reported to crash the printer when a field is missing (C).

### How G-code passthrough behaves

| Fact | Confidence |
|---|---|
| One line per message. ankerctl paces lines 0.1 s apart | C |
| The motion controller has no command whitelist | F |
| Lines must start with `G` or `M`. Line-numbered and `T` lines are dropped | F |
| Lines are capped at 63 characters | F |
| A line starting with `^` runs out of band as an M-code. A `#M…` suffix on a `G` line runs as a hidden command | F |
| Long replies are cut. `M503` returns a middle slice | V (M5, Ankermgmt issue 48) |
| "328-byte buffer" and "send `M114` to drain the rest" | G. One commit, no captured output |
| While printing, only `M114`, `M115`, `M116`, `M155`, `M290`, `M420`, `M3003`, `M3034` run at once. Everything else waits behind queued moves | F |
| Whether the Linux board forwards 1043 during a print at all | G |

Design consequence: send one short query at a time, expect one short reply, and
treat every reply as possibly incomplete. Never parse a reply and act on it
without checking that it is whole.

## Feature matrix

How each wanted feature could work on a stock printer. "Path" names the
transport and command. "Others" names the project with the best version.

| Feature | Others | Path on a stock M5 / M5C | Confidence | Notes |
|---|---|---|---|---|
| Read temperatures, progress, layer | ankerctl, HA component | MQTT notices 1001, 1003, 1004, 1052 | V via vendor MQTT. Local broker awaits Unanchored's check | Exists today |
| Set nozzle and bed temperature | ankerctl, Mainsail presets | 1043 `M104 S`, `M140 S` | C. The M-codes are F | Clamp to model limits before sending |
| Cooldown | Mainsail | 1043 `M104 S0`, `M140 S0`, `M106 S0` | C | |
| Part fan | Mainsail | 1043 `M106 S0-255`, `M107` | F. No client sends a non-zero value | |
| Speed and flow override | Mainsail, OctoPrint | 1043 `M220 S`, `M221 S` | F | Firmware does not clamp these. Unanchored must |
| Home | ankerctl, Fluidd | 1043 `G28`, or MQTT 1026 | V for `G28` over 1043 (M5C, and long M5 use) | A hot `G28` purges 15 mm and waits 10 s (F) |
| Jog | ankerctl, Fluidd | 1043 `G91`, `G0 X±d F3000`, `G90` | C | Firmware refuses motion before homing (F). Soft endstops are on (F) |
| Motors off | Mainsail | 1043 `M84` | F | Clears homed state. Never while printing |
| Auto bed levelling | ankerctl | MQTT 1007. Not raw `G29` | C to start, V (weak) for progress | `G29` on the M5 heats to 180/60 °C, probes 49 points and always saves EEPROM (F). A failed probe wipes the mesh (F) |
| Mesh view | ankerctl, Bed Level Visualizer | 1043 `M420 V`, parse 7 × 7 rows | C. Format differs: M5 source prints `Bilinear Leveling Grid`, M5C source prints `BL-Grid-N`. Seven rows exceed one reply | With an invalid mesh `M420 V` resets and saves (F). Needs a confirm |
| Z offset read | ankerctl | 1043 `M851`, or notice 1021 after 1027 | F for `M851`. V (weak) for 1021 | |
| Z offset live adjust | ankerctl, Mainsail | 1043 `M290 Z±d` | F: ±2 mm per call, shifts the probe offset in RAM, runs at once even while printing | Unanchored caps steps at 0.05 mm |
| Z offset save | ankerctl | 1043 `M500` | F: saves **all** RAM settings, including mesh, Z alignment and probe threshold | Confirm every time |
| G-code console | ankerctl, OctoPrint | 1043 | V for basic use | Deny list and confirm class on by default. See risks |
| Saved macros | Terminal Commands Extended | Host-side records, sent line by line over 1043 | C | Each line passes the same safety filter |
| Start a print (upload) | ankerctl | PPPP upload, then END | V (wide use). Unanchored: simulation only | Exists today behind typed confirmation |
| Pause, resume, stop | ankerctl | MQTT 1008 | V (weak) | Exists today. Payload form to settle on hardware |
| Emergency stop | OctoPrint, Fluidd | **None proven.** `M112`, `M410` do nothing on M5 (F). 1008 stop has unknown delay | G | Tell the user to use the power switch |
| Files on the printer: list | ankerctl | MQTT 1009 | V (weak, model not stated) | Read-only |
| Files on the printer: print stored | ankerctl | MQTT 1010, wait for 1044, then 1008 value 1 | V (weak, model not stated) | |
| Files on the printer: delete | — | MQTT 1032 exists by name only | G | Not offered |
| Upload without printing | ankerctl 1.13 | PPPP upload, no END | C. Where the file lands is unknown | Unanchored has this in simulation |
| Host file library | Mainsail | Files stay on the Mac. No printer involved | — | Fully testable without hardware |
| Read firmware settings | EEPROM Marlin Editor | 1043 `M503` plus single queries (`M851`, `M900`, `M115`) | V that `M503` is cut | Show what arrived and mark it incomplete |
| Change firmware settings | EEPROM Marlin Editor | 1043 single commands, then `M500` | F | Short allowlist only. See risks |
| Camera | ankerctl | PPPP | V (Unanchored) | M5 only. The M5C has no camera |
| Light | ankerctl | PPPP JSON command | C | M5 only |
| Slicer upload | OctoPrint API | Unanchored serves `GET /api/version` and `POST /api/files/local` | V that slicers accept two routes (ankerctl does this) | Never auto-start on `print=true` |

## What Marlin on these printers supports

From the published source. Version read: M5 `V8111_V3.0.75` at the commit in
`sources.lock.json`, M5C `V8110_V3.0.21` at the commit in `extras.lock.json`.
All F unless marked.

### Limits

| | M5 | M5C |
|---|---|---|
| Bed | 235 × 235 mm | 220 × 220 mm |
| X travel | -1 to 235 | -15 to 225 |
| Y travel | -5 to 248 | -23 to 232.5 |
| Z travel | 0 to 250 | 0 to 250 |
| Max nozzle target | 260 °C | 310 °C (the vendor app caps at 300) |
| Max bed target | 100 °C | 115 °C |
| Min extrude temperature | 165 °C | 160 °C |
| Legacy max speed X/Y | 250 mm/s | 250 mm/s |
| After `M4899 T3`, max speed X/Y | 600 mm/s | 600 mm/s |
| After `M4899 T3`, default accel | 6000 mm/s² | 6000 mm/s² |
| After `M4899 T3`, `M201` ceiling | 8000 mm/s² | 6000 mm/s² |
| Linear advance default K | 0.06 | 0.05 |
| Emergency parser | defined but not wired | off |

`M4899` has four modes. `T0` is legacy. `T1` reloads EEPROM over RAM. `T2` and
`T3` both give the fast limits. On the M5C, `T2` and `T3` also change the X and
Y driver mode. The mode is not saved and persists until reboot, so a later job
can run faster than its slicer intended.

`M593` has no handler. The firmware answers with its unknown-command message.

### Common codes

| Code | Support | Limits and behaviour |
|---|---|---|
| `G28` | yes | Sensorless X and Y. With a hot nozzle it purges 15 mm, waits 10 s and wipes. Repeated Z failure halts the printer |
| `G29` | yes | Bilinear, 7 × 7, nozzle as probe. M5 heats to 180/60 °C first, M5C does not heat. **Always saves EEPROM** |
| `G36` | yes | Anker dual-Z alignment. Moves one Z motor. Saves EEPROM. Can halt |
| `M104`, `M109`, `M140`, `M190` | yes | Clamped to the targets above |
| `M105`, `M155` | yes | Temperature report and auto-report interval |
| `M106`, `M107` | yes | One part fan |
| `M114`, `M115`, `M119` | yes | Position, capabilities, endstops |
| `M201`, `M203`, `M204`, `M205` | yes | Clamped per mode. Classic jerk, no junction deviation |
| `M211` | yes | Soft endstops on or off |
| `M220`, `M221` | yes | **No clamp in firmware** |
| `M290` | yes | ±2 mm per call. Also shifts `M851` Z. Not saved |
| `M301`, `M303`, `M304` | yes | PID values and autotune |
| `M302` | yes | Allows cold extrusion |
| `M420` | yes | `S`, `Z` fade, `V` print. Invalid mesh: reset and save |
| `M421` | yes | Edit one mesh point |
| `M500` to `M504` | yes | EEPROM on. `M502` resets RAM only |
| `M851` | yes | Probe Z offset. ±5 mm (M5), ±20 mm (M5C) |
| `M900` | yes | K from 0 to 10. The fast mode uses a different advance path, so K does not transfer between modes |
| `M906`, `M913`, `M914`, `M569` | yes | Driver current, thresholds and mode |
| `M997` | yes | Reboots the motion controller |
| `M112`, `M108`, `M410` | M5: no effect. M5C: queued, `M112` halts | See risks |
| `M73`, `M412`, `M413`, `M600`, `M125`, `G27`, `G10`, `G11` | no | Not compiled |
| `M20` to `M30` | no | No SD support. Files live on the Linux board |
| `M150`, `M355`, `M42`, `M0`, `M1` | no | Not compiled |
| `M593` | no | No input shaping |

Pause, resume and stop inside the printer are `M2022`, `M2023`, `M2024`. They
only work inside the Linux board's own packet format, not as plain lines.
Pause parks at X10 Y0 without retracting and leaves heaters on. Whether a 1043
line can reach them is unknown (G).

### Anker-specific codes worth knowing

| Code | Does | Danger |
|---|---|---|
| `M4899 T0..3` | Motion mode | Medium |
| `M4201`, `M4203`, `M4205` | Like `M201`, `M203`, `M205` but always use the fast limits | Medium |
| `M4204` | Acceleration with no clamp | High |
| `M116` | Version report | None |
| `M2004 S1` | Disables the must-home check | High |
| `M2003`, `M2006`, `M915` | Stall and driver thresholds | Medium |
| `M2030` (M5) | Has an out-of-bounds write bug | High. Never send |
| `M3003 V` (M5), `M3020 V` | Sets the probe threshold and saves EEPROM | High |
| `M3013 W` | Overwrites the nozzle board serial number | High |
| `M3031` | Enters factory test mode | High |
| `M2201` to `M2204` (M5C) | Factory calibration. Heats to 230 °C and moves | High |

## Risks

### Commands the console denies by default

The denylist is on by default. Turning it off is a per-session choice with a
typed confirmation, and it never applies to macros.

| Class | Commands | Why |
|---|---|---|
| Never sent | `M2030`, `M3013`, `M3031`, `M2004`, `M997`, `M575`, `M4204`, `M2201` to `M2204`, `M3003 V`, `M3020 V`, lines starting with `^`, `G` lines containing `#M`, lines over 63 characters, MQTT 1011, 1029, 1034, 1037, 1042, 2018 | Firmware bug, factory state, reboot, serial link, or hidden execution |
| Denied unless unlocked | `M502`, `M303`, `M301`, `M304`, `M92`, `M906`, `M913`, `M914`, `M915`, `M569`, `M2003`, `M2006`, `M211 S0`, `M302`, `M120`, `M121`, `M111`, `M85`, `M421`, `M4201`, `M4203`, `M4205`, `M4899 T1`, raw `G29`, `G34`, `G36`, `M48`, `M112` | Changes calibration or disables a safety. `M112` on an M5C needs a power cycle |
| Confirm every time | `M500`, `M501`, `M420 V`, `M420 S`, `M851 Z`, `M900`, `M201`, `M203`, `M204`, `M205`, `M4899 T2/T3`, `M18`, `M84`, `M81`, any heating, any motion | Writes EEPROM, may write EEPROM, moves or heats |
| Refused while printing | All motion, homing, `M18`, `M84`, `M104 S0`-class changes unless sent from the tuning panel, `M420 S0`, `M502` | Would ruin or endanger the running job |

### Things that can damage the printer or lose state

| Risk | Detail | Mitigation |
|---|---|---|
| EEPROM writes hidden in other commands | `G29`, `G36`, and `M420 V` or `M420 S1` with a bad mesh all save (F) | Classify by effect, not by name. Show "this saves to the printer" in the confirm |
| `M500` saves everything | A wrong RAM value becomes permanent together with the one you meant | Read back and show a diff where replies allow. Keep a host-side record of every confirmed write |
| `M502` then `M500` | Wipes mesh, Z offset, Z alignment and probe threshold. Source defaults may not suit the unit | Denied by default |
| No fast stop | See summary | No button labelled emergency stop. A "Stop print" button, and a visible note to use the power switch |
| Lost replies | A command may run even when no reply arrives (C) | Never auto-retry. Say "check the printer" |
| Stale state | The M5 reports state only on change. Idle is not proven during console motion | Fail closed. Motion and heat need a fresh state and an explicit confirm |
| `1008` value 0 or 5 restarts a job | ankerctl's cancel path sends 0. One firmware analysis says 5 is the restart and 0 does nothing | Unanchored never sends 0 or 5 |
| Hot `G28` extrudes | 15 mm purge at the bed edge (F) | Warn when the nozzle is above the minimum extrude temperature |
| Speed and flow without clamps | `M220`, `M221` accept anything (F) | Unanchored clamps to 10 to 300 % and 50 to 150 % |
| `M4899 T3` persists | Later jobs inherit fast limits | Show the mode. Offer `M4899 T0` in the cooldown macro |
| Truncated mesh or settings | Glued or missing numbers (C) | Reject a mesh that is not exactly 7 × 7 valid numbers. Never write back values parsed from a partial reply |
| M5C differences | Different packet header, no camera, no emergency parser | Model-specific code paths. M5C stays simulation only until someone tests |

### Needs hardware before it can be trusted

In order of how much the roadmap depends on each.

1. G-code passthrough through Unanchored's local broker.
2. How much of an `M420 V` and `M503` reply arrives, and whether repeats help.
3. Which 1008 payload form works. Try flat first: one firmware analysis says
   it is the form the printer parses.
4. Whether notice 1000 changes during console motion and heating.
5. Whether 1043 lines run during a print, and how late.
6. Whether `M2025` or `M410` stops a move.
7. `M290` followed by `M851` and notice 1021: the unit and the read-back.
8. Where an upload without END lands, and whether 1009 lists it.
9. Anything at all on an M5C.
10. ~~Whether `M4899` in an uploaded file ends a LAN print early.~~ It did
    not, on one M5. See
    [the M4899 start test](print-quality.md#result-on-one-m5-2026-12-18).

## Architecture proposal

Build on what exists. `tools/slicer.py` already serves `Liberator.html` on
loopback with connected features switched on, and `tools/live.py` already holds
an identity-bound MQTT session that sends 1008.

```
Liberator.html  (one file; control panels appear only when served by the server)
      |
      |  loopback HTTP, token, Origin and Host checks
      v
tools/slicer.py           existing server on 127.0.0.1:4472, grows /api routes
      |
      v
tools/safety.py           NEW. One table: classify(line, model, state)
      |                   -> allow / confirm / unlock / never. Limits per model.
      v
tools/transport.py        NEW. One Printer interface, one verified device.
      |                   gcode(line) -> Reply(text, complete)
      |                   command(type, data), status(), upload(), camera()
      +--> MQTT   (tools/live.py Feed: telemetry, 1008, 1043, 1007, 1026)
      +--> PPPP   (tools/local.py, tools/printer_link.py: upload, camera)
      +--> Sim    (experiments/printer_sim.py: backs every test)
```

**Transport.** One interface with three backends. It serialises commands, one
at a time. It never retries. Every reply carries a `complete` flag, false when
the text looks cut. It binds to one device fingerprint, as `printer_link.py`
does today.

**Safety.** One table used by buttons, macros and the console alike, so there
is no second path around it. It enforces temperature and travel limits per
model before anything is sent. It needs a fresh print state for anything that
moves or heats, and refuses motion while printing with HTTP 409.

**API.** Two parts on the same loopback server.

- Unanchored's own API, modelled on PrusaLink v1: flat `GET /api/v1/status`,
  `GET /api/v1/job`, and explicit verbs for actions. Each action takes a
  one-time confirmation token issued for that exact action and device.
- OctoPrint-compatible upload for slicers: `GET /api/version` and
  `POST /api/files/local`. A slicer's `print=true` stores the file and marks
  it requested. It answers `effectivePrint: false`. The start still needs the
  confirmation in the Unanchored UI.

No Moonraker emulation. It would be 3000 to 5000 lines, the link cannot feed
it, and its clients skip confirmations and need LAN binding.

**UI.** `Liberator.html` stays one file that works from disk. Opened from disk
it remains the offline viewer. Served by the server it gains tabs: Control,
Tune, Level, Console, Files, Profiles. No external libraries. The mesh view is
a 2D heat map.

**Simulator.** `experiments/printer_sim.py` models a Marlin printer behind the
transport interface: temperatures that ramp, position, homed flags, a 7 × 7
mesh, probe offset, RAM versus EEPROM, and the model limits. It can cut
replies, print the mesh in either format, drop a reply, and report notice 1000
in the vendor's numbering. It models an M5 and an M5C. Tests use it with the
standard library only. It proves Unanchored's logic, never the printer.

**Reference sources.** If the sources read for this research are worth
preserving, they belong in a new lock file, for example
`references.lock.json` sealing `data/references`: the Home Assistant
component, Bed Level Visualizer, Prusa-Link-Web's API specification and
Spoolman. `sources.lock.json` stays untouched. The vendor slicer source and
the M5C firmware are already in `extras.lock.json`. This is a proposal only.
No lock file was added.

## Roadmap

Ranked by value to an owner and by how much can be built and tested without a
printer. Each slice ships alone as a draft pull request with simulator tests,
docs that state what is unverified, and a manual checklist for an M5.

"Sim" means fully testable in simulation. "HW" means its real value depends on
a hardware fact from the list above.

| # | Slice | What you get | Depends on | Size | Hardware risk |
|---|---|---|---|---|---|
| 1 | **Safety core and simulator** | `tools/safety.py` command table and limits, `experiments/printer_sim.py`, transport interface | — | M | None. Sim |
| 2 | **Probe and read-only console** | G-code over 1043 with a read-only allowlist (`M105`, `M114`, `M115`, `M119`, `M851`). A guided probe that runs the safe checks and saves a report with no identifiers | 1 | M | Low. Turns nine unknowns into facts |
| 3 | **Temperatures and fan** | Set nozzle and bed, presets, Cooldown, fan. Limits per model | 1, 2 | S | Low. Heat only, clamped |
| 4 | **Move and home** | Home, jog with step sizes, motors off. Homed interlock. Refused while printing | 1, 2 | M | Medium. Motion |
| 5 | **Live tuning** | Speed and flow overrides, Z babystep during a print, Z offset read. Save behind a confirm | 1, 2 | M | Medium. `M500` |
| 6 | **Levelling and mesh view** | Start levelling with 1007, read the mesh, heat map, keep history and compare | 1, 2 | M | Medium. Reply size, hidden save |
| 7 | **Console and macros** | Full console with the denylist and confirm classes, saved macros as data | 1, 2 | M | Medium |
| 8 | **Print control tidy-up** | One job panel. Stop that never sends restart. Honest wording on stop latency | 1 | S | Medium. 1008 form |
| 9 | **Slicer upload endpoint** | OctoPrint-compatible two routes in Unanchored, so slicers send without ankerctl. Never auto-start | 1 | S | Low. Sim |
| 10 | **Host file library** | Files on the Mac with metadata card: time, filament, layers, thumbnail, G-code check result | — | M | None |
| 11 | **Printer files** | List stored files, print a stored file with confirmation | 1, 2 | M | High. Weak evidence |
| 12 | **Firmware settings** | Read what `M503` returns, single-value edits from a short allowlist, `M500` behind a confirm, host-side backup | 5, 7 | L | High. Truncation |
| 13 | **Preset fix and lint** | Fix the Orca `version` key and the PrusaSlicer parent name in `filament_preset.py`. Lint presets | — | S | None |
| 14 | **Profile studio: resolve and compare** | Flatten Orca and PrusaSlicer presets through inheritance, show where each value comes from, diff two presets | 13 | M | None |
| 15 | **Profile studio: edit and export** | Form editor for filament, process and machine presets. Export `.orca_filament`, `.orca_printer` and PrusaSlicer bundles | 14 | M | None |
| 16 | **Calibration kit** | Pressure advance line and pattern generator, temperature tower post-processor, max flow spiral, results written into a preset | 13 | M | Medium. Untested prints |
| 17 | **Notifications and history** | Local notifications (macOS, ntfy, webhook), print history and totals, bed-cooled notice | — | M | Low |
| 18 | **Timelapse** | Interval and per-layer snapshots from the camera, rendered with ffmpeg | camera | M | Low. M5 only |
| 19 | **Spool ledger and print plan** | Filament tracking with Spoolman field names. A staged plan with a bed-clear tick. No auto-start | 10, 17 | M | Low |
| 20 | **Home Assistant, read-only** | Opt-in MQTT discovery of sensors. No control entities. No serial in topics | 17 | M | Low |
| 21 | **M5C transport** | The 24-byte packet variant, model-specific limits, no camera | 1 | M | High. No M5C here |

Suggested order: 13 first because it fixes a likely live bug. Then 1 and 2,
because every control slice stands on them and slice 2 produces the hardware
report that decides how 5, 6, 11 and 12 can work. Then 3, 4, 9 and 10.

### The big-dream list

Ranked by value, then feasibility.

1. One page that shows the printer and lets you heat, move, level and print,
   with no vendor app. Slices 1 to 8.
2. Slice, check, send and start from any slicer with no ankerctl and no cloud.
   Slices 9 and 10.
3. A mesh map that tells you whether the bed is the problem. Slice 6.
4. A profile studio that explains where every slicer value comes from and
   turns calibration results into presets. Slices 13 to 16.
5. A print log, filament ledger and notifications that work offline.
   Slices 17 and 19.
6. Timelapse from the built-in camera. Slice 18.
7. Firmware settings editing. Slice 12. Lowest feasibility because replies
   are cut.
8. M5C parity. Slice 21. Blocked on a tester.

Dropped from the dream, with reasons: Moonraker or Mobileraker compatibility
(too large, unsafe defaults), an emergency stop button (not deliverable),
position-synced timelapse (needs round trips the link cannot do), automatic
queue start (breaks the rule that every start is confirmed).

### Manual test checklist for slice 2

The console now exists. Use the fuller list in [console.md](console.md#manual-checks-on-a-real-m5).

### What the first hardware run changed

One M5 on the local broker, 2026-12-13. Details in
[console.md](console.md#seen-on-one-real-m5-local-broker).

Facts: passthrough works. A reply is one message on `command/reply`, a 32-byte
window (64 for `M114`) of which 21 bytes are queue status. `M114` reads whole.
`M105` and `M851` are cut before their useful value. `M115` and `M119` look
unsupported. Follow-up commands do not return the rest.

Effect on the roadmap above:

| Slice | Was | Now |
|---|---|---|
| 3 Temperatures and fan | Set and read | Unchanged. Temperatures come from MQTT notices, not `M105` |
| 4 Move and home | Homed interlock from the `G28` reply | Built. Homed means an acknowledged `G28`. Position comes from `M114`, trusted when two reads in a row agree. Idle is learned with status query 1027, which one M5 answered. Position is trusted when three `M114` lines in a row are identical. Ran on one M5. See [motion.md](motion.md) |
| 5 Live tuning | Z offset read with `M851` | Built, send only. `M851` cannot be read. The panel shows the steps sent this session, and the Z value from the status reply (1021), which followed `M290` in 1/100 mm on one M5. See [tuning.md](tuning.md). Nothing tested during a print |
| 6 Levelling and mesh view | Read the mesh with `M420 V` | Built: start levelling with 1007 and show progress. No mesh view. The `M503` test below failed, so the mesh cannot be read. See [levelling.md](levelling.md). Untested on hardware |
| 7 Console and macros | Show replies | Built. Replies are a short preview and the panel says so. See [console.md](console.md) |
| 12 Firmware settings | Read `M503`, edit, save | No reading. Moved to the hardware-dependent milestone. What remains is a short list of single-value setters behind confirms, with no read-back |

The deciding test was one `M503`, a pure read, followed by four `M114`. It
returned `echo:  G21` in a 32-byte window and nothing after. `M420 V` was not
sent. It saves when the mesh is invalid, and the `M503` result already shows
it would be cut the same way.

Not ruled out: a different firmware version, or the vendor broker, giving
larger windows. Neither was available on this printer.

Run on an idle, cold M5 with a clear bed and a hand near the power switch.
Send nothing else between steps. Do not send `M112`, `M500` or `M502`.

1. `M115`. Expect a firmware string. Note the version and the reply length.
2. `M114`. Expect one position line.
3. `M105`. Expect temperatures that match the screen.
4. `M851`. Expect the probe offset. Note it.
5. `M119`. Expect endstop states.
6. Run the same five through the **local** broker if you use one. This
   settles whether passthrough works without the vendor.
7. Watch the monitor while doing the above. Note any change in print state.

Later slices carry their own lists. The riskier checks (mesh read, `M290`
read-back, a stop during a slow move, 1008 payload forms) belong to slices 5,
6 and 8.

## Sources

Read as source, at the commits pinned in `sources.lock.json` and
`extras.lock.json` where they exist there:

- Django1982/ankermake-m5-protocol, Django1982/ankerctl_go_remake,
  jr551/ankerctl-ng, Ankermgmt/ankermake-m5-protocol (including issue 48 and
  pull request 145), Ankermgmt/ankermake-m5-research
- sondregronas/ankermake-hass-component
- eufymake/eufyMake-Marlin, eufymake/eufyMake-Marlin-M5C,
  eufymake/eufyMake-PrusaSlicer-Release, eufymake/eufyMakePrusaSlicer-settings
- OctoPrint, jneilliii/OctoPrint-BedLevelVisualizer, the EEPROM Marlin Editor
  and Terminal Commands Extended plugins
- Arksine/moonraker, mainsail-crew/mainsail, fluidd-core/fluidd,
  KlipperScreen, prusa3d/Prusa-Link and Prusa-Link-Web
- SoftFever/OrcaSlicer, prusa3d/PrusaSlicer (2.9.4 and master),
  supermerill/SuperSlicer, Ultimaker/Cura, the Ankermgmt profile repositories
- Donkie/Spoolman, klipper_estimator, Obico, OctoEverywhere, Octolapse,
  moonraker-timelapse, Continuous Print

Not read as source: Repetier-Server and OctoApp (closed), Printago (nothing
found). Release dates were not checked, only commit dates.
