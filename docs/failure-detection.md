# Local print-failure detection

The vendor's AI detection depends on its app and often misses failures in
filament that matches the bed color. Liberator can score camera snapshots
with the open source Obico model on your own computer and alert you when a
print looks like it is failing. It only alerts. It cannot pause a print,
because Liberator has no print control yet.

## 1. Start the model

Install Docker Desktop. From the project folder run

    docker compose -f compose.watch.yaml up -d --build

The first build downloads the Obico ML API at a pinned commit, its base image
and about 200 MB of model weights. After that it runs offline. The API listens
on `127.0.0.1:3333` only. Allow two minutes for the model to load. To keep a
copy for a rebuild without internet, run
`docker save liberator-obico-ml-api:933a685 -o data/obico-ml-api.tar`.

## 2. Choose a snapshot URL

The model container downloads each frame itself, so the URL must work from
inside Docker. With the ankerctl reference running on the Mac, use

    http://host.docker.internal:4470/api/snapshot?printer_index=0

If ankerctl has an API key, add `&camera_token=<token>`. The token is in
`camera_token.key` in the ankerctl configuration folder, or in the
`ANKERCTL_CAMERA_TOKEN` environment variable. It opens read-only camera URLs
only. Never put the API key itself in this URL. Any other camera that serves a
JPEG snapshot also works.

## 3. Watch a print

    python3 tools/watch.py --image-url "http://host.docker.internal:4470/api/snapshot?printer_index=0"

Every 10 seconds the watcher sends the URL to the model, smooths the scores and
prints a line when the level changes between **ok**, **warning** and
**failing**. The first 30 frames (5 minutes) are never reported as failing.
Each frame is logged to `data/watch/<date>.jsonl`.

To get a macOS notification when the level rises:

    python3 tools/watch.py --image-url "..." \
      --on-alert 'osascript -e "display notification \"$LIBERATOR_WATCH_LEVEL\" with title \"Print watch\""'

`--sensitivity 1.5` alerts sooner and `0.7` later. Keep `--interval` at 10
seconds, because the thresholds were tuned for that rate. Press Ctrl-C to stop.

## Limits

- Tested against the real Obico ML API at commit `933a685` in Docker (about 3 s
  per frame on a CPU). Not yet tested with an M5 camera, which has a narrow,
  close view of the nozzle.
- The model looks for spaghetti-like failures. It will not see layer shifts or
  a nozzle printing in the air.
- Obico is AGPL-3.0. Liberator builds it from the upstream source and does not
  copy its code. The smoothing in `tools/watch.py` is an independent
  implementation of Obico's published method and parameters.
