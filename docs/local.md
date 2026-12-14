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
The Mac default path is ~/Library/Application Support/ankerctl/default.json.
Use --config with an existing local profile on other hosts. Never commit or
send this file. Use --ip with one private IPv4 address if the lease changed.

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
- The log is `broker.log` in the broker folder.
- The app stops Mosquitto when it exits. It never restarts it by itself.
- The relay rule is unchanged. It listens on port 8789 and accepts only the
  saved printer's address.
- In a packaged build with no Mosquitto, the app says to reinstall. It does not
  fall back to Docker.
- Developer fallback: with no `mosquitto` found and no packaged build, the app
  uses `compose.broker.yaml` through Docker Desktop, as before.

Tested with a real Mosquitto on a Mac (TLS handshake with a client
certificate) and with a fake broker script. Not tested on Windows or Linux.
