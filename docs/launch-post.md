# Launch post draft

A draft for Reddit. Not posted anywhere. The project is now called
Unanchored. Some file names still say Liberator.
Every claim below matches the "What works today" table in the README. Check
it against that table again before posting.

Two things to do first:

- The repository is public as of 2026-12-13. Nothing to do there.
- Attach screenshots from `docs/img`: `print-dark.png`, `viewer-dark.png`
  and `control-dark.png`. All show the simulated M5 from the lab, not a real
  printer. Say so in the post or retake them on your M5.

## Where

- r/AnkerMake first. That is where owners are.
- r/3Dprinting and r/selfhosted a day or two later, with the alternate
  title. Read each subreddit's self-promotion rule first.

## Title

**Anker paused the M5. I built a way to keep mine running with no account, no cloud and no internet. It's open source.**

Alternate for r/selfhosted:

**Unanchored: a local dashboard for AnkerMake M5 printers, because a paused product line should not brick your hardware**

## Body

Anker paused the AnkerMake line in 2025. The printer on my desk still
works, but it leans on an app, an account and servers that nobody has
promised to keep running. I did not want to find out what happens on the
day they stop.

So I built **Unanchored**. It runs on your own computer and talks to a
stock M5 over your LAN. No firmware mod. No Klipper conversion. No account.

**What it does today**

- **Keeps a sealed offline archive** of what the printer depends on:
  firmware images, slicer profiles, protocol research and the open source
  tools, pinned by commit and SHA-256. Verifying it needs no network.
- **Finds your printer on the LAN** and shows the live camera in a browser.
- **Checks sliced G-code against the real firmware limits** before you
  print: bed size, temperatures, and the `M4899 T3` line that unlocks the
  fast motion mode. The M5 forgets that setting on every boot, and some
  slicer profiles never send it.
- **Takes uploads from OrcaSlicer and PrusaSlicer** through an
  OctoPrint-shaped upload host, so "send to printer" lands on your machine.
- **Runs print-failure detection locally**, with the Obico model on your
  own computer.
- **One dashboard** for temperatures, tuning, a guarded G-code console, a
  filament ledger, print history, notifications and Home Assistant sensors.

**What it does not do yet, and I would rather say so myself**

- Starting, pausing and stopping a print from the dashboard is **tested in
  simulation only**. I have not validated it on hardware. Every action that
  moves, heats or starts needs a confirm, and nothing ever retries by
  itself.
- Live temperatures are verified through the vendor's MQTT. The fully local
  broker path still needs a hardware check.
- First setup contacts the vendor **once** to fetch your printer's keys.
  After that it does not need them.
- It cannot do Wi-Fi setup for a new or factory-reset printer. That still
  needs the vendor app once.
- Slicer uploads and failure detection are tested with fixtures and
  recorded frames, not yet against a live print.
- M5C support is simulation only. I do not own one.
- The slicing screen needs a Mac with Cura. The rest is Python with no
  dependencies for the tests.

**Why post now**

Because the most useful thing anyone can add is a report from a real
printer. If you own an M5 or an M5C and can spare twenty minutes, each
feature has a short checklist. Tell me what worked and what did not.

It is free. No subscription, no telemetry, no "pro" tier. The dashboard
binds to 127.0.0.1.

Repo: `<link>`

Built on the work of the ankerctl and Ankermgmt people, who did the hard
protocol research. This would not exist without them.

## First comment, posted by you

Happy to answer anything. The honest status of every feature is in the
README table, and the safety rules for printer commands are in
`docs/safety.md`. If you try it, the hardware checklists are the fastest
way to help.

## Before you post

- Replace `<link>` with the public repo address.
- Reply to comments for the first two hours. That matters more than the
  title.
- Do not claim hardware validation for anything the README marks as
  simulation only. Someone will test it.
