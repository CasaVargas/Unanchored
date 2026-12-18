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

- A left rail with three pages, Print, Library and Tinker, then Settings.
  Below them sits the printer chip: the printer's name, its address and
  whether Unanchored is watching it. It opens Settings. Below 820 px wide
  the rail becomes a strip across the top that scrolls sideways, without the
  chip.
- A panel is a white card with a 14 px radius and no shadow.
- Panel titles are 17 px semibold. Page titles are 30 px.
- Buttons are at least 40 px tall. Numbers use tabular figures.

Someone who only wants to print should never need to leave the Print page.
Everything else stays one click away for people who want to tinker. This
follows direction A, "Just print", with Tinker laid out as the Workshop grid
from direction C. The mockups are on the design canvas linked from the pull
request that made this change.

## Pages and what lives on them

| Page | Panels |
|---|---|
| Print | Status line, Print something with recent files, the job, camera, tuning while it prints |
| Library | Files on the printer, prepare a job, G-code viewer, file library, spools and the print plan, history and notifications |
| Tinker | Temperature and fan, move, bed levelling, tuning, console, timelapse, temperature history, calibration kit, profile studio |
| Settings | Saved printer, Connect, camera and telemetry source, local broker, firmware settings, Home Assistant, More from Casa Vargas |

Tinker is a grid of cards at least 320 px wide, as many across as fit. The
console spans two columns.

## The Print page

Top to bottom:

1. **Status line.** The page title is what the printer is doing, in plain
   words: Ready to print, Printing, Paused, Connecting to your printer, Can't
   reach the printer, or Add your printer. A dot before it is mint when
   ready, orange when printing and red when it cannot be reached. Below it,
   nozzle and bed temperature, or what to do next with one button.
2. **Print something**, shown when no print is running. Choose a file or drop
   one on the card: it is checked and added to the library. Then up to five
   recent files, each with Print. Print asks once, on the row: "Is the bed
   clear and the last print off?" with Cancel and **Bed is clear, start
   print**. That one confirmation stands in for the typed PRINT word. The
   page then makes the file the current job, opens a LAN session and starts
   the print, saying each step under the list. A file that failed the check
   cannot be printed from here.
3. **Job panel**, shown while a print runs or is paused. The file name, with
   Pause, Resume and Stop print beside it. Below: the percentage in 56 px,
   the layer, and the time left. Then the **progress ruler**: a scale with a
   tick every 2% and a heavier tick every 10%, filled in orange up to a
   marker. Then nozzle and bed temperature with their targets.
4. **Camera**, full width when idle. While printing, the camera is on the
   left and **Tune while it prints** on the right.

Unanchored starts watching the saved printer when the page opens, so nobody
presses Monitor after a relaunch. The telemetry source chosen in Settings is
kept in this browser under `liberator-broker`. Disconnect monitor in
Settings stops watching until the page is opened again.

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
- The printer bar is one card on Settings: picker, Connect, add, and the
  link status at the right, with a second row for camera, telemetry source
  and Monitor.
- Tinker is the grid described above. Other pages are one column.

Opened from disk with no server, the page has no rail. It is the offline
report and G-code viewer, in the same colours.

## Status

Done: colours, the rail with three pages and the printer chip, the Print
page with the status line and one-confirmation print, watching on launch,
and the Tinker grid. Not done yet: rewording every panel, stepper buttons for
tuning, a printer picker in the rail for more than one printer, an "Up next"
list on the Print page, and a phone-first pass.
