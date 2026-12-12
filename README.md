# AnkerMake Liberator

Keep a stock M5 usable without vendor servers, accounts, or an internet
connection, including after a cold start or replacement of the host computer.

**Current status** — Ten upstream source histories and 30 release assets have
passed offline recovery checks. Phase 1 diagnostics are available. Hardware
results are pending. The reference engine still uses vendor MQTT and HTTPS.

## Phase 0 — Preserve

Use Python 3.10+ and Git. Extract the recovery ZIP under `data/` or run
`python3 tools/preserve.py fetch` once online. Then disconnect and run

    python3 tools/preserve.py verify

See [recovery instructions](docs/preservation.md) for the exact scope, integrity
checks and a source restore with the transwarp dependency.

## Local MQTT telemetry — current experiment

Start with the [MQTT test guide](docs/telemetry.md). You can check an
existing Mac profile without network access or the recovery ZIP.

    python3 tools/telemetry.py --check-profile --printer 0

A separate lab runs a real local Mosquitto broker and a simulated M5.
Live hardware telemetry still needs a verified local source of notices.

## Phase 1B — Direct local client

[Prepare the local environment and test a stock M5](docs/local.md). This
client runs independently of the reference web server. Start with the
simulator and the identity-only command on an isolated trusted LAN.

    data/lan/bin/python experiments/lan_lab.py
    data/lan/bin/python tools/local.py identify --printer 0

Do not run the reference server alongside it. Status remains unknown and
print execution is disabled.

## Phase 1 — Reference comparison on an isolated LAN

Read [the test procedure](docs/offline.md) first. Block WAN on **both** the Mac
and the printer, preserve their LAN connection and cold start both. Use an idle
M5 with an existing ankerctl configuration. Stop any other instance. On Apple
Silicon, use the correct zero-based printer index in both terminals.

    python3 tools/start_reference.py --wan-blocked --printer 0

In another terminal, after at least 75 seconds, run

    python3 tools/audit.py --cold-isolated --printer 0 --discover --camera

The flags record your confirmation. They do not enforce isolation. The
reference process can attempt outbound connections. Stop it before restoring
WAN. The optional discovery step can update saved printer IPs. Camera checks
discard the image. Reports in `data/reports/` omit credentials and identifiers.
No diagnostic sends a print, heating, motion or G-code command.

The existing `run.sh` is a separate legacy launcher that can download dependencies
and use vendor services. Keep it out of isolated testing.

## Development

    python3 -m unittest discover -s tests -v

The tests use temporary local repositories and a loopback HTTP fixture. The
[original draft](SPEC.md) and kickoff prompt are historical. Further work will
compare engines and replace remaining online requirements. Slicer setup is
covered [here](docs/slicer-setup.md).
