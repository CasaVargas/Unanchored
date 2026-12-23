# Run on Unraid

Unanchored can run as a container on an Unraid server. It serves the same web
page as the desktop tools, on your home network, behind an access token.

**Status: untested.** No Unraid server has run this yet. No real printer has
been used through the container. The arm64 image is unproven until CI builds
it. Real reverse proxies (SWAG, Nginx Proxy Manager) have not been tried.
Printer control has only been tested against the simulator. The
[README](../README.md#what-works-today) lists what has run on real hardware.

On a Mac, you may want [the macOS app](desktop.md) instead.

## What you need

- The image `ghcr.io/casavargas/unanchored`. It is published only when the
  owner tags a release (`v*`). Until the first tag exists there is nothing to
  pull.
- A folder for app data, for example `/mnt/user/appdata/unanchored`.
- A `default.json` with your camera keys (see [Camera keys](#camera-keys)).

## Install from the template

The template is `unraid/unanchored.xml` in this repo. How Unraid adds a user
template depends on the Unraid version and has not been checked. On recent
versions, copying the file to
`/boot/config/plugins/dockerMan/templates-user/` is believed to work. You can
also enter the same settings by hand in Docker, Add Container. Its settings:

| Setting | Variable | Default |
|---|---|---|
| Port | `UNANCHORED_PORT` | `4472` |
| App data | `/data` | `/mnt/user/appdata/unanchored` |
| Host names | `UNANCHORED_HOSTS` | empty, required |
| Access token | `UNANCHORED_TOKEN` | empty, optional |

The template uses host networking and these extra parameters:
`--read-only --tmpfs /tmp --cap-drop=ALL --security-opt=no-new-privileges`.

**New app data folder.** The container runs as user `99:100`. Run this once
before the first start:

    mkdir -p /mnt/user/appdata/unanchored && chown 99:100 /mnt/user/appdata/unanchored

Without it the container exits with "check the data folder ... writable".

## Install with `docker run`

This matches the template, with host networking:

    docker run -d --name unanchored --network host \
      --read-only --tmpfs /tmp --cap-drop=ALL --security-opt=no-new-privileges \
      -e UNANCHORED_PORT=4472 \
      -e UNANCHORED_HOSTS=tower,tower.local,192.168.1.20 \
      -v /mnt/user/appdata/unanchored:/data \
      ghcr.io/casavargas/unanchored:latest

Replace the host names with the ones you type in the browser. To pass your
own token add `-e UNANCHORED_TOKEN='<your token>'`.

## Host names and `UNANCHORED_HOSTS`

The server only answers to names you list. List every name and address you
type in the browser, comma-separated. The container's own port is added for
you, so `tower` also allows `tower:4472`. List a port only for a port mapping
or a proxy on another port. Case does not matter: `Tower` also matches
`tower`. A pasted address such as `http://tower.local:4472/` is cut to
`tower.local:4472`.

If you open an unlisted name, the page shows a 403 with this text:

> Add this address to UNANCHORED_HOSTS.

Add the exact name from your address bar, then restart the container.
`127.0.0.1` is always accepted. If `UNANCHORED_HOSTS` is empty the container
refuses to start.

With bridge networking and a port mapping such as `-p 8080:4472`, the browser
sends `tower.local:8080`. List `tower.local:8080`, with the port.

## Access token

Every page and route needs a session, except:

- `/health`, which answers only `ok` and the protocol state;
- the sign-in page `/signin` and its `POST /signin`;
- the two upload-host routes, `/api/version` and `POST /api/files/local`,
  which need the upload API key instead (see [Send from a slicer](#send-from-a-slicer)).

You get a session by signing in with the token.

- If you set `UNANCHORED_TOKEN`, that value is used. It must be at least 32
  characters.
- If you leave it empty, the first start makes a token and saves it in
  `access-token` in the app data folder (file mode 0600). The log says where
  the file is. It never prints the token.
- To change it, set `UNANCHORED_TOKEN`, or delete `access-token` and restart.
  A new one is made.
- Treat it like a password. It is not in git and not in logs.

## Sign in and sign out

Open the page. You are sent to the sign-in page. Paste the token. The server
sets a session cookie (HttpOnly, SameSite=Strict) that lasts 30 days.

Sessions are kept in memory. **Restarting the container signs everyone out.**

There is no sign-out button in the dashboard yet. A browser can sign out with
a `POST` to `/signout`. Clearing the cookie or restarting the container also
works.

Wrong tokens are rate limited: five failures in 60 seconds per client
address block new sign-ins for that address for the rest of the window.
There is no permanent lockout. Sessions that already exist keep working.

**Cookies are not port-scoped.** Other services reached at the same host
name, on another port, also receive the session cookie. For a stronger setup
use HTTPS through a reverse proxy with its own host name.

## Camera keys

The container has no vendor sign-in, so a vendor password never crosses your
network. If you choose the vendor MQTT source in Monitor, the container does
connect to the vendor's MQTT server.

Make a `default.json` on a computer that can reach the printer: use the
Unanchored desktop app or ankerctl. Then open the setup page in the container
and use **Import default.json**. Keep the file private. Do not share it.

## Send from a slicer

The upload host works from another machine. In OrcaSlicer or PrusaSlicer
choose host type **OctoPrint**, host `http://<listed host>:4472`, and paste
the API key. Use a host name that is listed in `UNANCHORED_HOSTS`, and the
port you set. Copy the key from **File library → Show API key** in the
dashboard.

The upload route uses the API key, not the sign-in cookie. Other routes are
still gated. Files are stored and checked, never sent to the printer. See
[Slicer setup](slicer-setup.md).

## HTTPS through a reverse proxy

SWAG or Nginx Proxy Manager can put HTTPS in front. Two rules:

- The proxy must pass the `Host` header unchanged.
- Add the proxy's name, for example `unanchored.example.lan`, to
  `UNANCHORED_HOSTS`.

**Rate limit behind a proxy.** The server never trusts `X-Forwarded-For`, so
every client shares the proxy's address. Five wrong tries from anyone block
new sign-ins for everyone for 60 seconds. Existing sessions keep working.

Not tested with a real proxy.

## Networking

**host (default).** The container shares the server's network, so it can find
the printer on the LAN. If you change `UNANCHORED_PORT`, the template's WebUI
link still opens 4472. Open the new port by hand.

**Port 8789, the printer relay.** It carries the printer's MQTT traffic to
the local broker. It is not behind the access token. It runs only after you
start the local broker, and it accepts connections only from the saved
printer's address.

**br0.** Give the container its own address and open port 4472 on it. The
printer relay is on 8789 of that address.

**Bridge.** Needs `-p` mappings and may not reach the printer. Use it only if
you know why you need it.

`--lan --bind X` binds only the address X (for example the br0 address). The
image's healthcheck then fails unless X is `0.0.0.0`. The default command
binds `0.0.0.0`, so leave it alone unless you accept that.

## What is untested

- No Unraid run yet.
- No real printer through the container: LAN session and camera on an M5 are
  still to check.
- The arm64 image is unproven until CI builds it.
- Real reverse proxies.
- The M5C is simulation only.

## For maintainers

- Images are built and published by `.github/workflows/container.yml`, only
  on `v*` tags. The image is `ghcr.io/casavargas/unanchored` for amd64 and
  arm64.
- Release tags must be `v` plus a semantic version, such as `v0.1.0`. Any other
  `v*` tag fails before anything is built. A prerelease such as `v0.1.0-rc.1` is
  published under its own version only. `:latest` moves only for a stable
  version.
- A release pushes the same images the build job smoke-tested. Nothing is
  rebuilt for publishing.
- The GHCR package is private when first published. The owner makes it public
  once in GitHub's package settings.
- The image build uses the vendored protocol code through
  `tools/vendor_protocol.py`:

      python3 tools/vendor_protocol.py build --snapshot S --out O
      python3 tools/vendor_protocol.py notices --snapshot S --out O
      python3 tools/vendor_protocol.py verify --folder F

- Submitting to Community Applications waits for the hardware check in
  [PLAN.md](../PLAN.md#native-apps).

See [safety.md](safety.md#where-the-server-listens) for how LAN mode is
guarded.
