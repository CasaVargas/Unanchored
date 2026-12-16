# What works when the internet disappears?

## Findings from the pinned v1.13.0 code

| Path | Evidence | Outstanding test |
| --- | --- | --- |
| Local HTTP | /api/version sends a constant response | Never infer printer availability |
| LAN discovery | cli/pppp.py matches LAN replies and can save IPs | Confirm the selected M5 answers |
| Telemetry | cli/mqtt.py connects to a regional Anker broker | Measure fresh temperatures with WAN blocked |
| Camera | /api/snapshot can also select an external camera | Require internal camera settings and JPEG response |
| Upload | /api/files/local distinguishes upload from print | Verify file arrival independently |
| Immediate print | The route can reject requests without MQTT busy state | Keep the idle check intact |
| Onboarding | cli/config.py uses vendor account services | No verified fresh offline pairing path |

Review the pinned [broker selection](https://github.com/Django1982/ankermake-m5-protocol/blob/cc800e28e151cde71f13fd66c5be525b52310fa0/cli/mqtt.py),
[HTTP routes](https://github.com/Django1982/ankermake-m5-protocol/blob/cc800e28e151cde71f13fd66c5be525b52310fa0/web/__init__.py)
and [freshness rule](https://github.com/Django1982/ankermake-m5-protocol/blob/cc800e28e151cde71f13fd66c5be525b52310fa0/web/octoprint.py).
The offline restore test verified Git objects. It cannot establish printer behavior.

## Before you block the internet

These are [M5-Open](firmware-and-wifi.md#sources) findings, from static
analysis on one printer. Unanchored has not tested them.

- **Time.** No vendor web call is needed to boot or print. The one outside
  need is the clock, which the printer sets from public NTP pools such as
  `pool.ntp.org`. With the internet blocked, offer an NTP server on the LAN.
  Most routers can.
- **Broker certificate.** The printer does not check the MQTT broker's TLS
  certificate. A local broker with its own certificate on port 8789 is
  accepted once the vendor broker name points to it.
- **Vendor hosts.** To block the vendor at your router or DNS, M5-Open lists
  the MQTT hosts (`make-mqtt.ankermake.com`, `make-mqtt-us.ankermake.com`,
  `make-mqtt-eu.ankermake.com`), the web hosts (`make-app.ankermake.com`,
  `make-app-us.ankermake.com`, `make-app-eu.ankermake.com`) and eight PPPP
  relays (`p2p-mk-lon`, `-par`, `-fra`, `-va`, `-or`, `-sg`, `-tok`, `-syd`,
  all under `.eufylife.com`). LAN printing and the camera over PPPP do not
  use the relays.

## Run one printer at a time

1. Record model and firmware locally. Back up ankerctl settings privately before
   starting. Keep the original configuration and printer pairing intact. Never
   factory-reset a working printer to test onboarding. If an existing instance
   is running, an optional baseline is `python3 tools/audit.py --printer 0`.
   Use the actual index and a locked instance for multiple printers. If the API
   requires a key, supply it through ANKERCTL_API_KEY in the audit environment.
2. Stop other instances. Use a LAN with its uplink physically disconnected or
   deny both devices internet egress over IPv4 and IPv6. Eliminate secondary
   links, VPNs, cellular sharing and upstream proxies. Keep local DHCP and LAN
   communication. Confirm the isolation independently at the router. A DNS
   failure alone is insufficient.
3. When idle, restart the printer and the host under isolation. Follow the
   [two terminal commands](../README.md). The reference reads existing user
   settings. If prompted for login, record setup as blocked and stop. Do not
   reconnect to complete the test. Check the selected device in the local UI.
4. Wait at least 75 seconds after startup. Repeat the audit after another
   75 seconds. The reference treats MQTT activity under 60 seconds old as
   online. Compare actual temperatures against the display. A number alone
   cannot demonstrate continuous updates. Check router logs for vendor attempts
   even if all local probes return data.
5. Stop the reference with Ctrl-C while still isolated. Retain reports privately
   and repeat separately for the second index. Omit --camera on a camera-less
   model. Omit --discover to avoid changes to saved addresses.

## Reading the report

An exit status of zero means requested probes returned expected responses.
Failures exit nonzero. HTTP 401/403 may indicate API authentication, 409 on
telemetry means missing recent status, and 404 may indicate an incompatible
version or no LAN replies. Check camera settings and FFmpeg availability before
assigning a camera failure to cloud loss. The network label is operator supplied.
An observed device response under isolation is evidence for that operation only.

## Remaining acceptance gates

Use a local log with model, firmware, build, network condition, observed
behavior and date. Never include account exports, serial numbers or tokens.

- On an idle supervised machine, use the slicer's **upload only** option for a
  known compatible file. If the slicer cannot separate upload and start, skip
  the test. Verify the filename on the device and record file transfer separately.
- Only during a normal supervised print, record whether start, progress,
  pause, resume and cancellation work offline. Leave an unavailable operation
  unverified. Keep the printer's normal safety checks in place.
- Confirm recovery on a clean host using an authorized private backup without
  logging in. Separately verify first use with no cached credentials on a
  spare unpaired device. A restored account cache cannot prove fresh setup.
- Require a repeatable cold start, full local operation and zero vendor
  requests in the eventual production engine. The present reference fails
  the last criterion by design. Never promote an audit to a global pass.

See the [stock M5 transport findings and socket-free transfer lab](stock-m5.md).
