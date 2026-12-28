# Phase 1B — Direct LAN client for a stock M5

This experimental client talks to **one previously configured V8111**. It reads
the saved identity and private IPv4 address, checks the printer's response,
and opens a short PPPP session only when requested. It loads the pinned
Django1982 transport from the recovery bundle. No ankerctl web server, broker,
vendor login, DNS-based discovery or cloud fallback runs in this client.
The printer itself can still attempt WAN connections.

## One-time preparation

Use Python 3.12, Git, and the [verified snapshot](preservation.md). The lab
uses the same source bundle as the client. On macOS, install the command line
developer tools if you need a compiler for crcmod. Build the dependency cache
on the same OS, architecture and Python version as the destination. The wheel
build needs internet or an existing package mirror.

    python3.12 -m venv data/lan
    data/lan/bin/python -m pip wheel -r requirements-local.txt -w data/wheels
    data/lan/bin/python -m pip install --no-index --find-links data/wheels -r requirements-local.txt
    data/lan/bin/python experiments/lan_lab.py

Keep data/wheels with your private backups for offline reinstalls. It is
separate from the Phase 0 ZIP. The lab only communicates over loopback.
It simulates identities, session changes, a short file and camera headers.
It cannot prove what your physical printer does.

## First hardware check

Use an idle printer on a trusted LAN with WAN disconnected for both devices.
Close ankerctl, slicer connections and other camera viewers first. Keep the
printer's existing pairing. Check the printer index against your configuration.
The default path is ~/Library/Application Support/ankerctl/default.json on a
Mac and ~/.config/ankerctl/default.json on Linux. Use --config for a profile
kept anywhere else. Never commit or send this file. Use --ip with one private
IPv4 address if the lease changed.

    data/lan/bin/python tools/local.py identify --printer 0

This only requests the configured device's identity. Expect identity to be
matched. A match is a routing check, not cryptographic authentication.
Do not use this on a shared or untrusted network. If it fails, verify the
index, model and saved IPv4 address. There is no fallback to another printer.

    data/lan/bin/python tools/local.py connect --printer 0
    data/lan/bin/python tools/local.py camera --printer 0

The session check closes after establishing a connection. The camera check
uses your configured camera authorization, looks for H.264 sequence and
keyframe headers, discards the sample and requests stream closure. It does
not decode a picture. Missing keys, an occupied session or an unsupported
stream can prevent this test from succeeding. Run commands one at a time.

Results so far, with WAN disconnected:

| Host | Printer | identify | connect | camera |
|---|---|---|---|---|
| Manjaro Linux, Python 3.12 | M5, firmware 3.3.30_3.1.25 | matched | established | H.264 headers seen ([#90](https://github.com/CasaVargas/Unanchored/issues/90)) |

## Optional transfer test

**An upload can overwrite the last job on the printer.** Back it up first.
Only proceed while present at a confirmed idle printer with an empty bed,
using a known compatible plain G-code file. This client has no idle sensor.
The explicit flag acknowledges that you checked the printer and accept
replacement. Transfer is experimental. Verify the result at the touchscreen.

    data/lan/bin/python tools/local.py upload --printer 0 --file sample.gcode --idle-and-replace-upload

Only metadata and file data are permitted. The adapter refuses the END
request associated with starting a job. Storage after disconnect is unproven.
After any timeout or interruption check the machine before attempting another
transfer. The client cannot start, pause, cancel or heat. The JSON report
only describes this run. No printer credentials or images are saved by it.

## Camera keys

The camera and MQTT need the printer's keys. They live in an ankerctl
profile, default.json. Get it once, on the **Camera keys** card of the setup
page (`/setup`). There are two ways.

- **Sign in once.** Choose the region, enter the vendor email and password,
  and select Sign in. This uses the pinned ankerctl code and needs the
  workflow dependencies. The email and password go to the vendor once, only
  when you select Sign in. They are not saved or logged. The vendor may ask
  for a security check. Type the characters from the image and select Sign
  in again. Nothing retries a sign-in by itself. A real vendor sign-in from
  this card has not been tested yet.
- **Import default.json.** Pick a profile you already have, for example from
  ankerctl on another computer. It must hold an account with a US or EU
  region and at least one printer with its keys. It is checked before it is
  saved. Import never contacts the vendor. A profile without a camera key
  is accepted. File transfer and MQTT can still use it, and the camera says
  the key is missing. A profile made from the printer's own file may lack
  one ([why](firmware-and-wifi.md#printer-credentials-without-an-account)).

The desktop app offers both. The container will offer import only. Its
current setup server does not show this card.

The profile is saved with access for your user only. On a Mac it is
~/Library/Application Support/ankerctl/default.json. With a data folder set
(the desktop apps and the container), it is ankerctl/default.json inside it.

If a profile already exists, the page asks first: "Replace your saved keys?
The old file is kept as a backup." Replacing copies the old file to
`default.<UTC time>.bak` in the same folder, for example
`default.20261214T093000Z.bak`. Backups are never deleted for you. Keep one
copy somewhere safe: after a factory reset the printer gets new keys, and
without the vendor servers nothing can fetch them
([why](firmware-and-wifi.md#do-not-factory-reset)).

The page never shows the keys, the token or the password back to you.

## Telemetry is a separate investigation

The pinned upstream [offline feasibility report](https://github.com/Django1982/ankermake-m5-protocol/blob/cc800e28e151cde71f13fd66c5be525b52310fa0/documentation/offline-feasibility.md)
records an April 2026 test on one previously provisioned M5 with local
Mosquitto, including telemetry and pause/resume/stop. This is a useful lead
for replacing vendor MQTT, independent of this broker-free client. It does
not demonstrate fresh pairing or applicability to every firmware revision.
The [example broker configuration](https://github.com/Django1982/ankermake-m5-protocol/blob/cc800e28e151cde71f13fd66c5be525b52310fa0/offline/mosquitto/config/mosquitto.conf)
allows anonymous access. Unanchored neither deploys it nor changes DNS,
certificates, firewall rules or printer firmware. Keep automatic starts
disabled until an independently verified local status source is available.

## Local broker

The managed broker runs Mosquitto as a child process of the app. It needs no
Docker. The app finds `mosquitto` in `UNANCHORED_BIN`, then on the PATH.

- Listeners are on 127.0.0.1 only: 8883 for the app (client certificate
  required) and 18789 for the printer relay. Settings are in
  `server/native.conf` in the broker folder.
- The log is `broker.log` in the broker folder, with access for your user
  only. It logs errors only, so the printer serial stays out of it.
- When the app exits normally, it stops the Mosquitto it started. It never
  restarts it by itself.
- After a forced quit or a crash, an old Mosquitto can keep running. A new
  start then says another broker is already using port 8883. Stop the old one
  by hand, for example in Activity Monitor, then start again.
- The relay rule is unchanged. It listens on port 8789 and accepts only the
  saved printer's address.
- In a packaged build with no Mosquitto, the app says to reinstall. It does not
  fall back to Docker.
- Developer fallback: with no `mosquitto` found and no packaged build, the app
  uses `compose.broker.yaml` through Docker Desktop, as before.
- The broker certificates are now made in Python with `cryptography`. An
  existing `data/lan` venv does not have it yet. Install the requirements
  again once:

      data/lan/bin/python -m pip install -r requirements-workflow.txt

  This needs internet or a wheel cache, as in
  [one-time preparation](#one-time-preparation).

Tested with a real Mosquitto on a Mac (TLS handshake with a client
certificate) and with a fake broker script. Not tested on Windows or Linux.
