# M5C support

**No M5C has been tried.** Everything here is from the published firmware,
the pinned community codec and a simulator. If you own an M5C, please run
the checklist at the end and open an issue with what happened.

## What works in simulation

- **Monitor and control over MQTT.** Unanchored finds an M5C (`V8110`) in the
  saved profile, reads its messages and builds one guarded link with M5C
  limits. Console, temperatures, motion, tuning, levelling, firmware
  settings, stored files and pause, resume and stop all use that link.
- **M5C limits.** Nozzle 0 to 300 °C, bed 0 to 115 °C, and the M5C's own
  travel. The firmware accepts 310 °C. Unanchored stops at 300 like the
  vendor app.
- **No camera, light or timelapse.** The M5C has none. The camera route
  refuses, and timelapse will not start while an M5C is monitored.
- **`M112` is never sent to an M5C.** It halts the printer until a power
  cycle. Unlocking the console does not change this.

## The packet format

The M5C sends its MQTT messages with a 24-byte header. The M5 uses 64
bytes. Byte 6 names the format: 1 for the short header, 2 for the long one.

| | M5 | M5C |
|---|---|---|
| Read from the printer | long only | short or long |
| Sent to the printer | long | long |

- **Reading** uses the pinned reference codec. It already reads both.
- **Sending** uses the long header for both models. That is what the
  reference does, and it is the only tool with M5C users. Nothing shows
  that an M5C reads a short-header command. `SEND` in `tools/packet.py` is
  the one place to change if a tester finds otherwise.
- `tools/packet.py` holds a plain copy of both formats for tests. It was
  compared with the reference using real AES: both formats match byte for
  byte, and each side reads the other's packets.

The M5 path is unchanged. An M5 still refuses a short-header message.

## What does not work for an M5C

- **Send and start over the LAN.** `tools/local.py` still accepts the M5
  only. Use a USB stick or the vendor's own transfer, then start the file
  from **Files on the printer**.
- **Anything the M5 shows on its screen.** The M5C has no screen.

## Unknown until someone tests

- Whether an M5C can be added as a saved printer. Adding uses the same
  LAN probe as the M5.
- Whether an M5C connects to the local broker the way an M5 does.
- Whether an M5C answers G-code sent with the long header.
- Whether replies are cut short, as on the M5.
- What an M5C writes in the packet length field. It is not checked.

## Try it without a printer

    python3 experiments/console_lab.py --m5c

Open http://127.0.0.1:4473. The simulated M5C uses the real routes.

## Checklist for an M5C owner

Stay next to the printer. Stop at the first step that fails and report it.

1. Sign in once with `Setup-Camera.command`, then add the M5C by its
   address. Does it save?
2. Start the local broker and press **Monitor**. Does the status line say
   "M5C, untested on hardware"? Do temperatures appear?
3. In the console, send `M105`. Is there a reply? Is it cut short?
4. Set the bed to 40 °C and confirm. Does it heat? Then press Cooldown.
5. Home all. Does it home? Jog X by 10 mm.
6. Check the camera button is greyed out.
7. Do **not** send `M112`. Check the console refuses it.

Report which step failed and the text on the status line. Do not post
serial numbers or keys.
