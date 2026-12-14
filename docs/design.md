# Design: Bench

Unanchored's dashboard should feel like a well-made machine panel: calm
and exact. It is dark by default, with a light theme one click away. This file is the source of truth for how it looks. Change
it before changing the page.

## Rules

1. **Orange means hot or moving.** Heat, progress and anything that makes
   the printer act. Never decoration.
2. **Red only for stopping.** Stop print and errors.
3. **The screen is the darkest thing.** The camera and the G-code viewer
   are darker than any panel in both themes, like a screen set into it.
4. **Ink is the main action.** One filled button per panel at most, in the
   text colour: near-white on dark, black on light.
5. **Plain words.** Name things by what the owner does, not by how the
   code works. No per-panel warning tags. Say what is untested once, where
   it matters.
6. **Works from disk.** No web fonts, no network, no build step. The system
   font is the typeface.

## Colours

Every colour is a CSS variable set on `body`. Nothing else in the page
names a colour, except the viewer's own drawing and text on the screen.

| Name | Dark | Light | Use |
|---|---|---|---|
| Page | `#0F1215` | `#E6E9EC` | Background behind panels |
| Rail | `#0A0C0F` | `#DADFE3` | Left navigation |
| Panel | `#181C21` | `#FFFFFF` | Cards |
| Field | `#222930` | `#F4F6F7` | Buttons, inputs, quiet fills |
| Line | `#39424C` | `#C9D0D6` | Borders |
| Line 2 | `#2A3139` | `#E1E5E8` | Dividers inside a card |
| Ink | `#F1F3F5` | `#15181C` | Text and the main action |
| On ink | `#15181C` | `#FFFFFF` | Text on an ink button |
| Ink 2 | `#C3CAD2` | `#3B434C` | Secondary text |
| Muted | `#9AA4AF` | `#47505A` | Help text. Passes 4.5:1 on Panel and Page |
| Heat | `#FF7A2F` | `#E8590C` | Hot, moving, progress |
| Cool | `#6FB1F5` | `#1D5FA8` | Bed line in charts, fan, focus ring |
| OK | `#5DD39E` | `#1E6B45` | Passed checks, links |
| Stop | `#FF6B4A` | `#A3260B` | Stop and errors |
| Screen | `#06080A` | `#1B2026` | Camera and viewer background |

Dark is the default. The switch is at the foot of the rail, or in the
header when the page is opened from disk. The choice is kept in this
browser's local storage under `liberator-theme`. Nothing is sent anywhere.

## Icon

The mark is the **nozzle anchor**: an anchor turned upside down so that it
is also a hotend, laying down three printed layers. "Anker" is German for
anchor, and Unanchored cuts the printer loose. The art lives in
[`docs/brand/`](brand/).

- In a page, the mark is drawn in `currentColor`, never in Heat orange.
- The app icon and favicon are the mark in ink on a Heat orange tile.
  Outside the page, that orange is the app's colour, not a state.
- At 32 px and below use `icon-small`: thicker lines and one solid layer.
- The favicon is inline as a `data:` SVG, so it works from disk.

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
| Settings | Local broker, firmware settings, Home Assistant, More from Casa Vargas |

## The Print page

Top to bottom, as in the Bench mockup:

1. **Toolbar.** Printer picker, Connect, camera, Monitor and broker setup.
   It sits on the page, not in a card.
2. **Job panel.** The file name, with Pause, Resume and Stop print beside
   it. Below: the percentage in 56 px, the layer, and the time left. Then
   the **progress ruler**: a scale with a tick every 2% and a heavier tick
   every 10%, filled in orange up to a black marker. Then nozzle and bed
   temperature with their targets.
3. **Camera** on the left and **Tune while it prints** on the right. With
   the camera closed, a dark screen with an Open camera button holds its
   place.
4. **Timelapse.**

Time left is an estimate: the slicer's time for a library file scaled by
progress, else the pace so far when Unanchored saw the print start. With
neither, nothing is shown. The file name is only known for a print that
Unanchored started.

## Other Casa Vargas apps

One card at the bottom of Settings, "More from Casa Vargas", and one section
at the end of the README. Text links only. No images, no badges, no requests
until the owner clicks, and nothing on the Print page. It is not shown when
the page is opened from disk.

## Grid and forms

Every served page uses the same rules.

- Content starts 40 px from the rail and is at most 1200 px wide.
- A panel is a white card with 22 px by 24 px padding. Cards sit 16 px
  apart. Nothing is indented inside a card.
- A card starts with its title, then one line of help, then rows 12 px
  apart. A second topic in the same card gets a rule above its title.
- Fields and buttons are 40 px high. Number fields are 96 px wide. Text
  fields are 260 px wide unless they fill the row.
- A row that sets one number reads name, field, unit, with its button at
  the right edge. Names and fields line up down the card.
- The printer bar is one card: picker, Connect, add, and the link status at
  the right. On Print it has a second row for camera and Monitor.
- Move and heat is two equal columns. Other pages are one column.

Opened from disk with no server, the page has no rail. It is the offline
report and G-code viewer, in the same colours.

## Status

Done: colours, the rail, page grouping, and the Print page. Not done yet:
rewording every panel, a temperature history chart on the Print page
(the served page has none), a printer picker in the rail, stepper buttons for
tuning, and a phone-first pass.
