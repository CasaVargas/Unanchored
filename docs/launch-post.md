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

Reddit's own rules pages could not be read when this was written
(2026-12-13). The notes below come from third-party summaries and news
reports. Read each sidebar before posting.

| Subreddit | Plan | Why |
|---|---|---|
| r/AnkerMake | Post here first | Unofficial, low traffic, and where owners are. No rule against project posts was found |
| r/3Dprinting | A day or two later | Self-promotion is reportedly allowed with flair, about a 10% self-promotion ratio and a cooldown between promotional posts |
| r/selfhosted | A day or two later, alternate title | Projects under three months old reportedly go in the New Project Megathread. The first commit here is 2026-07-02, so this one is older. Posts are expected to say how AI was involved |
| r/opensource | Do not post | Since October 2026 it reportedly excludes AI-made projects and asks for several contributors and a year of maintenance |
| r/eufyMakeOfficial | Ask the mods first | It is the vendor's own subreddit |
| r/homeassistant | Ask the mods first | Its rules are reportedly unclear on promotion, and the sensors are a small part of this |
| r/OrcaSlicer, r/coolgithubprojects, r/DataHoarder, r/homelab, r/righttorepair | Unknown | Nothing reliable was found on their rules |

Do not post the same text to several subreddits in the same hour.

**Say how AI was involved.** Several subreddits now restrict or remove
AI-built projects, and the history is public: 57 of the first 103 commits
carry a Claude co-author line. The body below says so. Reword it, but keep it.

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

How it was built: I wrote this with a lot of help from Claude, an AI
coding assistant, and about half the commits say so in the history. That
is one reason the status above is blunt about what has only been
simulated, and why every printer command goes through one safety table.

Repo: https://github.com/CasaVargas/Unanchored

Built on the work of the ankerctl and Ankermgmt people, who did the hard
protocol research. This would not exist without them.

## r/3Dprinting version

Most readers there do not own an M5. This version leads with the general
problem and is shorter. Post it a day or two after r/AnkerMake. Use the
subreddit's project or self-promotion flair if it has one, and attach
`print-dark.png` and `viewer-dark.png`.

### Title

**My printer's maker paused the whole product line. I built an open source way to keep it running with no account, no cloud and no internet.**

### Body

Anker paused the AnkerMake line in 2025. My M5 still prints fine, but the
stock setup leans on an app, an account and servers that nobody has
promised to keep running. A working printer should not depend on that.

So I built **Unanchored**. It runs on your own computer and talks to a
stock M5 over your LAN. No firmware mod, no Klipper conversion, no account.

What works today:

- A sealed offline archive of the firmware, slicer profiles and open
  source tools the printer depends on, pinned by SHA-256.
- Finding the printer on the LAN and watching its camera in a browser.
- A G-code check against the real firmware limits before you print.
- "Send to printer" from OrcaSlicer and PrusaSlicer landing on your own
  machine, through an OctoPrint-shaped upload host.
- Print-failure detection that runs locally with the Obico model.
- One dashboard for temperatures, tuning, a guarded G-code console,
  filament, print history and Home Assistant sensors.

What does not, yet:

- Starting, pausing and stopping a print is **tested in simulation only**,
  not on hardware. The screenshots show the simulated printer.
- First setup contacts the vendor once for the printer's keys, and Wi-Fi
  setup for a new or reset printer still needs the vendor app once.
- M5C support is simulation only. I do not own one.
- The slicing screen needs a Mac with Cura.

It is free and MIT licensed. No subscription, no telemetry. The dashboard
binds to 127.0.0.1.

How it was built: I wrote this with a lot of help from Claude, an AI
coding assistant, and about half the commits say so in the history. That
is one reason the list above is blunt about what has only been simulated.

If you own an M5 or M5C, a report from a real printer is the most useful
thing you could add. If you own something else that needs a vendor cloud,
I would like to hear how you are handling it.

Repo: https://github.com/CasaVargas/Unanchored

Built on the protocol research of the ankerctl and Ankermgmt people.

## First comment, posted by you

Happy to answer anything. The honest status of every feature is in the
README table, and the safety rules for printer commands are in
`docs/safety.md`. If you try it, the hardware checklists are the fastest
way to help.

## Before you post

- Reply to comments for the first two hours. That matters more than the
  title.
- Do not claim hardware validation for anything the README marks as
  simulation only. Someone will test it.
