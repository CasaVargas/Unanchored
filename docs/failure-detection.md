# Local print-failure detection

The vendor's AI detection depends on its app and often misses failures in
filament that matches the bed color. Unanchored scores camera frames with the
open source Obico model on your own computer. It alerts you when a print looks
like it is failing and, if you ask for it, pauses the print through your local
MQTT broker. No vendor server is involved in either step.

## Quick start on a Mac

1. Install Docker Desktop and start **Start-Slicer.command** with the
   [camera and monitoring](../README.md#camera-and-monitoring) set up.
2. For automatic pause, start the local broker in **Broker setup** and check
   that **Local MQTT → Monitor** shows fresh temperatures
   ([details](telemetry.md#managed-mosquitto-on-macos)).
3. Double-click **Start-Watch.command**. It builds and starts the model, asks
   whether to pause failing prints, and shows a macOS notification for every
   alert. Leave the window open. It can stay on between prints.

The first build downloads the Obico ML API at a pinned commit, its base image
and about 200 MB of model weights. After that it runs offline. The API listens
on `127.0.0.1:3333` only. To keep a copy for a rebuild without internet, run
`docker save liberator-obico-ml-api:933a685 -o data/obico-ml-api.tar`.

## What the watcher does

    python3 tools/watch.py --liberator --on-failing pause

- **Waits for a print.** It reads the print state from the slicer's monitor and
  opens the camera only while a job is running. It releases the camera when the
  print ends, so it never blocks **Connect** or a transfer between prints.
  Start it before or during a print.
- **Scores a frame every 10 seconds.** Frames go from the slicer to the model
  in memory, through a one-off address on this computer. Scores are smoothed
  and the level moves between **ok**, **warning** and **failing**. The first
  30 frames of each print (5 minutes) are never reported as failing.
- **Alerts** on every rise in level, and runs your `--on-alert` command.
- **Pauses or stops** at the failing level when you pass `--on-failing pause`
  or `--on-failing stop`. The default is to alert only. It then waits up to a
  minute for the printer to report the new state and tells you whether the
  pause was confirmed. An unconfirmed request is sent again, three times at
  most per print. After a confirmed pause it does not act again on that print,
  so a print you resume by hand is yours.
- **Says when it is blind.** If it cannot get or score frames for 30 frames in
  a row, it prints `BLIND` and runs the alert command. It keeps trying.
- **Logs** each scored frame to `data/watch/<date>.jsonl`. With `--save-frames`
  it also keeps the camera frame of each alert there. Nothing else is recorded.

Prefer pause over stop. A false alarm then costs a pause you can resume at the
printer, not the print.

### When a pause is allowed

The buttons in the slicer need a print-state event less than 60 seconds old.
The M5 reports its state only when it changes, so that rule would refuse a
pause in the middle of a long print. The watcher uses its own rule in
`tools/live.py`:

| Evidence in the last 60 seconds | Pause | Stop |
|---|---|---|
| State event "printing" | yes | yes |
| Earlier "printing" event, and progress notices between 0 and 100 % still arriving | yes | yes |
| Progress notices only (the monitor started mid-print) | yes | no |
| Paused, ended or nothing recent | no | no |

A refused request is reported at once with the reason, and tried again while
the print still looks like it is failing.

### Options

| Option | Use |
|---|---|
| `--source vendor` | Read print state from vendor MQTT. Needs internet. The default is `local` |
| `--source none` | Camera and alerts only. No monitor, no pause |
| `--printer "Name"` | Pick a saved M5 when Unanchored has more than one |
| `--sensitivity 1.5` | Alert sooner. `0.7` alerts later |
| `--on-alert 'command'` | Runs with `LIBERATOR_WATCH_EVENT` (`level`, `blind`, `pause-sent`, `paused`, `pause-unconfirmed`, `pause-refused`, and the same for stop), `LIBERATOR_WATCH_LEVEL` and `LIBERATOR_WATCH_SCORE` |
| `--frame-bind 172.17.0.1` | Docker on Linux. The model container cannot reach `127.0.0.1` there |

Keep `--interval` at 10 seconds, because the thresholds were tuned for that
rate. Press Ctrl-C to stop.

## Any other camera

The watcher also accepts a snapshot URL that the model container can download
itself. This mode alerts only.

    python3 tools/watch.py --image-url "http://host.docker.internal:4470/api/snapshot?printer_index=0"

With the ankerctl reference and an API key, add `&camera_token=<token>`. The
token is in `camera_token.key` in the ankerctl configuration folder. It opens
read-only camera URLs only. Never put the API key itself in this URL.

## What has been tested

- **In Docker with the real model** (Obico ML API at commit `933a685`, about
  3 s per frame on a CPU): a simulated print fed 34 clean frames and then
  Obico's published spaghetti examples through the real slicer request handler
  and monitor code. The watcher went to warning, then failing, sent one pause
  command (`commandType 1008`, value 2) to the printer's command topic and
  reported the confirmation.
- **Not tested on an M5.** No printer was available. Three things need a
  hardware run before you rely on automatic pause:
  1. The M5 camera has a narrow, close view of the nozzle. The model's hit
     rate on that view is unknown. Run with the default alert-only mode and
     `--save-frames` first.
  2. The watcher assumes progress notices arrive at least once a minute during
     a print. If they do not, a mid-print pause is refused and reported.
  3. Pause over a local broker was reported upstream on one M5 in April 2026.
     Unanchored's managed broker still awaits its first notices from a real M5.

## Limits

- The model looks for spaghetti-like failures. It will not see layer shifts or
  a nozzle printing in the air.
- The watcher and the browser tab share one camera session. Hiding the tab
  closes the camera. The watcher reopens it within 15 seconds.
- The Mac must stay awake with the slicer, the broker and Docker running.
- Obico is AGPL-3.0. Unanchored builds it from the upstream source and does not
  copy its code. The smoothing in `tools/watch.py` is an independent
  implementation of Obico's published method and parameters.
