# Update package capture (planned)

**Status: spec only. Nothing is built, and the request has not been sent from
Unanchored.** This page is the plan for a tool that saves your own printer's
vendor update package while the vendor servers still answer. The background is
in [firmware and Wi-Fi](firmware-and-wifi.md#what-the-update-package-is).

## Goal

Each owner keeps a genuine, unchanged update package for their own printer,
with a checksum, so it can be checked offline and installed later if an offline
install path is ever confirmed.

## What it does and does not do

- Asks the vendor's hub update check which package your printer should get,
  then downloads it. One run, started by you, online.
- Never sends anything to the printer. Never installs, unpacks or decrypts the
  package.
- Never publishes the package. Vendor firmware is not redistributable, so it
  stays under `data/`, which is gitignored like every other snapshot.
- Never retries automatically. A failed request is reported and the tool stops.

## Command

    python3 tools/ota_capture.py fetch   [--profile FILE] [--printer N] [--region eu|us] [--dry-run]
    python3 tools/ota_capture.py verify  [directory]

- `--profile` defaults to the ankerctl config that `live.py` and `local.py`
  already read (`~/Library/Application Support/ankerctl/default.json` on a Mac).
- `--printer` picks one printer from that config by position. With more than
  one printer and no `--printer`, the tool lists them by model and the last four
  characters of the serial number, then stops.
- `--dry-run` sends only the version check and prints the reply fields (with
  the URL's query string cut off). It downloads nothing.
- `verify` works with no network. It recomputes SHA-256 values and compares
  them with the saved manifest.

## Request

From the pinned ankerctl (`libflagship/httpapi.py`, `seccode.py`):

1. Compute `sec_ts, sec_code = create_check_code_v1(duid, wifi_mac)` from the
   printer's `p2p_duid` and `wifi_mac` in the profile.
2. `POST https://make-app[-eu].ankermake.com/v2/hub/ota/get_rom_version` with
   `sn`, `sec_code`, `sec_ts`, `device_type` (`V8111` for the M5) and
   `current_version_name`.
3. Read the download URL and any checksum from the reply, then download the
   file over HTTPS.

The reply's field names are not known yet. The first `--dry-run` against a real
M5 settles them. The `/v1/hub` variant with `check_code` is the fallback. The
`/v1/app` endpoint needs signatures made inside the vendor app, so the tool
does not use it. The M5C device type and reply are unknown, so the M5C stays
unsupported until someone tests it.

## Output

    data/ota/<model>/<version>/
        package.zip        the file exactly as downloaded
        manifest.json      model, version, vendor checksum if given, SHA-256,
                           size, download time, region. No serial, DUID, MAC
                           or URL query string.
        SHA256SUMS         written last, the seal

Once `SHA256SUMS` exists, the directory is never changed, as with
`preserve.py`. A new version goes in a new directory.

## Safety and privacy

- The serial, DUID, MAC and any signed URL stay out of logs, output and the
  manifest. Output shows the model and the last four serial characters only.
- The tool contacts only the vendor's API host and the download host it names.
- It sits outside `safety.py` and `transport.py`, because it never talks to a
  printer. Its docstring says so.

## Tests

Standard library only, against a loopback fixture that plays the hub API and
the download host:

- dry run sends one request and writes nothing
- fetch writes package, manifest and seal, and no identifier appears in any of
  them or in the output
- a second fetch of a sealed version only verifies
- a checksum mismatch fails and leaves no seal
- an HTTP error is reported once, with no retry
- verify passes offline and fails on one changed byte

## Before building

1. Run the dry-run request once against a real M5 by hand and record the reply
   shape, with identifiers removed.
2. Confirm the download is reachable and the size matches the reply.
3. Then build the tool against that recorded shape.
