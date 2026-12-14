# Firmware updates and Wi-Fi setup without the vendor

Research notes from December 2026. Neither job can be done offline yet. This
page records what exists, what Unanchored keeps, and what to do while the
vendor services still answer.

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
(`firmware_V*.bin` and `.hex`). The M5 also runs a Linux system board with the
network, camera and app services. The vendor's over-the-air package updates
both, and that package is not published. The extras snapshot adds the M5C Marlin
source, but no M5C release images exist on GitHub.

Writing these images to the motion controller needs a direct hardware
connection. Flashing is [out of scope](pain-points.md#out-of-scope), so Unanchored documents the
files and does not flash them.

The vendor API has an `/ota/get_rom_version` endpoint, called with the
printer serial and a device code (`libflagship/httpapi.py` in the pinned
reference). No open tool uses it to download an update package. Doing that
would need an account and live vendor servers, and the format is undocumented.

### What to do now

1. While the vendor servers still respond, update each printer once to the
   latest firmware and note the version from Settings → Firmware.
2. After that, leave updates off. A printer that works without the cloud
   should not take an unknown update.
3. Keep the Phase 0 and extras snapshots. They hold the source and motion
   controller images for repair work later.

**Open:** capture and archive the full over-the-air package for each model.
This needs a working account and a test printer.

## Wi-Fi setup for a new or reset printer

### What the vendor offers

Pairing uses the vendor app over Bluetooth Low Energy. The app sends the
network details and binds the printer to an account
([official pairing steps](https://support.eufymake.com/s/article/AnkerMake-App)).
A printer already on Wi-Fi keeps its network across reboots. Unanchored never
changes that.

### What open projects have

No open project implements Bluetooth provisioning. Neither ankerctl fork,
ankerctl-ng nor the Go remake has any Bluetooth or SSID code. The Ankermgmt
research notes list one related MQTT command, `ZZ_MQTT_CMD_BLE_ONOFF` (1031),
which probably switches the Bluetooth radio
([message types](https://github.com/Ankermgmt/ankermake-m5-research/blob/master/mqtt/message-types.md)).

### How to close this gap

These steps need a printer, a phone with the vendor app, and a Bluetooth logger
(for example nRF Connect, or Android's HCI snoop log):

1. Factory reset the printer and record the full pairing session.
2. Identify the GATT service and characteristics the app writes to, and
   whether the network name and password are encrypted.
3. Check whether the printer accepts network details without the account
   binding step.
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
