# Design: Bench

Liberator's dashboard should feel like a well-made machine panel: calm,
light, and exact. This file is the source of truth for how it looks. Change
it before changing the page.

## Rules

1. **Orange means hot or moving.** Heat, progress and anything that makes
   the printer act. Never decoration.
2. **Red only for stopping.** Stop print and errors.
3. **One dark surface.** The camera and the G-code viewer are dark, like a
   screen set into the panel. Everything else is light.
4. **Black is the main action.** One filled black button per panel at most.
5. **Plain words.** Name things by what the owner does, not by how the
   code works. No per-panel warning tags. Say what is untested once, where
   it matters.
6. **Works from disk.** No web fonts, no network, no build step. The system
   font is the typeface.

## Colours

| Name | Value | Use |
|---|---|---|
| Page | `#E6E9EC` | Background behind panels |
| Rail | `#DADFE3` | Left navigation |
| Panel | `#FFFFFF` | Cards |
| Field | `#F4F6F7` | Buttons, inputs, quiet fills |
| Line | `#C9D0D6` | Borders and dividers |
| Ink | `#15181C` | Text and the main action |
| Ink 2 | `#3B434C` | Secondary text |
| Muted | `#47505A` | Help text. Still passes 4.5:1 on Panel and Page |
| Heat | `#E8590C` | Hot, moving, progress |
| Cool | `#1D5FA8` | Bed line in charts, fan, links to info |
| OK | `#1E6B45` | Passed checks, links |
| Stop | `#A3260B` | Stop and errors |
| Screen | `#1B2026` | Camera and viewer background |

## Layout

- A left rail with seven pages: Print, Move and heat, Files, Filament,
  Slicer profiles, History, Settings. Below 820 px wide the rail becomes a
  strip across the top that scrolls sideways.
- A panel is a white card with a 14 px radius and no shadow.
- Panel titles are 17 px semibold. Page titles are 30 px.
- Buttons are at least 40 px tall. Numbers use tabular figures.

## Pages and what lives on them

| Page | Panels |
|---|---|
| Print | Connect, camera, printer status, live tuning, timelapse, temperature history |
| Move and heat | Temperature and fan, move, bed levelling, console |
| Files | Prepare a job, G-code viewer, file library, files on the printer |
| Filament | Spools and the print plan |
| Slicer profiles | Profile studio, calibration kit |
| History | Print history, notifications |
| Settings | Local broker, firmware settings, Home Assistant |

Opened from disk with no server, the page has no rail. It is the offline
report and G-code viewer, in the same colours.

## Status

The first pass applies the colours, the rail and the page grouping to the
existing panels. Not done yet: rewording every panel, the progress ruler,
a printer picker in the rail, and a phone-first pass.
