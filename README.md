# AnkerMake Liberator

Keep a stock M5 usable without vendor servers, accounts, or an internet
connection, including after a cold start or replacement of the host computer.

**Current status** — Ten upstream source histories and 30 release assets have
passed offline recovery checks. On a stock M5, we verified a LAN session, live camera
frames and temperatures via optional vendor MQTT. Print start and control
have only been tested in simulation. The reference engine still uses vendor MQTT and HTTPS.

## Connect, watch and print on a Mac

Double-click **Start-Slicer.command** with Python 3.10+ and UltiMaker Cura
installed in /Applications (tested with Cura 5.14.1). Leave Terminal open.
At [the local slicer](http://127.0.0.1:4472/) select **Slice STL**, choose a
trusted STL in millimeters, adjust layer height, line infill and supports,
then **Slice and preview**. Inspect layers and **Download G-code** before
leaving the preview. Ctrl-C stops the server. This launcher runs independently
of Docker. The standalone HTML and Docker viewers cannot run CuraEngine.

A single mesh is centered in its supplied orientation. Input and output
are each limited to 32 MiB, with a two-minute engine timeout and the preview
limits below. Files are processed in a temporary directory on this Mac.
For printer access, prepare the [local transport](docs/local.md) first.
With an empty native registry the launcher copies saved entries from the
running local Docker Compose service when available. Later edits are local
to data/printer-setup. To update an IP, use **Add or update M5** and confirm
the device. Use a trusted LAN. Discovery is not cryptographic authentication.

### Camera and monitoring

Install FFmpeg and prepare the [transport](docs/local.md) with
`requirements-workflow.txt` in place of `requirements-local.txt`.
With no profile, run **Setup-Camera.command** once for the US region.
This optional step uses the pinned ankerctl CLI to contact the vendor
and store a private profile in the Mac user's Application Support folder.
Do not share the profile. The app matches the saved device identity before
using its keys. Read the [broker options](docs/telemetry.md#slicer-monitor).

- **Open camera** streams LAN video to this tab. Hiding the tab releases the
  camera. Close it before connecting or transferring. No recording is made.
- Choose **Vendor MQTT · Internet** and **Monitor** for vendor readings, or
  use **Broker setup → Start broker** for local MQTT. The printer needs
  separate DNS routing to send notices locally. No automatic vendor fallback. The camera
  works independently. Pause, resume and stop require a matching print-state
  event less than 60 seconds old. Verify the result on the M5.
- The direct LAN session and slicer do not need an account.

### Send a job

1. Select the M5 and click **Connect**. This verifies identity, establishes
   a short session and closes it. The printer's idle state is unknown.
2. Slice and inspect the job. Only the latest server-generated slice is
   eligible for transfer. Existing G-code files are preview-only.
3. Reconnect after five minutes. Both send options can replace the previous
   upload. Back it up and verify the machine is idle and the bed is clear.
   **Transfer to M5** sends data only. Storage after disconnect is unverified.
4. **Send and print** uploads the slice and asks the M5 to start in the same
   session after data acknowledgment. It requires the checkbox and typing
   PRINT. Stay with the machine. Check it directly before retrying any failure.
   The printer may have acted even if a response was lost.

If Docker times out or a direct Python invocation reports no route to host,
launch via Terminal using `open Start-Slicer.command` and check macOS Local
Network permissions. This Mac completed an M5 session using that launch path.

This experimental preset uses Cura's M5 definition plus explicit CLI
settings for 1.75 mm PLA, 0.4 mm nozzle, 210 °C nozzle, 60 °C bed,
0.20 mm first layer and skirt. It does not load your Cura desktop settings.
The output has been tested with a generated cube, not a physical M5.
Check material, orientation, supports, and machine start/end commands before use.

## Add an M5 on a Mac

![Liberator printer setup](Setup-preview.png)

Install [Docker Desktop for Mac](https://www.docker.com/products/docker-desktop/).
In the project folder, double-click **Start-Liberator.command** or run

    bash Start-Liberator.command

The launcher starts Docker Desktop, builds the image and opens
[local setup](http://127.0.0.1:4471/). The first build needs internet to
download the Python base image. Once built, run `docker compose up -d --no-build`
and open that address to start offline. Stop the separate live dashboard first
if it's using port 4471.

1. **Brand-new printer** walks you through the [official app pairing steps](https://support.eufymake.com/s/article/AnkerMake-App).
   Liberator cannot provision stock Wi-Fi over Bluetooth yet. The app may require
   an account. Skip this step if the M5 is already on Wi-Fi.
2. **Already connected** asks for the M5's private IPv4 address from your router.
   Liberator sends a discovery request only to that IP on UDP 32108. A compatible
   reply cannot prove the model. Confirm the address belongs to your M5.
3. Name the printer and save within two minutes. Liberator checks the identity
   again. Use **Check now** to retry later. If DHCP changes the IP, add the new
   address to update the matching entry.

### LAN connections

Saving opens the connection dashboard. Previously saved printers appear here
when you reopen the app. Select **Start monitor** for an immediate identity
check and a new check every 15 seconds. Only one printer per tab is monitored.
The monitor stops on a failed check or when the tab becomes hidden. Each bar
represents one of the last 24 checks in this view. Duration includes the full
browser request. Only the last successful match time persists across reloads.

![LAN connection monitor with a simulated M5 during testing](LAN-preview.png)

Setup runs locally without a broker. It sends no print commands and makes no
changes to the printer's own cloud connections. **G-code preview & demo** opens the offline viewer. Saving an address does not supply the keys needed for live telemetry.

The UI is bound to the Mac's loopback address. The Compose volume stores names,
addresses, device ID hashes and last successful check times. Use **Forget** to
remove an entry. `docker compose down` stops the service and keeps the volume.

If there is no reply, wake the M5, check the address, confirm LAN access for
Docker Desktop in macOS Privacy & Security and check for guest network isolation.
With the container running, use `bash Check-Printer.command 192.168.1.50`
(substitute your printer IP) to compare the same UDP check on macOS and inside
Docker. This needs Python 3 on the Mac. Neither check saves the printer or
prints the device ID. A timeout means no response arrived from the expected IP.

### When the Mac gets a reply and Docker times out

From the project folder run

    bash Start-Mac-LAN.command

Keep Terminal open while using the browser. Wait for **Mac LAN active**, then
select **Already connected**, enter the printer IP and save. This mode uses
Python 3 on the Mac for discovery, confirmation and **Check now**. The helper
passes the device identity hash or error through Docker Compose's local command
stream. The relay listens only on loopback inside the container. Docker publishes no extra port. The UI and registry stay in the
same container service and volume. The direct Docker diagnostic in
`Check-Printer.command` still bypasses the helper.

Press Ctrl-C to disconnect the helper. Docker stays up and returns to direct
checks. Run the Mac launcher above again after a container restart or whenever
you need the helper.

To compare with a native check, run `docker compose stop` followed by
`python3 docker/setup_server.py` (Python 3.10+). Open the same URL. This uses
a separate registry in `data/printer-setup/`. Press Ctrl-C before restarting Docker.

## Open the dashboard

![Liberator demo with an interactive spiral vase and simulated M5 readings](Liberator-preview.png)

Double-click [Liberator.html](Liberator.html) in your checkout or run
`open Liberator.html` from Terminal on a Mac. It works offline with no server
or Python installation. Rotate the demo vase, scrub layers, or change the
temperature chart interval. Demo geometry and temperatures are simulated.

Choose **Open G-code** to inspect a sliced job without sending it anywhere.
Rotate, zoom or scrub through distinct extrusion heights. Select **Only show
selected level** to isolate one height. XY span includes purge lines and
skirts. The plate is illustrative. This is not a compatibility or safety check.

Use plain single-tool millimeter G-code (.gcode, .gc, .gco) with explicit
G0/G1 moves, G90/G91 positioning, M82/M83 extrusion and G92 E resets.
The viewer assumes zero at home and ignores other M commands. Arcs,
continuous-Z extrusion and coordinate offsets are unsupported. Limits are
32 MiB, one million extrusion segments and 10,000 distinct heights.
Large jobs may slow rotation and loading.

**Load report** opens a saved JSON result from the [telemetry reader](docs/telemetry.md).
Redirect that command's output into `data/report.json` when collecting readings.
The report replaces the demo with a single read-only snapshot. Keep your
printer profile and keys private. Nothing is uploaded or sent to a printer.

## Monitor incoming readings

Select **Try monitor** in the standalone dashboard for a changing simulation.
Use **Model view** to return to the vase. No broker is needed for either preview.

![Simulated monitor with temperature history and data source](Monitor-preview.png)

For an existing local broker receiving M5 notices, follow the
[live dashboard setup](docs/telemetry.md#live-dashboard). The local server
displays incoming readings and never starts a print. The printer-to-broker
connection still needs hardware validation.

## Print quality and slicer profiles

Start with [print quality](docs/print-quality.md) for slicer choice, the
calibration order and fixes for adhesion, stringing, clogs and warping.
[Profiles](profiles/README.md) has OrcaSlicer and PrusaSlicer presets with the
Liberator upload host already set. Check a sliced file against the printer's
bed size and firmware limits before sending it.

    python3 tools/gcode_check.py part.gcode --model m5

Turn calibration results into slicer presets with `tools/filament_preset.py`.
[Local failure detection](docs/failure-detection.md) scores camera frames with
a pinned open source model on your computer. **Start-Watch.command** alerts you
and can pause a failing print through local MQTT, without the vendor app.
[Firmware and Wi-Fi](docs/firmware-and-wifi.md) covers what can and can't be
done without vendor servers, including USB-drive printing.

[Pain points](docs/pain-points.md) tracks which common problems Liberator
covers and what is still open.

## Phase 0 — Preserve

Use Python 3.10+ and Git. Extract the recovery ZIP under `data/` or run
`python3 tools/preserve.py fetch` once online. Then disconnect and run

    python3 tools/preserve.py verify

Add the M5C firmware, eufyMake's PrusaSlicer profiles, AnkerMake Studio source
and OrcaSlicer's Anker profiles
with `python3 tools/preserve.py fetch --lock extras.lock.json`, which writes a
separate snapshot to `data/extras`. See [recovery instructions](docs/preservation.md) for the exact scope, integrity
checks and a source restore with the transwarp dependency.

Keep OrcaSlicer itself with
`python3 tools/preserve.py fetch --lock slicers.lock.json`. It writes the pinned
2.5.3 macOS and Linux installers and the matching Anker profiles to
`data/slicers` (about 570 MB).

## Local MQTT telemetry — current experiment

Start with the [MQTT test guide](docs/telemetry.md). You can check an
existing Mac profile without network access or the recovery ZIP.

    python3 tools/telemetry.py --check-profile --printer 0

A separate lab runs a real local Mosquitto broker and a simulated M5.
Live hardware telemetry still needs a verified local source of notices.

## Phase 1B — Direct local client

[Prepare the local environment and test a stock M5](docs/local.md). This
client runs independently of the reference web server. Start with the
simulator and the identity-only command on an isolated trusted LAN.

    data/lan/bin/python experiments/lan_lab.py
    data/lan/bin/python tools/local.py identify --printer 0

Do not run the reference server alongside it. Status remains unknown and
print execution is disabled.

## Phase 1 — Reference comparison on an isolated LAN

Read [the test procedure](docs/offline.md) first. Block WAN on **both** the Mac
and the printer, preserve their LAN connection and cold start both. Use an idle
M5 with an existing ankerctl configuration. Stop any other instance. On Apple
Silicon, use the correct zero-based printer index in both terminals.

    python3 tools/start_reference.py --wan-blocked --printer 0

In another terminal, after at least 75 seconds, run

    python3 tools/audit.py --cold-isolated --printer 0 --discover --camera

The flags record your confirmation. They do not enforce isolation. The
reference process can attempt outbound connections. Stop it before restoring
WAN. The optional discovery step can update saved printer IPs. Camera checks
discard the image. Reports in `data/reports/` omit credentials and identifiers.
No diagnostic sends a print, heating, motion or G-code command.

The existing `run.sh` is a separate legacy launcher that can download dependencies
and use vendor services. Keep it out of isolated testing.

## Development

    python3 -m unittest discover -s tests -v
    node --test tests/gcode.test.cjs

The tests use temporary local repositories and a loopback HTTP fixture. The
[original draft](SPEC.md) and kickoff prompt are historical. Further work will
compare engines and replace remaining online requirements. Slicer setup is
covered [here](docs/slicer-setup.md).
