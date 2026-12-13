# Print history and notifications

Unanchored can keep a log of your prints and tell you when one starts, ends
or needs you. Both work with no vendor server.

**Tested against replayed telemetry and a simulated printer only.** No real
print has been logged yet. What a real M5 reports when a print ends is
unverified.

Neither part sends anything to the printer.

## What it can and cannot see

History only records while **Monitor** is on. Monitor stops about 15
seconds after the dashboard tab closes. So:

- Keep the dashboard tab open during a print you want logged or notified.
- A print already running when Monitor comes on is logged from that point.
  It gets no "started" notice and its time shows as "at least".
- If Monitor goes off before the print ends, the end is not seen. The print
  is logged later as "End not seen".

The printer does not say why a print ended. **A failed print and a cancelled
print cannot be told apart.** Unanchored records:

| Result | Meaning |
|---|---|
| Finished | It ended at 99% or more |
| Stopped from Unanchored | It ended within 15 minutes of a stop sent from Unanchored, by you or by the failure watcher |
| Ended early | Anything else. Failed, or cancelled on the printer's screen |
| End not seen | Monitor was off, or no progress arrived for 15 minutes while watching |

## Events

| Event | When |
|---|---|
| Started | The printer reports printing, at least 30 seconds after Monitor came on |
| Paused, Resumed | The reported state changes |
| 25, 50, 75% | Reported progress passes the mark. Once each |
| Finished, Stopped, Ended early | The printer reports the print ended |
| Bed cooled | After a print with the bed at 45 °C or more, the bed drops below 35 °C. Watched for 3 hours |

## The log

One line per print in `data/history.jsonl` on this computer. Each has the
start and end time, duration, result, last progress, layer count when the
printer reported one, and the file name when Unanchored started the file
itself from **Files on the printer**.

Filament and time estimates are the slicer's own, copied from the
[file library](file-library.md) when a file there has the same name. They
are not measured. Totals count filament for finished prints only.

No device ID, address or key is stored. To clear the log, delete the file.

## Notifications

Off by default. Nothing is sent until you set a target and press **Save
notifications**. Settings are kept in `data/notify.json`, readable only by
you.

| Target | What you give | How it is sent |
|---|---|---|
| macOS | A tick box | A notification on this Mac, through `osascript` |
| ntfy | Server address and topic | `POST address/topic` with the text |
| Gotify | Server address and app token | `POST address/message` with the token in a header |
| Webhook | An address | `POST` with JSON: `event`, `title`, `message`, `name`, `progress_pct`, `time` |

- Each event is sent once to each target. A failed send is not retried.
  The page shows whether the last send to each target worked.
- A message holds the event, the file name when known, and the progress.
  Never a device ID, an address or a key.
- An address outside your home network is allowed, because you typed it.
  The page marks it as outside. Messages to it leave your network.
- Addresses with a login part (`user:password@`) are refused. Redirects are
  not followed. System proxy settings are not used.
- The Gotify token is never shown again after saving. Leave the field empty
  to keep it.
- **Send a test** sends one test message to every target that is on.

To turn everything off, clear the addresses, untick macOS and save.

## Not verified

- Any of this on a real printer. In particular: whether progress reaches
  99% before the end notice, and what state value a finished print sends.
- A real ntfy or Gotify server. Tests use a loopback server and check the
  request shape against each project's documentation.
- The macOS notification. The test checks the command, not that macOS
  shows it. macOS may ask to allow notifications from Script Editor.
- The 30 second rule for "started". A print begun within 30 seconds of
  turning Monitor on gets no "started" notice.

## Manual checklist for an M5

1. Open the dashboard. Under **Notifications**, tick macOS, save, press
   **Send a test**. Note whether a notification appears.
2. Optional: add an ntfy, Gotify or webhook address on your own network,
   save and test. Note the result shown for each.
3. Start Monitor. Wait a minute. Start a short print.
4. Note which notices arrive: started, 25, 50, 75%, finished.
5. When it ends, check **Print history**: result "Finished", a sensible
   duration, and the file name if you started it from Unanchored.
6. Leave the tab open. Note whether "Bed cooled" arrives, and the bed
   temperature shown at that moment.
7. Start another print and cancel it on the printer's screen. Expect
   "Ended early".
8. Start another and stop it from Unanchored. Expect "Stopped from
   Unanchored".
9. Send the three rows of `data/history.jsonl` back with the notes. They
   hold no device ID.
