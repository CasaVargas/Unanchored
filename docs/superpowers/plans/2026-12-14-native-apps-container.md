# Unraid Container and LAN Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the Part 1 core as an always-on Unraid container that serves the dashboard to browsers on the LAN, behind an access token.

**Architecture:**
- **One process.** `tools/serve.py --lan` runs the same core as the desktop app. LAN mode adds an access gate (`tools/access.py`): one token, a sign-in page and a session cookie. It also widens the `Host` check to the names the owner configures.
- **Image and template.** `docker/Dockerfile.server` packages the core, the vendored protocol, Mosquitto and FFmpeg. `unraid/unanchored.xml` is the Unraid template.
- **CI.** A GitHub Actions workflow builds both architectures and smoke-tests the image. It publishes to GHCR only on a `v*` tag.

**Tech Stack:** Python standard library (`hmac`, `secrets`, `http.cookies`), Docker BuildKit and buildx, GitHub Actions, Unraid template XML.

**Spec:** `docs/superpowers/specs/2026-12-14-native-apps-design.md`. The relevant sections are "3. Unraid container", "Container network access", "Vendor keys" (container: import only) and "Build and release". Part 1, the core, is merged (PR #68).

## Global Constraints

- **LAN mode is off unless `--lan` is given.** The image sets it. The desktop app never does. Without `--lan`, `serve.py` still binds `127.0.0.1` only, and every Part 1 check is unchanged.
- **`--lan` needs an access token of at least 32 characters.** If none is set, one is generated on first start and written to `<data>/access-token` with mode 0600. The log says where the token is, never the token itself.
- **Every route except `/health` needs the token:**
  - once through a sign-in page;
  - after that, an `HttpOnly`, `SameSite=Strict` cookie;
  - upload-host requests (`/api/version`, `/api/files/local`) keep their own API key instead.
- **The `Host` check accepts the configured names and addresses** as well as `127.0.0.1`. Dashboard routes keep the `Origin` and `X-Liberator` checks.
- **Sign-in failures are rate-limited** per client address. The owner is never locked out for good.
- **Plain HTTP.** The docs show a reverse proxy (SWAG, Nginx Proxy Manager) for HTTPS.
- **The container is import-only for camera keys.** `allow_vendor_login` is false in LAN mode, so a vendor password never crosses the LAN.
- **The image:**
  - `python:3.12-slim`, pinned by digest;
  - the pinned requirements;
  - a non-root user (`99:100`, Unraid's `nobody:users`);
  - a read-only root filesystem with all capabilities dropped;
  - `/data` as the one volume;
  - a healthcheck on `/health`;
  - Mosquitto and FFmpeg from the base image's packages;
  - no Cura.
- **GHCR:** `ghcr.io/casavargas/unanchored`, for `amd64` and `arm64`.
- **Template:** network `host` by default, with `br0` documented. It sets the port, the appdata path, the access token and the host names.
- **Licensing:** each image carries the bundled ankerctl's license and a link to its pinned commit (GPL-3.0). Unanchored is AGPL-3.0-or-later.
- **Repo rules:**
  - Raw device IDs, keys, tokens and profiles stay out of git, logs and reports.
  - Never regenerate a checksum to make a failure pass.
  - Do not add entries to `sources.lock.json`.
  - Docs use plain, short sentences and say what is untested.
- **Python version:** code must run on Python 3.12 (the image) and 3.14 (the Mac venv). Use only the standard library in `tools/access.py`.
- **Docker is not installed on the development Mac.** Image builds are proved in CI. Local tests cover everything that does not need Docker.

## Review Focus

1. **HTTPS reverse proxy.** The browser sends `Origin: https://unanchored.example` and the proxy forwards `Host: unanchored.example` with no port. Sign-in and every dashboard POST must work. Pinned in Task 3: `test_proxy_origin_https`.
2. **Edited token file.** A trailing newline must still work. A short or empty file must refuse to start with a plain message, never fall back to a weak token or crash. Pinned in Task 2: `test_token_file_trailing_newline` and `test_token_file_too_short`.
3. **Opened by an address not in `UNANCHORED_HOSTS`.** For example, an IP when only `tower.local` is listed. Expect a plain 403 that names the setting to change, not a blank page. Pinned in Task 3: `test_unlisted_host_message`.
4. **Container restarted while a dashboard tab is open.** Sessions live in memory, so they are lost. The page must go to `/signin`, not loop on errors. Pinned in Task 3: `test_api_without_session_is_401_json`. Also `tests/test_access_pages.py`, which checks that both pages send a 401 to `/signin`.
5. **Unraid appdata folder owned by root**, so the container (uid 99) cannot write the token. Expect a plain "check the data folder" message and exit 1, not a traceback. Pinned in Task 3: `test_lan_unwritable_data`.

---

### Task 1: One place for the Host and Origin checks

**Files:**
- Modify: `tools/slicer.py` (`Handler.valid`, `setup_allowed`, `do_POST`, the uploads host answer near line 654, `build()`)
- Test: `tests/test_slicer.py` (new class `Hosts`)

**Interfaces:**
- Produces:
  - `server.hosts: set[str]`, the `Host` header values the server accepts. `build()` sets it to `{f"127.0.0.1:{server.server_port}"}` after binding, so it holds the real port when `port=0`.
  - `Handler.valid() -> bool`: `self.headers.get("Host") in self.server.hosts`.
  - `Handler.same_origin() -> bool`: `Origin == "http://" + Host`. It also accepts `"https://" + Host` when `getattr(self.server, "lan", None)` is set; Task 3 sets that.
  - `setup_allowed` and `do_POST` call `same_origin()` instead of building the string inline.
  - The `/printer/uploads` answer's `host` field is the request's `Host` header, which is already checked by `valid()`.
- Servers made without `build()`, such as `experiments/console_lab.py`, have no `hosts`. `valid()` must then fall back to `f"127.0.0.1:{self.server.server_port}"`, read with `getattr`.

- [ ] **Step 1: Write the failing tests** in `class Hosts`:
  - `test_hosts_set_after_bind`: `build(port=0)` gives `server.hosts == {f"127.0.0.1:{server.server_port}"}`.
  - `test_extra_host_accepted`: after `server.hosts.add("tower.local:%d" % port)`, `GET /health` with `Host: tower.local:<port>` returns 200. `Host: other:<port>` returns 403.
  - `test_https_origin_refused_without_lan`: a setup POST with `Origin: https://127.0.0.1:<port>` returns 403.
  - `test_bare_server_still_loopback`: a `ThreadingHTTPServer` built on `slicer.Handler` without `build()` answers `/health` for `Host: 127.0.0.1:<port>`.
- [ ] **Step 2: Run them.** Run: `python3 -m unittest tests.test_slicer.Hosts -v`. Expected: `test_hosts_set_after_bind` fails with `AttributeError`.
- [ ] **Step 3: Implement** the interfaces above. Behaviour without LAN mode is unchanged.
- [ ] **Step 4: Run** `python3 -m unittest tests.test_slicer tests.test_vendor_keys tests.test_serve -v`. Expected: all OK.
- [ ] **Step 5: Commit.** `git commit -am "refactor: one place for the Host and Origin checks"`

### Task 2: Access token, sessions and the sign-in limiter

**Files:**
- Create: `tools/access.py`, `docker/signin.html`
- Test: `tests/test_access.py`

**Interfaces:**
- Produces, in `tools/access.py` (standard library only, no printer, no network):
  - `MIN_LENGTH = 32`, `COOKIE = "unanchored_session"`, `LIFETIME = 30 * 86400`.
  - `load_token(data: Path, given: str | None) -> tuple[str, str]`. It returns `(token, where)`:
    - If `given` is non-empty, use it after stripping whitespace. `where` is `"the template"`.
    - Otherwise read `data / "access-token"`, stripped. `where` is that path as text.
    - Otherwise generate `secrets.token_urlsafe(32)` and write it with mode 0600: temp file, `os.replace`, `encoding="utf-8"`. `where` is the path.
    - A token shorter than `MIN_LENGTH` raises `ValueError("The access token must be at least 32 characters.")`.
    - Write errors raise `OSError`.
  - `check(given: object, token: str) -> bool`: `isinstance(given, str)` and `hmac.compare_digest` on UTF-8 bytes.
  - `class Sessions(lifetime=LIFETIME, limit=64)`:
    - `create() -> str` returns `secrets.token_urlsafe(32)`. Past `limit`, it drops the oldest session.
    - `valid(value: str | None) -> bool` is false once a session is past its lifetime.
    - `drop(value) -> None`.
    - It is thread-safe, with one `threading.Lock`.
    - `now` is injectable for tests, as `Sessions(clock=time.monotonic)`.
  - `class Limiter(attempts=5, window=60, clock=time.monotonic)`:
    - `blocked(address) -> bool` is true after `attempts` failures within `window` seconds for that address.
    - `failed(address)` and `succeeded(address)`; a success clears that address.
    - It is thread-safe. It keeps at most 1024 addresses and drops the oldest.
  - `cookie(value: str) -> str` returns `f"{COOKIE}={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={LIFETIME}"`. `cookie("")` returns the same with `Max-Age=0`.
  - `session_from(header: str | None) -> str | None` parses a `Cookie` header with `http.cookies.SimpleCookie`. On a parse error it returns `None`.
- `docker/signin.html`:
  - one token field (`type="password"`, `autocomplete="current-password"`) and a Sign in button;
  - it posts JSON `{"token": ...}` to `/signin` with `X-Liberator: signin`;
  - on 200 it goes to `/`;
  - on 401 or 429 it shows the server's `error` text with `textContent`;
  - no `innerHTML`, no external resources;
  - styled from `docs/design.md` and the existing `docker/setup.html` tokens.
  - The text says where the token is: "Find it in access-token in your Unanchored appdata folder, or in the template."

- [ ] **Step 1: Write the failing tests** in `tests/test_access.py`:
  - `test_generates_and_reuses`: the first call on an empty temp folder writes `access-token` with mode `0o600`, and the token has length ≥ 32. A second call returns the same token.
  - `test_token_file_trailing_newline`: a file holding `"x" * 40 + "\n"` gives `"x" * 40`.
  - `test_token_file_too_short`: `"short\n"` raises `ValueError` whose text contains `"32 characters"`. An empty file raises too.
  - `test_given_token_wins`: `load_token(tmp, "y" * 32)` returns `("y" * 32, "the template")` and writes no file.
  - `test_check_constant_time_types`: `check(None, t)`, `check(5, t)` and `check("", t)` are all false. `check(t, t)` is true.
  - `test_sessions_expire_and_cap`: use a fake clock. A session is valid, then invalid after `lifetime + 1`. Past `limit` the oldest is dropped. `drop` works.
  - `test_limiter_blocks_then_recovers`: 5 failures in the window block the address. A different address is not blocked. After `window + 1` it is no longer blocked. `succeeded` clears it.
  - `test_cookie_flags`: `cookie("abc")` contains `HttpOnly`, `SameSite=Strict` and `Path=/`. `session_from("a=b; unanchored_session=abc")` returns `"abc"`. `session_from("garbage;;=")` returns `None`.
- [ ] **Step 2: Run them.** Run: `python3 -m unittest tests.test_access -v`. Expected: `ModuleNotFoundError: No module named 'tools.access'`.
- [ ] **Step 3: Implement** `tools/access.py` and `docker/signin.html`.
- [ ] **Step 4: Run them.** Run: `python3 -m unittest tests.test_access -v`. Expected: all OK.
- [ ] **Step 5: Commit.** `git add tools/access.py docker/signin.html tests/test_access.py && git commit -m "feat: access token, sessions and sign-in limiter for LAN mode"`

### Task 3: LAN mode in the server and serve.py

**Files:**
- Modify: `tools/slicer.py` (a gate in `do_GET`/`do_POST`, the `/signin` and `/signout` routes, `enable_lan`), `tools/serve.py` (`--lan`, `UNANCHORED_PORT`, `UNANCHORED_HOSTS`, `UNANCHORED_TOKEN`), `Liberator.html` and `docker/setup.html` (send a 401 to `/signin`)
- Test: `tests/test_lan.py` and `tests/test_access_pages.py`

**Interfaces:**
- Consumes: Task 1's `server.hosts` and `same_origin()`, and Task 2's `access` module.
- Produces:
  - `slicer.enable_lan(server, token: str, names: list[str]) -> None`:
    - sets `server.lan = access.Sessions()` and `server.limiter = access.Limiter()`;
    - sets `server.token = token` and `server.allow_vendor_login = False`;
    - for each name, adds both `name` and `f"{name}:{server.server_port}"` to `server.hosts`.
    - Names are used as given. IPv6 literals are written in brackets.
  - **`Handler.gate() -> bool`, called first in `do_GET` and `do_POST`.**
    - It returns True when `server.lan` is unset.
    - Exempt: `GET /health`, `GET /signin`, `POST /signin`, and the upload-host routes `GET /api/version` and `POST /api/files/local`, which keep the API key.
    - A valid session cookie passes.
    - Otherwise:
      - `GET /`, `/setup` and `/preview` get a 303 to `/signin`;
      - other GETs and all POSTs get 401 with JSON `{"error": "Sign in first."}`.
    - `valid()` still runs first. An unlisted `Host` gets 403 with the text `"Add this address to UNANCHORED_HOSTS."`
  - **`POST /signin`**:
    - checks: `valid()`, `same_origin()`, `X-Liberator: signin`, JSON content type, body 1..512 bytes;
    - if blocked: 429 `{"error": "Too many tries. Wait a minute."}`;
    - wrong token: 401 `{"error": "Wrong token."}` and `limiter.failed`;
    - right token: 200 `{"ok": true}` with `Set-Cookie: access.cookie(sessions.create())` and `limiter.succeeded`.
    - The client address is `self.client_address[0]`. `X-Forwarded-For` is never trusted.
  - `POST /signout`: same checks. It drops the session and answers 200 with `Set-Cookie: access.cookie("")`.
  - `GET /signin` serves `docker/signin.html`.
  - **`serve.py`:**
    - `--port` defaults to `int(os.environ.get("UNANCHORED_PORT", 4472))`.
    - `--lan` binds `0.0.0.0`. `--bind` other than `127.0.0.1` without `--lan` still exits 2.
    - With `--lan`, an empty `UNANCHORED_HOSTS` (comma list, entries stripped) prints `Set UNANCHORED_HOSTS to the names and addresses you use to open Unanchored.` and exits 2.
    - `load_token(paths.data_dir(), os.environ.get("UNANCHORED_TOKEN"))` runs before `build()`. A `ValueError` prints its text and exits 2. An `OSError` prints the existing data-folder message and exits 1.
    - After `build()`, it calls `enable_lan`, then prints `LAN mode. The access token is in <where>.` to stderr.
    - The ready line is unchanged.
  - **`Liberator.html` and `docker/setup.html`** each get one `window.fetch` wrapper, defined once near the top of the script. When a response's status is 401, it sets `location.href = "/signin"`.

- [ ] **Step 1: Write the failing tests** in `tests/test_lan.py`. The tests:
  - start `tools/serve.py --lan --port 0` as a child, with `UNANCHORED_BUNDLED=1`, a temp `UNANCHORED_DATA`, and `UNANCHORED_HOSTS=tower.local,192.0.2.10`;
  - read the ready line and the token from `<data>/access-token`;
  - never print the token.

  Tests:
  - `test_health_open`: `/health` with `Host: tower.local:<port>` returns 200 with no cookie.
  - `test_root_redirects_to_signin`: `GET /` returns 303 with `Location: /signin`.
  - `test_api_without_session_is_401_json`: `POST /printer/list` with valid Origin and `X-Liberator` returns 401, and the body JSON has `error`.
  - `test_signin_wrong_then_right`: a wrong token gives 401. The right one gives 200 and a `Set-Cookie` containing `HttpOnly` and `SameSite=Strict`. With that cookie, `GET /` returns 200.
  - `test_signin_rate_limited`: six wrong tries give 429 on the sixth.
  - `test_proxy_origin_https`: `Host: tower.local` (no port), `Origin: https://tower.local`, sign in, then `POST /printer/list` returns 200.
  - `test_unlisted_host_message`: `Host: 198.51.100.7:<port>` returns 403 with body `Add this address to UNANCHORED_HOSTS.`
  - `test_vendor_login_off`: signed in, `POST /api/vendor/login` returns 403.
  - `test_upload_host_uses_api_key`: `GET /api/version` with the API key from `<data>/upload-key` and no cookie returns 200.
  - `test_token_not_logged`: the child's stderr contains `access-token` and not the token.
  - `test_lan_needs_hosts`: with no `UNANCHORED_HOSTS`, exit 2 and the message.
  - `test_lan_short_token`: `UNANCHORED_TOKEN=short` gives exit 2 and `32 characters`.
  - `test_lan_unwritable_data`: a data folder with mode 0500 gives exit 1 and `check the data folder`. Skip when running as root.
  - `test_loopback_unchanged`: without `--lan`, `GET /` returns 200 with no cookie, and `--bind 0.0.0.0` exits 2.

  In `tests/test_access_pages.py`, `test_pages_send_401_to_signin` checks that `Liberator.html` and `docker/setup.html` each contain the wrapper exactly once (`=== 401` and `"/signin"`).
- [ ] **Step 2: Run them.** Run: `python3 -m unittest tests.test_lan tests.test_access_pages -v`. Expected: failures, since `--lan` is unknown.
- [ ] **Step 3: Implement** the interfaces above.
- [ ] **Step 4: Run them, plus the Part 1 server tests.** Run: `python3 -m unittest tests.test_lan tests.test_access_pages tests.test_serve tests.test_slicer tests.test_vendor_keys -v`. Expected: all OK.
- [ ] **Step 5: Commit.** `git add -A tools/slicer.py tools/serve.py Liberator.html docker/setup.html tests/test_lan.py tests/test_access_pages.py && git commit -m "feat: LAN mode with an access token, for the container"`

### Task 4: Ship ankerctl's license and source link

**Files:**
- Modify: `tools/vendor_protocol.py` (add `notices` and a `notices` CLI command), `.gitignore` (`bundle/` is already ignored; check that it covers `bundle/notices`)
- Test: `tests/test_vendor_protocol.py` (add tests)

**Interfaces:**
- Produces:
  - `vendor_protocol.notices(snapshot: Path, out: Path, lock: dict) -> list[Path]`.
    - It runs `preserve.verify(snapshot, lock)` first.
    - It reads `LICENSE`, then `COPYING`, at the pinned SHA from the bundle, with the same clone options as `build`.
    - It writes `out/"ankerctl-LICENSE.txt"` and `out/"ankerctl-SOURCE.txt"`. The SOURCE file holds the repo URL, the full commit and the line `This copy of ankerctl is GPL-3.0. Its source is at the commit above.`
    - It returns both paths.
    - If neither license file exists, it raises `LocalError("The pinned ankerctl has no license file.")`.
    - `out` must not exist yet.
  - CLI: `python3 tools/vendor_protocol.py notices SNAPSHOT OUT`.
  - The image and CI (Tasks 5 and 6) use `bundle/notices`.

- [ ] **Step 1: Write the failing tests.** Use the existing fixture bundle and add a `LICENSE` file to it.
  - `test_notices_written`: both files exist. SOURCE holds the pinned SHA. LICENSE matches the fixture bytes.
  - `test_notices_need_license`: a fixture without `LICENSE` or `COPYING` raises `LocalError`.
  - `test_notices_refuse_existing_out`.
- [ ] **Step 2: Run them.** Run: `python3 -m unittest tests.test_vendor_protocol -v`. Expected: `AttributeError: ... notices`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them.** Run: `python3 -m unittest tests.test_vendor_protocol tests.test_local -v`. Expected: all OK.
- [ ] **Step 5: Commit.** `git commit -am "feat: export the bundled ankerctl license and source link"`

### Task 5: The server image and the Unraid template

**Files:**
- Create: `docker/Dockerfile.server`, `docker/Dockerfile.server.dockerignore`, `unraid/unanchored.xml`, `tests/test_container.py`

**Interfaces:**
- Consumes: Task 3's `serve.py --lan` and environment variables. Task 4's `bundle/notices`. Part 1's `bundle/ankerctl`, built with `python3 tools/vendor_protocol.py build SNAPSHOT bundle/ankerctl`.
- **`docker/Dockerfile.server`** (build context: the repo root; file: `docker/Dockerfile.server`):
  - `FROM python:3.12-slim@sha256:<digest>`. Resolve the current digest for both architectures with `docker buildx imagetools inspect python:3.12-slim`, or the registry API in CI, and write it in.
  - Install `mosquitto` and `ffmpeg` with `apt-get install --no-install-recommends`, then clear the lists.
  - `pip install --no-cache-dir -r requirements-workflow.txt`.
  - Copy into `/app`:
    - `tools/`, `docker/setup_server.py`, `docker/setup.html`, `docker/signin.html`, `Liberator.html`;
    - `sources.lock.json`, the requirements files, `LICENSE`;
    - `bundle/ankerctl` to `/app/bundle/ankerctl`;
    - `bundle/notices` to `/app/licenses`.
  - `RUN python tools/vendor_protocol.py verify bundle/ankerctl`. The build fails if the folder is missing or changed.
  - `ENV UNANCHORED_DATA=/data UNANCHORED_BUNDLED=1 UNANCHORED_PORT=4472 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1`
  - `VOLUME /data`, `USER 99:100`, `EXPOSE 4472`.
  - `HEALTHCHECK` runs `python -c` with `urllib.request`: `GET /health` on `127.0.0.1:$UNANCHORED_PORT` with that `Host`, expecting 200. Interval 30 s, timeout 5 s.
  - `CMD ["python", "tools/serve.py", "--lan"]`.
  - Nothing copies `data/`, `captures/`, `vendor/` or `.git`.
- **`docker/Dockerfile.server.dockerignore`**: ignore everything, then allow only the paths above. Exclude `**/__pycache__`.
- **`unraid/unanchored.xml`**:
  - Repository `ghcr.io/casavargas/unanchored:latest`; network `host`.
  - The Overview says `br0` is supported and gives the port to use.
  - `ExtraParams`: `--read-only --tmpfs /tmp --cap-drop=ALL --security-opt=no-new-privileges`.
  - Config entries:
    - `UNANCHORED_PORT`, default 4472;
    - path `/data` → `/mnt/user/appdata/unanchored`;
    - `UNANCHORED_HOSTS`, required. The description says to list the names and addresses you type in the browser, comma-separated.
    - `UNANCHORED_TOKEN`, `Mask="true"`, optional. The description says to leave it empty to generate one into `access-token` in appdata.
  - `WebUI` `http://[IP]:[PORT:4472]/`. `Support` and `Project` point at the GitHub repo. Category `Tools:`.

- [ ] **Step 1: Write the failing tests** in `tests/test_container.py`. These are static checks, since Docker is not needed:
  - `test_base_pinned_by_digest`: the `FROM` line matches `python:3.12-slim@sha256:[0-9a-f]{64}`.
  - `test_runs_non_root_lan`: there is a `USER 99:100` line, and `CMD` contains `"--lan"`.
  - `test_env_and_healthcheck`: `UNANCHORED_DATA=/data`, `UNANCHORED_BUNDLED=1` and a `HEALTHCHECK` line exist.
  - `test_never_copies_private_state`: no `COPY`/`ADD` source starts with `data`, `captures`, `vendor` or `.git`. The dockerignore's first rule is `**`, and it never re-allows those paths.
  - `test_verifies_protocol`: a `RUN` line runs `vendor_protocol.py verify`.
  - `test_template_parses`: `unraid/unanchored.xml` parses with `xml.etree`. Network is `host`. It has `Config` entries for `UNANCHORED_PORT`, `/data`, `UNANCHORED_HOSTS` and `UNANCHORED_TOKEN`, and the token has `Mask="true"`. `ExtraParams` contains `--read-only` and `--cap-drop=ALL`.
  - `test_template_port_matches`: the template's port default equals the Dockerfile's `UNANCHORED_PORT`.
- [ ] **Step 2: Run them.** Run: `python3 -m unittest tests.test_container -v`. Expected: failures, since the files are missing.
- [ ] **Step 3: Write** the three files.
- [ ] **Step 4: Run them.** Run: `python3 -m unittest tests.test_container -v`. Expected: all OK.
- [ ] **Step 5: Commit.** `git add docker/Dockerfile.server docker/Dockerfile.server.dockerignore unraid/unanchored.xml tests/test_container.py && git commit -m "feat: server image and Unraid template"`

### Task 6: Build, smoke-test and publish the image in CI

**Files:**
- Create: `.github/workflows/container.yml`
- Test: `tests/test_container.py` (add workflow checks)

**Interfaces:**
- Consumes: Tasks 4 and 5.
- **Triggers:** `pull_request` on changes to `tools/**`, `docker/**`, `unraid/**`, `requirements*.txt`, `Liberator.html` or the workflow itself; `push` of tags `v*`; `workflow_dispatch`.
- **Permissions:** `contents: read`. `packages: write` only in the publish job.
- **Every third-party action is pinned to a full commit SHA**, with the version in a comment.
- **Job `build`, on `ubuntu-24.04`:**
  1. Restore a cache keyed on `hashFiles('sources.lock.json')` for `data/ci-snapshot`. On a miss, run `python3 tools/preserve.py fetch data/ci-snapshot`. Always run `python3 tools/preserve.py verify data/ci-snapshot`.
  2. Run `python3 tools/vendor_protocol.py build data/ci-snapshot bundle/ankerctl` and `python3 tools/vendor_protocol.py notices data/ci-snapshot bundle/notices`.
  3. Run `python3 -m unittest discover -s tests`.
  4. Set up QEMU and Buildx, then build `linux/amd64,linux/arm64` with `-f docker/Dockerfile.server`. Load the amd64 image.
  5. Smoke test:
     - run the image with `--read-only --tmpfs /tmp --cap-drop=ALL`, a temp `/data` owned by 99:100, `UNANCHORED_HOSTS=localhost` and `-p 4472:4472`;
     - wait up to 20 s for the ready line in the logs;
     - check that `/health` with `Host: localhost:4472` returns 200 and `"protocol": true`;
     - check that `GET /` returns 303;
     - sign in with the token from `/data/access-token` and get 200;
     - check that the logs do not contain the token.
- **Job `publish`:** `needs: build`, only on `refs/tags/v*`. Log in to GHCR with `GITHUB_TOKEN`, then push both architectures as `:<version>` and `:latest`.

- [ ] **Step 1: Add failing tests** to `tests/test_container.py`:
  - `test_workflow_pins_actions`: every `uses:` line ends in `@<40 hex>`.
  - `test_workflow_publish_only_on_tags`: the job that logs in to `ghcr.io` has an `if:` containing `refs/tags/v`.
  - `test_workflow_smoke_checks`: the workflow text contains `/health`, `access-token` and `--read-only`.

  Use plain text and regex, with no YAML library.
- [ ] **Step 2: Run them.** Expected: they fail, since the file is missing.
- [ ] **Step 3: Write the workflow.** Resolve the action SHAs with `gh api repos/<owner>/<repo>/commits/<tag> --jq .sha`.
- [ ] **Step 4: Run** `python3 -m unittest tests.test_container -v`. Expected: all OK. The workflow first runs for real on the Part 2 pull request.
- [ ] **Step 5: Commit.** `git add .github/workflows/container.yml tests/test_container.py && git commit -m "ci: build, smoke-test and publish the server image"`

### Task 7: Text a container user will see

**Files:**
- Modify:
  - `docker/setup_server.py:248` (the `LAN_ERROR` wording, taken as a parameter by `run_action`);
  - `tools/slicer.py:318` ("Check Docker Desktop, OpenSSL, …");
  - `tools/slicer.py:622,633` and `Liberator.html:1453` (the `data/profiles/mine` and `data/exports` folder names);
  - `Liberator.html:2212,2219` (the broker notes that name Docker Desktop);
  - `docker/setup.html:1040` (the `http://127.0.0.1:4471` hint);
  - `docs/telemetry.md:153-154` (the managed broker needs Docker Desktop).
- Test: `tests/test_slicer.py` and `tests/test_setup.py` (add tests)

**Interfaces:**
- `setup_server.run_action(registry, op, body, hint, lan_error=LAN_ERROR)`. The core passes `{"error": "LAN unavailable. Check this computer's network and the printer's address."}`. The container wizard on port 4471 keeps its Docker Desktop text.
- The broker-start failure at `slicer.py:318` uses `server.broker.runner.hint` when a runner exists. Otherwise it says `"Check the broker logs, the saved M5 and port 8789."`
- Folder answers become `"your Unanchored data folder (profiles/mine)"` and `"your Unanchored data folder (exports)"`. The `Liberator.html` text matches.
- Broker notes become `"Starting the local broker…"` and `"Start the broker. Unanchored prepares private certificates automatically."`
- `setup.html:1040` becomes `result.error || "Open this page from the address Unanchored printed when it started."`

- [ ] **Step 1: Write failing tests:**
  - `test_core_lan_error_wording`: a registry raising `OSError` through `run_action(..., lan_error=X)` returns `X`.
  - `test_no_docker_desktop_in_core_text`: `"Docker Desktop"` does not appear in `tools/slicer.py` or `Liberator.html`. It stays allowed in `docker/setup_server.py` and `tools/broker.py`'s `DockerRunner`.
- [ ] **Step 2: Run them.** Run: `python3 -m unittest tests.test_slicer tests.test_setup -v`. Expected: the two new tests fail.
- [ ] **Step 3: Make the changes.**
- [ ] **Step 4: Run them, plus** `node --test tests/gcode.test.cjs`. Expected: all OK.
- [ ] **Step 5: Commit.** `git commit -am "fix: text that assumed Docker Desktop or a git checkout"`

### Task 8: Docs, safety rules and plan

**Files:**
- Create: `docs/unraid.md`
- Modify: `docs/safety.md` ("Where the server listens"), `README.md` (a "Run on Unraid" line in the install section and a row in "What works today"), `PLAN.md` (tick Part 2's build items, list the hardware check)

**Interfaces:**
- **`docs/unraid.md`** covers:
  - installing from the template, or with a `docker run` line that matches the template's `ExtraParams`;
  - `UNANCHORED_HOSTS`, and the 403 text that points at it;
  - where the token lives and how to change it;
  - sign-in and sign-out;
  - importing `default.json`, made with the desktop app or ankerctl. There is no vendor sign-in in the container, and the docs say why.
  - pointing a slicer's OctoPrint upload host at `http://<host>:4472` with the API key;
  - HTTPS through SWAG or Nginx Proxy Manager. The proxy must pass the `Host` header, and the proxy's name must be added to `UNANCHORED_HOSTS`. The rate limit then counts every client as the proxy's address.
  - `host` versus `br0` networking, and the printer relay on port 8789;
  - what is untested: no real printer yet, and no Unraid run yet.
- **`docs/safety.md`** "Where the server listens": replace the Part 2 placeholder with the LAN rules from Global Constraints, one line each. It also says that the core is still loopback-only everywhere else.
- **`PLAN.md`:** Part 2's code items ticked, plus one open item: "Hardware check: LAN session and camera on a real M5 from the container on Unraid."

- [ ] **Step 1: Write the docs.**
- [ ] **Step 2: Check links.** Run the relative-link and anchor check used in Parts 1 and 2. Expected: `bad 0`.
- [ ] **Step 3: Run the whole suite.** Run: `python3 -m unittest discover -s tests -v && node --test tests/gcode.test.cjs`. Expected: all OK.
- [ ] **Step 4: Commit.** `git add docs/unraid.md docs/safety.md README.md PLAN.md && git commit -m "docs: Unraid container and LAN mode"`

---

**After the pull request merges:**
- The owner tags `v0.1.0`, which publishes the image.
- The owner runs the hardware check: install the template on Unraid, import keys, and run a LAN session and the camera on the M5.

Submitting to Community Applications waits for that check.
