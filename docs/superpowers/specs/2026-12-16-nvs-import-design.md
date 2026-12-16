# Printer keys from the printer's own file

Date: 2026-12-16. Status: draft, waiting for approval.

## Why

Unanchored needs an ankerctl `default.json` profile to reach a printer. Today
that comes from a vendor sign-in, or from a file the owner already has. After
the vendor servers close, an owner who loses that file, or buys a used
printer, has no way to make a new one.

[M5-Open](../../firmware-and-wifi.md#printer-credentials-without-an-account)
reports that the printer keeps the same values itself. They are in a plain text
file on the Linux board, `/usr/config/param_dir/nvs_app`, one `KEY=VALUE` per
line. Owners who used M5-Open's root method can copy it off, and M5-Open's
first-stage dumper saves it to the USB stick as `nvs_app.bak`.

This feature turns that file into a profile Unanchored can use.

## Goals

1. Import an `nvs_app` file the owner supplies into the ankerctl profile, from
   the command line and from the setup page.
2. Use the same safe write as the profile import that already exists:
   checked, atomic, mode 0600, earlier file kept as a backup.
3. Show only key names, never values. The file holds the MQTT key.
4. Say plainly what the imported profile can and cannot do. The camera may not
   work (see [Open questions](#open-questions)).

## Non-goals

- Getting the file. Unanchored does not root printers and does not run `adb`.
  The owner brings the file.
- Contacting the printer, the vendor or any network. This is a file
  conversion.
- The M5C. No root method exists for it. The importer refuses a file that says
  it is from another model.
- Writing anything back to the printer.

## Anti-goals

- Copying M5-Open code. The importer is written from the documented facts
  (path, field names, file format), with credit for the findings. See
  [Licensing](#licensing).
- Printing, logging or returning any value from the file other than the
  serial number's last four characters and the region.

## What the file holds

From M5-Open's notes, not yet seen by Unanchored:

| `nvs_app` key | Profile field | Notes |
|---|---|---|
| `P2PDid` | `p2p_duid` | PPPP device ID. Needed for LAN send. Required. |
| `AesKey` | `mqtt_key` | MQTT payload key. Lowercase hex, 32, 48 or 64 characters. Required. |
| `MqttAccount` | `sn` | Ends in `_<serial>` (seen as `eufy_fdm_<sn>`). Required. |
| `UserId` | `account.user_id` | Optional. A fixed placeholder if missing. |
| `MqttBroker`, `Domain` | `account.region` | `eu` if a host contains `-eu.`, else `us`. |
| `AliasName` | `name` | Optional. |
| `DevUUID` | `id` | Optional. Falls back to the serial number. |

Not in the file as far as anyone knows: `p2p_key`, the camera key Unanchored
sends as `encryptkey` with `START_LIVE` (`tools/live.py`, `tools/local.py`).
M5-Open's exporter leaves it empty and reports LAN file send working without
it.

## Design

### New module: `tools/nvs_import.py`

One file, standard library only. Docstring safety scope: "Reads a file the
owner supplies. Writes only the ankerctl profile through `vendor_keys.save`.
No printer or network contact."

- `parse(text) -> dict`. `KEY=VALUE` lines, split on the first `=`, both sides
  trimmed. Blank lines and `#` lines skipped. Refuses input over 64 KiB, input
  that is not UTF-8, and input with no `=` lines. The error never quotes the
  input.
- `fields(parsed) -> list[str]`. Key names only, sorted, for the report.
- `to_printer(parsed, ip=None) -> dict`. Builds one ankerctl printer entry
  from the table above. Raises `ValueError` naming the missing key, never its
  value. `model` is `V8111`. If the file carries a model key with any other
  value, refuse. The key name is a builder check against a real file.
  `p2p_key` is set only if a camera key turns up in a real file.
- `merge(existing, printer, user_id, region) -> dict`. If no profile exists,
  build a new one in ankerctl's own `__type__` format, so the pinned ankerctl
  code can load it and later sign-ins can merge into it
  (`vendor_keys._ankerctl_format`). If a profile exists, keep its account and
  every other printer. Replace the entry with the same serial number, or add
  the new one at the end. Report which index it got.
- `run(path, profile_path, ip=None, replace=False)`. Reads, parses, merges and
  calls `vendor_keys.save`. Returns `{"printer": index, "serial_tail": "…1234",
  "region": "us", "camera_key": False, "backup": name or None}`.

### Change to `tools/vendor_keys.py`

`validate()` needs a non-empty `p2p_key` today, so an imported profile would
be refused. Change it to accept a missing or empty `p2p_key` and leave every
other check as it is. The camera paths already refuse a printer without a key
with a clear message. Change that message to say the profile came from the
printer's file and has no camera key, and point to the docs.

Check every other reader of `p2p_key` before making the change. Today that is
`tools/live.py` and `tools/local.py` only.

### Command line

    python3 tools/nvs_import.py FILE [--ip ADDR] [--config PATH] [--replace] [--list]

- `--list` prints the key names in the file and stops. Nothing is written.
  This is the first thing to run on a real file.
- `--ip` sets `ip_addr`. Must be a private IPv4 address, the same rule
  `local.py --ip` uses.
- `--config` defaults to `paths.ankerctl_profile()`.
- Without `--replace`, an existing profile is still kept, and only the printer
  with the same serial is replaced. `--replace` is needed only to replace a
  profile that fails `validate()`.
- Exit 0 on success, 2 on a refused file, 1 on any other error. Output is one
  line: printer index, serial tail, region, camera key yes or no, backup name.

### Setup page

A third choice beside "Sign in" and "Import default.json": "Import from the
printer's file (nvs_app)". A file picker, an optional IP field and the same
"replace?" prompt as the existing import. The route reads the upload in
memory, calls `nvs_import`, and returns the result dictionary. The upload is
never written anywhere except as the profile. Loopback only, like every other
route.

### Docs

- `docs/local.md`: a section "No profile and no vendor account" covering the
  file, the command and the camera limit.
- `docs/firmware-and-wifi.md`: link the new section from "Printer credentials
  without an account".
- README setup section: one line next to the existing import option.
- `PLAN.md`: tick the item when it ships.

## Tests

`tests/test_nvs_import.py`, standard library only, made-up fixtures only.
Never a real file.

- Parse: comments, blank lines, `=` inside a value, CRLF, trailing spaces,
  oversized input, non-UTF-8, no `=` lines.
- Missing `P2PDid`, `AesKey` or `MqttAccount` each refused, and the message
  names the key and contains no fixture value.
- `AesKey` of the wrong length or not hex refused.
- Region from `MqttBroker` and from `Domain`.
- New profile has the `__type__` format and passes `validate()`.
- Merge into an existing profile: other printers and the account unchanged,
  same serial replaced in place, new serial added at the end.
- Backup made at 0600, profile at 0600 (reuses `vendor_keys.save`).
- Report and every error message checked to contain no fixture secret (key,
  DUID, full serial).
- `--list` writes nothing.
- `validate()` accepts an empty `p2p_key`. `live.video` and `local.camera`
  still refuse without one, with the new message.
- A setup-page route test that mirrors the existing profile import test.

## Open questions

1. **Camera key.** Is the PPPP camera key anywhere on the printer? Run
   `--list` on a real `nvs_app.bak` and look for a likely key name. If it is
   not there, the camera needs a profile from a vendor sign-in, and the docs
   say so. Searching the rest of `/usr/config` is a later step.
2. **Real key names.** The table comes from M5-Open's notes. The first real
   file confirms or corrects it. Change this spec before the code if they
   differ.
3. **Does a printer accept the imported keys?** Test on hardware: LAN send with
   `tools/local.py identify`, then MQTT telemetry through the local broker.
   Until then the docs say the import is tested in simulation only.

## Licensing

M5-Open's code is GPL-3.0. Unanchored is AGPL-3.0-or-later. GPL-3.0 section 13
allows the two to be combined, so copying would be legal if the notices were
kept. It is still not done here:

- Casa Vargas LLC holds the copyright to all of Unanchored's own code, which
  is what made the MIT to AGPL change possible without anyone's consent.
  Third-party code in the tree would end that for the files it touches.
- The facts needed (file path, key names, `KEY=VALUE` format) are not
  protected by copyright. The parser is a few lines.

M5-Open and M5-Open-Admin are credited in the module docstring and the docs
for the findings.

## Order of work

1. Run `--list`-style inspection by hand on a real `nvs_app.bak`, key names
   only, and settle open questions 1 and 2. Update this spec.
2. `vendor_keys.validate` change and the camera messages, with tests.
3. `tools/nvs_import.py` and its tests.
4. Setup page choice and route test.
5. Docs.
6. Hardware check (open question 3), then update the README's verified list.
