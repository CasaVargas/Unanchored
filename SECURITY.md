# Security policy

Unanchored talks to a 3D printer that heats to 260 °C and moves on its own.
A bug that sends a command it should not is a security problem here, not
just a bug.

## Reporting a vulnerability

Report it privately through
[GitHub's private vulnerability reporting](https://github.com/CasaVargas/Unanchored/security/advisories/new).
Do not open a public issue.

Include what you ran, what happened and what you expected. Leave out your
printer's serial number, device ID, MQTT key and any `login.json` contents.
They are not needed.

This is a one-person project. Expect a first reply within a week. Fixes go
to `main`. There are no versioned releases, so only the latest `main` is
supported.

## In scope

- Anything that sends a printer command without passing through
  `tools/safety.py` and `tools/transport.py`, or gets past a confirm,
  unlock or never rule. See [command safety](docs/safety.md).
- A print starting, pausing or stopping without an explicit, confirmed user
  action.
- A server that listens on anything other than loopback, or accepts
  requests from other sites (CSRF, DNS rebinding).
- Device IDs, keys, account tokens or printer profiles written to logs,
  reports, exports or Home Assistant topics.
- A fallback to vendor servers without the user choosing it.
- `tools/preserve.py verify` passing on a snapshot that was changed.
- Path traversal or code execution through uploaded G-code, presets or
  calibration files.

## Out of scope

- Flaws in the printer firmware or the vendor cloud. Report those to
  eufyMake. Unanchored does not modify firmware.
- Attacks that need someone already running code on your computer.
- Problems in upstream projects Unanchored only archives, such as ankerctl,
  OrcaSlicer, Cura or Obico. Report those upstream.

## Hardware caveat

Printer control is tested against the simulator in `experiments/`, not on
real hardware, except where the README says otherwise. Do not test a report
on a printer you are not watching.
