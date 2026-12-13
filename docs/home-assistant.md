# Home Assistant, read-only

Unanchored can show the printer in Home Assistant as eight sensors. It is
off until you turn it on.

**No Home Assistant has read these messages yet.** Tests use a stand-in
broker and check every packet.

## What it does

When on, Unanchored connects to **your own MQTT broker**, the one Home
Assistant already uses. This is not the printer's broker. It publishes:

| Topic | What |
|---|---|
| `homeassistant/sensor/liberator_m5/<sensor>/config` | MQTT discovery, retained |
| `liberator/m5/state` | One JSON message with all values |
| `liberator/m5/availability` | `online` while Monitor is on, else `offline` |

Sensors: print state, progress, nozzle temperature and target, bed
temperature and target, layer, time left.

## What it does not do

- **No control.** There are no start, pause, stop or temperature entities.
  An MQTT button cannot enforce Unanchored's confirmation step.
- **It never subscribes.** Nothing published by Home Assistant, or anyone
  else on that broker, reaches Unanchored or the printer.
- **No identity.** No serial number, device ID, printer address, key or
  file name is in any topic or message. The device is always
  `liberator_m5`.

## Set it up

1. In Home Assistant, check the MQTT integration is set up and discovery is
   on. Make a broker user for Unanchored if your broker needs a login.
2. On the dashboard, under **Home Assistant**, type the broker's address
   and port. Add the user name and password if needed.
3. Tick **Publish to this broker** and press **Save**.
4. Start Monitor. The device "AnkerMake M5" should appear in Home Assistant.

To stop, untick and save. **Remove the sensors** also clears the retained
discovery messages, so Home Assistant forgets the device.

## What to know

- The broker must be on this computer or your home network. A public
  address is refused.
- Values only flow while Monitor is on, and Monitor stops about 15 seconds
  after the dashboard tab closes. Then the sensors show unavailable.
- The password is kept in `data/homeassistant.json`, readable only by you,
  and is never shown again. **Without TLS it crosses your network in
  clear.** With TLS, the broker's certificate must be one this computer
  already trusts.
- If the broker cannot be reached, Unanchored tries again every 30 seconds
  and shows why on the dashboard.
- **Time left** is an estimate. It uses the slicer's time for a file in
  the file library, scaled by progress. Without one it uses the pace so
  far, and only when Unanchored saw the print start.
- Print state is `printing`, `paused`, `ended` or `unknown`.

## Not verified

- Discovery in a real Home Assistant. Field names follow its MQTT sensor
  documentation from memory.
- How Home Assistant shows an empty value, such as time left when idle.
- A real Mosquitto with a login, or TLS.

## Manual checklist

1. Set the broker and save with publishing on. Expect "Publishing".
2. Start Monitor. In Home Assistant, check the device and its eight
   sensors appear, and that there is nothing to press.
3. Check the nozzle and bed temperatures match the printer's screen.
4. During a print, check state, progress, layer and time left.
5. Close the dashboard tab. Expect the sensors to go unavailable.
6. In an MQTT tool, read `liberator/m5/#` and `homeassistant/sensor/liberator_m5/#`.
   Check no serial number appears.
7. Press **Remove the sensors**. Expect the device to disappear.
