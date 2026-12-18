# Firmware updates and Wi-Fi setup without the vendor

Research notes, updated 2026-12-14. Neither job can be done offline yet. Two
community projects have come close, and this page summarises what they report.
**Unanchored has not checked any of their results on a printer.** The page
also says what Unanchored keeps and what to do while the vendor services still
answer.

## Do not factory reset

The printer's MQTT key and device key change every time it is factory reset
and paired again with the vendor app ([OpenPolyPrint](#sources), on an M5C).
After the vendor servers are gone, nothing can fetch the new keys. A reset
printer would then lose its LAN session, camera and MQTT control, and could
only print from a USB drive.

Keep the keys you have. They are in the ankerctl profile, default.json. On a
Mac it is ~/Library/Application Support/ankerctl/default.json. With a data
folder set (the desktop apps and the container), it is ankerctl/default.json
inside it ([camera keys](local.md#camera-keys)). Back that file up. When you
replace it from the setup page, the old file is kept as a dated `.bak` next
to it. Copy one of those files somewhere safe too.

## Firmware

### What the vendor offers

- **M5:** on the printer, Settings → Firmware → Check for Update. The printer
  must be on Wi-Fi and reach the vendor servers. The vendor page gives no USB or
  offline method and refers offline requests to support
  ([eufyMake](https://service.eufymake.com/article-description/How-to-Update-the-M5-Printer-Firmware)).
- **M5C:** only through the app, with the printer bound to an account
  ([eufyMake](https://service.eufymake.com/article-description/Can-the-firmware-of-M5C-be-upgraded-How-to-upgrade-it)).

### What Unanchored keeps

The Phase 0 snapshot has six `eufyMake-Marlin` release archives (v2.0.44 to
v3.0.46). Each one holds only the motion controller image
(`firmware_V*.bin` and `.hex`). The M5 also runs a Linux system board, an
Ingenic X2000, with the network, camera, Bluetooth and app services. The
vendor's update package covers both boards, and it is not published. The extras
snapshot adds the M5C Marlin source, but no M5C release images exist on GitHub.

### What the update package is

[M5-Open](#sources) took a read-only copy of an M5's storage and got root on
the Linux board. It reports:

- The package is an encrypted ZIP of about 58 MB, served from Amazon S3.
- The printer finds it through the vendor's hub update check
  (`/v2/hub/ota/get_rom_version`). That call takes the serial number and a
  security code computed from the printer's device ID (DUID) and Wi-Fi MAC
  address. It does not need an account token. The pinned ankerctl already
  has this call (`AnkerHTTPHubApiV2.ota_get_rom_version`).
- The ZIP's AES key is wrapped with an RSA key that appears to be the same on
  every M5.
- The printer installs a package only if every part carries a valid RSA-2048
  signature made with the vendor's key. Changed firmware is refused. A genuine
  package saved today should still pass that check later.
- The storage has two system slots, A and B, and a flag that picks the one to
  boot. An update writes the slot that is not running.

[OpenPolyPrint](#sources) asked a different endpoint (`/v1/app/...`) for M5C
updates and was refused every time. That endpoint needs request signatures
made inside the vendor app. The hub endpoint above is the one to use.

### Installing a saved package offline

There is no confirmed way yet to install a saved vendor package. What
M5-Open reports as of v0.3.0 (December 2026):

- With root, an update script on the printer installs a local package into
  the spare slot.
- The built-in USB "factory mode" update path works on hardware. M5-Open uses
  it to install its own small open-source package from a USB drive, with no
  soldering and no computer tools. The package goes into the spare slot,
  leaves the stock slot unchanged, and gives root over Wi-Fi. One command
  returns the printer to stock. Tested on the author's printer only.
- Nobody has reported installing a genuine, vendor-signed update package
  through factory mode yet. That is the step that would matter for owners.

Flashing changed firmware is [out of scope](pain-points.md#out-of-scope).
Whether Unanchored should document installing a saved, unchanged, vendor-signed
package is an open question until the USB path is confirmed.

### What to do now

1. While the vendor servers still respond, update each printer once to the
   latest firmware and note the version from Settings → Firmware.
2. After that, leave updates off. A printer that works without the cloud
   should not take an unknown update.
3. Keep the Phase 0 and extras snapshots. They hold the source and motion
   controller images for repair work later.
4. Save your own printer's update package while the servers answer. A tool for
   this is planned, see [update package capture](ota-capture.md). Until then,
   M5-Open's notes describe the request.

## Printer credentials without an account

Unanchored reads the printer's identity and key from an ankerctl
`default.json`, which today comes from a vendor login. After the servers are
gone, an owner who loses that file, or buys a used printer, cannot make a new
one that way.

[M5-Open](#sources) reports that the printer keeps the same values itself, in
a plain text file of `KEY=VALUE` lines on the Linux board
(`/usr/config/param_dir/nvs_app`). It holds the PPPP device ID (`P2PDid`),
the MQTT key (`AesKey`) and an account name that ends in the serial number
(`MqttAccount`). M5-Open's `export_nvs_creds.py` turns that file into an
offline `default.json`.

- Reading the file needs root, so it depends on the factory-mode method above.
- Unanchored has no importer for it yet, and none of this is tested here.
- The file is as secret as `default.json`. Never commit or share it.
- The values change on a factory reset, so this does not undo one.

## Wi-Fi setup for a new or reset printer

### What the vendor offers

Pairing uses the vendor app over Bluetooth Low Energy. The app sends the
network details and binds the printer to an account
([official pairing steps](https://support.eufymake.com/s/article/AnkerMake-App)).
A printer already on Wi-Fi keeps its network across reboots. Unanchored never
changes that.

### What is known about the Bluetooth protocol

[OpenPolyPrint](#sources) recorded the official app pairing a factory-fresh
M5C in September 2026 and decoded most of it. It reports:

- One custom Bluetooth service with one characteristic. Commands are written
  to it and replies come back as notifications.
- Each message starts with the ASCII bytes `MA`, has a length and a direction
  header, and ends with an XOR checksum.
- Seven commands: Wi-Fi list, Wi-Fi connect, activate, control, PIN,
  confirm with the printer's button, and factory set-up.
- The session opens with an elliptic-curve key exchange (secp256k1) using
  keys that change on every connection. OpenPolyPrint's own client completes
  this step, and the printer then reports its serial number and firmware.
- After that, every command payload is encrypted with a key tied to the
  session. Replaying the app's exact messages gets an acknowledgement and no
  action. About 140 guessed key derivations failed the same way.

The missing piece is how that session key is derived. In the app it sits in
native code behind a commercial anti-tampering wrapper. The printer side runs
on the Linux board, the same board M5-Open has copied and rooted. Reading the
derivation from the printer's own program may be easier than unwrapping the
app. Nobody has reported trying that yet.

Only the M5C has been tested. The M5 likely uses the same protocol, since
both share the same app, but this is unconfirmed.

### Tools that claim to do it

`foofoodog/ankerprint` has a `ble provision` command. It sends the network
name and password as plain JSON, without the key exchange or encryption
described above, so the printer will most likely ignore it. There is no report
of it working on a printer.

Before this research, no ankerctl fork, ankerctl-ng or the Go remake had any
Bluetooth code. The Ankermgmt notes list one related MQTT command,
`ZZ_MQTT_CMD_BLE_ONOFF` (1031), which probably switches the Bluetooth radio
([message types](https://github.com/Ankermgmt/ankermake-m5-research/blob/master/mqtt/message-types.md)).

### How to close this gap

1. Find the session key derivation, either in the printer's Bluetooth program
   from a storage copy or in the unwrapped app.
2. Confirm it against a recorded pairing session.
3. Check whether the printer joins Wi-Fi without the account binding step.
4. If it does, add a `provision` command to the Phase 1B local client that
   needs explicit confirmation.

Until then, a reset printer needs the vendor app once. Pair it on an isolated
network if you want, then follow [Add an M5](../README.md#add-an-m5-on-a-mac).

## Printing with no network at all

The M5 prints from a USB-C flash drive through its touchscreen. Slice with a
stock profile, run the [G-code check](print-quality.md#check-a-file-before-sending)
and copy the `.gcode` file to the drive. Insert it, tap **Start**, choose the USB
location and the file, then tap **Print**
([eufyMake](https://service.eufymake.com/article-description/How-to-Transfer-Data-and-Start-Printing)).
This needs no Wi-Fi, account or Unanchored service. The M5C has no screen, so
this path does not apply to it.

## Sources

- [OpenPolyPrint](https://github.com/OishiiCha/OpenPolyPrint), read at
  `343a409`: `planning/apk-decompilation-findings.md` and `tools/ble_probe/`.
  No license is published, so Unanchored cites its findings and copies no code.
- [M5-Open](https://gitlab.com/M5-Open/m5-open) by M5-Open-Admin, read at
  `49a57dd` (one commit after v0.3.0): `docs/project-history.md`,
  `docs/findings/`, `docs/protocol/mqtt.md`, `docs/local-printing.md`,
  `docs/solder-free-usb-root.md`, `docs/cloud-shutdown-survival-kit.md`,
  `tools/local-broker/` and `tools/orca-plugin/`. Earlier read at `516d336`
  (v0.3.0) and at `1c5eb32` on GitHub. The print-state, print-control and
  payload-form findings in [the research notes](research-printer-management.md)
  came from the maintainer's static analysis of one printer program, sent to
  this project in December 2026. Code GPL-3.0,
  documents CC-BY-SA-4.0. Unanchored cites its findings and copies no code.
- [foofoodog/ankerprint](https://github.com/foofoodog/ankerprint), read at
  `4836624`: `core/ble.py`.
- [Django1982/ankermake-m5-protocol](https://github.com/Django1982/ankermake-m5-protocol)
  at the pinned `cc800e2`: `libflagship/httpapi.py` and `libflagship/seccode.py`.
