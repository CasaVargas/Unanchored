# Stock M5 local MQTT telemetry

## What has been demonstrated

The pinned [April 2026 field report](https://github.com/Django1982/ankermake-m5-protocol/blob/cc800e28e151cde71f13fd66c5be525b52310fa0/documentation/offline-feasibility.md)
describes one previously paired M5 publishing notices to a local broker
and reports temperatures and print controls. See the dated T1 results,
which update earlier uncertainty in the same document. V8111 identifies the
model in the source. Record your actual firmware revision separately.

This experiment covers the **broker to Liberator** portion. The upstream
example permits anonymous access. Our isolated lab has separate publisher
and reader identities and requires mutual TLS. A stock M5 has not been
shown to support those lab client certificates. The lab cannot onboard a
printer or establish that it will publish to your broker. It never changes
DNS, router settings, system trust, printer firmware or pairing.

## Check the existing Mac profile first

From the repository root with Python 3.10 or newer, run

    python3 tools/telemetry.py --check-profile --printer 0

Repeat with the other index if applicable. The default file is
~/Library/Application Support/ankerctl/default.json. Supply --config
with the path to an existing authorized ankerctl profile if necessary.
This reads the file locally and checks model, serial uniqueness, and key
format. It does not contact the printer or broker, prove the key works,
or require a package install. Never share the profile or paste its contents.

## Run the isolated simulation

Use Python 3.12, Mosquitto 2.0.x and OpenSSL 3 on the command path. The test
creates an ephemeral broker on 127.0.0.1 with a random port. You do not
need to enable a background service. On macOS with Homebrew, if needed,
install mosquitto and openssl@3 and place their sbin and bin directories
on PATH. Use the [verified snapshot](preservation.md) for the pinned codec.
Prepare packages while online, then run the lab with WAN disconnected.

    python3.12 -m venv data/lan
    data/lan/bin/python -m pip wheel -r requirements-telemetry.txt -w data/wheels
    data/lan/bin/python -m pip install --no-index --find-links data/wheels -r requirements-telemetry.txt
    data/lan/bin/python experiments/mqtt_lab.py

The lab generates disposable certificates and a random synthetic key in
a private temporary directory or memory. The fixture publishes encrypted
notices through Mosquitto. The lab tests temperature, layer and progress
decoding, denial of reader writes, missing client certificates, untrusted
server certificates, retained messages and an incorrect payload key.
No real printer profile is used. Temporary material is discarded on exit.

## Read from an existing authorized broker

Only use this mode if a trusted local broker **already receives** your M5's
original encrypted notices. The reader requires a dedicated client certificate
authorized to read only the selected printer's notice topic, plus a broker
certificate valid for its private IPv4 address. Keep private keys outside
this repository. See the [Mosquitto authentication documentation](https://mosquitto.org/man/mosquitto-conf-5.html)
and use a separate reader identity with no publish permissions.

    data/lan/bin/python tools/telemetry.py --printer 0 --broker 127.0.0.1 --port 8883 \
      --ca /path/to/ca.pem --cert /path/to/reader.pem --key /path/to/reader.key

Replace the example address, port and paths with your local settings. The
client subscribes only to the exact notice topic for one M5. It sends no
status queries or printer commands. It uses a direct connection without
proxy discovery or automatic reconnection. No vendor fallback is implemented.

The default 20-second observation window can be set with --seconds 1 through
60. Output holds the latest accepted values in that window only. Temperatures
assume hundredths of a degree Celsius. Progress defaults to a maximum of
10000. Use --progress-scale 100 if your firmware reports whole percentages.
Verify both scales against the display. The client ignores retained deliveries,
duplicate-flagged deliveries, fragmented messages and malformed packets.
It cannot prove that a publisher has not replayed an old measurement.

Exit 0 means at least one recognized numeric field arrived. Exit 1 means a
subscription succeeded but no usable fields arrived. Exit 2 means setup or
connection failed. Never infer that the printer is idle or a job is complete
from these values. Machine state remains unknown and starts remain disabled.

## Live dashboard

Use the verified snapshot, Python environment, configured private broker
and reader certificates described above. For the visual preview alone,
open Liberator.html and select **Try monitor**. Preview values are generated
inside the page and never mixed into the broker view.

    data/lan/bin/python tools/dashboard.py --printer 0 --broker 127.0.0.1 --port 8883 \
      --ca /path/to/ca.pem --cert /path/to/reader.pem --key /path/to/reader.key

The command opens the system browser at http://127.0.0.1:4471/ by default.
Use --http-port to change the browser port, --no-browser to print the URL
without opening a tab, and --config for an alternate existing profile.
Use --progress-scale 100 only for whole-percent reports. Stop with Ctrl-C.

The server runs on loopback only. Other local processes on the same machine
can read this endpoint. Use a trusted host. Only numeric readings, their
ages, recent temperatures, the selected index and monitor status reach the
page. The credentials stay on the server. It has no printer command route.

- **Waiting** means the broker accepted the subscription and no recognized
  measurement has arrived. This does not prove the printer is online.
- **Receiving** means at least one reading arrived in the last minute.
  Each metric expires independently after 60 seconds. A dash means no
  current value. **Stale** means all previously received readings expired.
- **Reconnecting** clears the previous session and retries every five
  seconds. **Server offline** means the browser lost the local server.
- The graph keeps up to one hour in memory, with one point per second
  per temperature at most. The time axis uses receipt time. A new broker
  session starts a new graph. **Save report** downloads current numbers
  for later viewing with **Load report** in the standalone file.

The simulated broker test covers the reader through the HTTP endpoint.
Real printer operation requires a working source of authorized notices.
Launching this server does not configure the printer to use a broker.

## Physical acceptance still needed

With the host and printer isolated from WAN, confirm that the authorized
local source receives new notices after a cold restart. Compare two observation
windows with the printer screen and verify that stopping the source results
in no readings in a new window. Keep a record of the firmware revision and
field units. A successful simulation, format check or account-cache restore
does not prove independent first-time setup.
