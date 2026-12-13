# Stock M5 without vendor MQTT

## Decision

Build the local application around PPPP for the operations the reference
implements. Keep telemetry and machine control separate. Do not start the
reference web server as part of the eventual local runtime. Its register_services
creates MQTT services for supported printers. The MQTT settings screen configures
the Home Assistant bridge. Changing that broker does not reconfigure the printer.

An upstream author reports success with a local broker on one paired M5.
See the [direct client and updated evidence](local.md). A native printer
setting for selecting a broker remains unverified.
The [Go client](https://github.com/Django1982/ankerctl_go_remake/blob/a65c91b4d5c59ec9cf51e82c610d53f4f5f5e97b/internal/service/mqttqueue.go)
and [Python client](https://github.com/Django1982/ankermake-m5-protocol/blob/cc800e28e151cde71f13fd66c5be525b52310fa0/cli/mqtt.py)
both select vendor hosts. Running a local MQTT broker alone cannot replace
the printer's published data. Do not depend on a transparent broker substitute.

## Evidence and limits

| Capability | Transport in the reference | Policy for Unanchored |
| --- | --- | --- |
| Discovery, camera | PPPP | Test independently on a previously configured M5 |
| New file transfer | PPPP | Report transferred bytes separately from device acceptance |
| Start with a new upload | PPPP transfer completion, with an MQTT preflight in the web route | Keep automatic start disabled without a trusted idle check |
| Start a stored file | MQTT command in web/service/mqtt.py | Use local screen where available |
| Temperatures, progress, busy state, pause and cancel | MQTT in the examined implementations | Show unknown and use physical controls until independently verified |
| Fresh setup | Reference retrieves account information over HTTPS | A previously paired M5 is a separate test from fresh setup |

The pinned [transfer service](https://github.com/Django1982/ankermake-m5-protocol/blob/cc800e28e151cde71f13fd66c5be525b52310fa0/web/service/filetransfer.py)
sends the new-job request over PPPP. MQTT also handles optional metadata,
history and pending-start bookkeeping. The [web route](https://github.com/Django1982/ankermake-m5-protocol/blob/cc800e28e151cde71f13fd66c5be525b52310fa0/web/__init__.py)
checks busy state first. Preserve that requirement. A lost acknowledgement
leaves the outcome unknown. Never retry an ambiguous start automatically.

## Reproduce the local experiment

Verify the [snapshot](preservation.md) first. In a separate development
environment with Python 3.10+ install the experiment dependencies once.
The install step uses a package index unless supplied locally.

    python3 -m venv data/lab
    data/lab/bin/python -m pip install Flask==3.1.3 click==8.5.1 crcmod==1.7 platformdirs==4.14.10 pycryptodomex==3.24.2 tinyec==0.4.0 tqdm==4.70.1
    data/lab/bin/python experiments/transfer_lab.py

The lab restores the pinned code from the local Git bundle. It runs the real
send_bytes and pppp_send_file functions with an in-memory session, no account,
a failing MQTT service, and a Python audit hook rejecting socket operations.
It does not run the HTTP route, use printer credentials or contact a printer.

- Upload only produced metadata and two data chunks, with no start request.
- New job produced the same sequence followed by a start request.
- Simulated data timeout stopped before the start request.

This establishes client behavior only. The mock accepts metadata and cannot
validate pairing, firmware behavior, print state, or persistent storage.

## Next hardware decision

Perform the [isolated checks](offline.md). Start with an idle M5, its current
configuration and no other controller. Verify discovery and the camera
separately. A camera session may occupy the printer's single PPPP connection.
Close it before any transfer. The reference CLI warns that another upload can
replace a previously uploaded job. Preserve that job first.

For manual offline printing, the [M5 guide](https://support.ankermake.com/s/article/How-to-Use-the-AnkerMake-Slicer-Software)
documents USB media and Start → USB on the screen. Verify a supervised USB job
with WAN blocked. Compare screen status with any documented local readout at idle,
during the job and after completion. Without fresh matching data, keep remote
start and control unavailable. Camera images are not an idle signal.

Distinguish an application that makes zero vendor requests from a stock printer
that might still attempt them. Keep printer WAN access denied if zero successful
vendor connections is required. The application alone cannot silence firmware.
