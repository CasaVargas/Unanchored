# Native Apps, Part 1: Core Changes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Python core run from any data folder, on any OS, as one process with no git, Docker or venv, so the Unraid container (Part 2) and the desktop apps (Parts 3 to 5) can package it unchanged.

**Architecture:** A new `tools/paths.py` decides every location. Tool modules keep their module-level constants, but compute them from `paths` at import, and `tools/serve.py` sets `UNANCHORED_DATA` before importing them. `tools/slicer.py` becomes importable (`build()` and `run()`), gains the setup and vendor-key routes, and stops requiring Cura. The pinned ankerctl can load from a checksummed folder made at build time. The local broker runs a `mosquitto` child process when one is available, with certificates made in Python.

**Tech Stack:** Python 3.10+ standard library, `unittest`. One new pinned dependency: `cryptography` (broker certificates only).

**Spec:** `docs/superpowers/specs/2026-12-14-native-apps-design.md` (section 1, "Vendor keys", and the Mosquitto and FFmpeg lines). Later plans cover the container and LAN mode (Part 2), the macOS app (Part 3), Windows and Linux (Part 4), and release automation (Part 5).

## Global Constraints

- Run tests with any Python 3.10 or newer: `python3 -m unittest discover -s tests -v`. The Mac's system `python3` is 3.9 and fails at import, so use Homebrew's `python3.14` there.
- The test suite stays standard-library only. A test that needs `cryptography` or a real `mosquitto` uses `unittest.skipUnless`.
- Servers bind to `127.0.0.1` only. This plan adds no LAN binding. Part 2 adds `--lan`.
- `safety.py` and `transport.py` remain the only path to a printer. This plan changes no command rules.
- Never auto-retry a print action. Never auto-restart a crashed child process.
- Raw device IDs, keys, serials, passwords and profiles stay out of logs, output, reports and git.
- Developer mode (no `UNANCHORED_DATA`) behaves exactly as today on a Mac, including file locations.
- Docs use plain, short sentences and say what is untested. Change `docs/` in the same task as the behaviour it describes.
- Commit messages are conventional (`feat:`, `fix:`, `docs:`) and end with the session's attribution lines.

## Review Focus

1. **Paths with spaces or non-ASCII characters** (`Application Support`, Windows user names): the broker config, child process arguments and the profile writer must work. Pinned in Task 7.
2. **The port is already taken** (a second copy, or 4472 in use): `serve` must exit non-zero with one clear line and never print the ready line. Pinned in Task 5.
3. **A tampered or partial vendored protocol folder**: the core must refuse to load it, never fall back silently to the git path. Pinned in Task 3.
4. **An existing vendor profile when the user logs in or imports again**: the old keys must survive as a backup, and replacing needs an explicit `replace`. A reset printer's keys can't be fetched again, so losing them is unrecoverable. Pinned in Task 8.
5. **The core exits while Mosquitto runs, or Mosquitto is missing in a bundled build**: no orphaned broker after a clean shutdown, and a clear message instead of a Docker error. Pinned in Task 7.

---

### Task 1: The paths module

**Files:**
- Create: `tools/paths.py`
- Test: `tests/test_paths.py`

**Interfaces:**
- Produces, all in `tools/paths.py`:
  - `data_dir() -> Path`: `UNANCHORED_DATA` if set (made absolute), else `ROOT / "data"`. Read on every call.
  - `bundled() -> bool`: `os.environ.get("UNANCHORED_BUNDLED") == "1"`.
  - `ankerctl_profile() -> Path`: `data_dir() / "ankerctl/default.json"` when `UNANCHORED_DATA` is set. Otherwise `platformdirs.PlatformDirs("ankerctl").user_config_path / "default.json"`, which matches ankerctl's own `configmgr()`. If `platformdirs` can't be imported, use `Path.home() / "Library/Application Support/ankerctl/default.json"`.
  - `broker_home() -> Path`: `data_dir() / "mqtt"` when `UNANCHORED_DATA` is set. Otherwise `Path.home() / "Library/Application Support/Liberator/mqtt"` on macOS, and `PlatformDirs("Liberator").user_data_path / "mqtt"` elsewhere.
  - `tool(name: str) -> Path | None`: first `Path(os.environ["UNANCHORED_BIN"]) / name` (with `.exe` added on Windows) if that file exists, then `shutil.which(name)`. Returns `None` if neither is found.
  - `cura() -> Path | None`: `UNANCHORED_CURA` if set, else `/Applications/UltiMaker Cura.app/Contents/Resources`. Returns the folder only if it holds `CuraEngine` and `share/cura/resources/definitions/ankermake_m5.def.json`.

- [ ] **Step 1: Write the failing tests** in `tests/test_paths.py`. Use `unittest.mock.patch.dict(os.environ, ..., clear=False)` and temporary folders.
  - `test_data_dir_default`: with `UNANCHORED_DATA` unset, `paths.data_dir() == paths.ROOT / "data"`.
  - `test_data_dir_env`: with `UNANCHORED_DATA="rel/dir"`, the result is absolute and ends with `rel/dir`.
  - `test_profile_follows_data`: with `UNANCHORED_DATA=tmp`, `ankerctl_profile() == Path(tmp) / "ankerctl/default.json"`.
  - `test_profile_mac_default`: patch `sys.platform` to `"darwin"` and unset the env. The result equals `Path.home() / "Library/Application Support/ankerctl/default.json"`.
  - `test_broker_home_follows_data`: equals `Path(tmp) / "mqtt"`.
  - `test_tool_prefers_bundle`: create an executable `tmp/bin/ffmpeg`, set `UNANCHORED_BIN=tmp/bin`. Assert `tool("ffmpeg") == tmp/bin/ffmpeg`.
  - `test_tool_missing`: `tool("definitely-not-a-tool-xyz") is None`.
  - `test_cura_requires_engine_and_definition`: with `UNANCHORED_CURA` pointing at a folder holding only `CuraEngine`, the result is `None`. Add the definition file and the result is the folder.
  - `test_bundled_flag`: `"1"` gives True, unset gives False.

- [ ] **Step 2: Run them and confirm they fail.** Run: `python3 -m unittest tests.test_paths -v`. Expected: `ModuleNotFoundError: No module named 'tools.paths'`.

- [ ] **Step 3: Implement `tools/paths.py`** with the six functions above and `ROOT = Path(__file__).resolve().parents[1]`. Add a docstring: "Every file location Unanchored uses. No network, no printer."

- [ ] **Step 4: Run them and confirm they pass.** Run: `python3 -m unittest tests.test_paths -v`. Expected: 9 tests OK.

- [ ] **Step 5: Commit.** `git add tools/paths.py tests/test_paths.py && git commit -m "feat: one module for every file location"`

---

### Task 2: Move app state, tools and the session launcher onto `paths`

**Files:**
- Modify: `tools/console.py:34`, `tools/control.py:20`, `tools/homeassistant.py:35`, `tools/macros.py:18`, `tools/plan.py:23`, `tools/history.py:35`, `tools/live.py:17-18,56`, `tools/settings.py:26`, `tools/profile_edit.py:34-36`, `tools/spools.py:25-26`, `tools/notify.py:30`, `tools/timelapse.py:28,136,139,155`, `tools/uploads.py:25-26`, `tools/broker.py:16`, `tools/dashboard.py:119`, `tools/telemetry.py:190`, `tools/local.py:169`, `tools/profiles.py:237-239`, `tools/printer_link.py:16-30,48-51`
- Test: `tests/test_paths.py` (add a class)

**Interfaces:**
- Consumes: Task 1's `paths.*`.
- Produces: each module constant below is computed once at import from `paths`. The names are unchanged, so existing tests that patch them keep working.

| Module.constant | New value |
|---|---|
| `console.REPORTS` | `paths.data_dir() / "reports"` |
| `control.PRESETS` | `paths.data_dir() / "heat-presets.json"` |
| `homeassistant.STORE` | `… / "homeassistant.json"` |
| `macros.STORE` | `… / "macros.json"` |
| `plan.STORE` | `… / "plan.json"` |
| `history.STORE` | `… / "history.jsonl"` |
| `live.PROFILE` | `paths.ankerctl_profile()` |
| `live.BROKER` | `paths.data_dir() / "broker.json"` |
| `settings.LOG` | `… / "settings-log.jsonl"` |
| `profile_edit.MINE`, `BACKUPS`, `EXPORTS` | `… / "profiles/mine"`, `… / "profile-backups"`, `… / "exports"` |
| `spools.STORE`, `LOG` | `… / "spools.json"`, `… / "spool-log.jsonl"` |
| `notify.STORE` | `… / "notify.json"` |
| `timelapse.FOLDER` | `… / "timelapse"` |
| `uploads.FOLDER`, `KEY` | `… / "uploads"`, `… / "upload-key"` |
| `broker.HOME` | `paths.broker_home()` |

- Also:
  - The `--config` defaults in `dashboard.py`, `telemetry.py` and `local.py` become `paths.ankerctl_profile()`.
  - `profiles.sources()` takes `data=None`, defaulting to `paths.data_dir()`. It globs `data / "*/exports/*.tar"` and offers `data / "profiles"`.
  - `live.video` and `timelapse` call `paths.tool("ffmpeg")` instead of `shutil.which("ffmpeg")`.
  - `printer_link.registry()` uses `paths.data_dir() / "printer-setup"` and skips the Docker seeding when `paths.bundled()`.
  - `printer_link.run_session` keeps preferring `ROOT / "data/lan/bin/python"`. When that is missing and `paths.bundled()` is true, it uses `Path(sys.executable)`. Otherwise it raises the existing error.
  - `live.profile`'s missing-profile message becomes `"Sign in once on the setup page (Camera keys), or run Setup-Camera.command."`

- [ ] **Step 1: Write the failing test.** Add `class Relocated(unittest.TestCase)` to `tests/test_paths.py`.
  - `test_state_follows_data_dir`: run a child `sys.executable -c` script with `env=dict(os.environ, UNANCHORED_DATA=tmp)` and `cwd=paths.ROOT`. The script imports every module in the table and prints a JSON map of `"module.CONST": str(value)`. Assert every value starts with `tmp`.
  - `test_session_uses_own_python_when_bundled`: patch `printer_link.ROOT` to an empty temp folder, set `UNANCHORED_BUNDLED=1`, and patch `subprocess.run` to capture `cmd`. Calling `run_session` with a fake registry row gives `cmd[0] == Path(sys.executable)`.
  - `test_session_refuses_without_venv_in_dev`: the same setup without the env var raises `ValueError` containing `"docs/local.md"`.

- [ ] **Step 2: Run it and confirm it fails.** Run: `python3 -m unittest tests.test_paths.Relocated -v`. Expected: FAIL. The values point at the repo's `data/`.

- [ ] **Step 3: Make the changes** listed in the table and under "Also". Keep every error message that names a `data/...` file unchanged.

- [ ] **Step 4: Run the new tests and the whole suite.** Run: `python3 -m unittest discover -s tests -v`. Expected: all OK, 1 skipped (`test_slicer.test_m5_cube`). If `test_printer_link.test_explicit_start_only` fails with 409 instead of 400, rerun it once. That failure is a known intermittent.

- [ ] **Step 5: Commit.** `git commit -am "feat: put app state, the profile and tools under paths"`

---

### Task 3: Vendored protocol with a checksum manifest

**Files:**
- Create: `tools/vendor_protocol.py`
- Modify: `tools/local.py:24-41`, `.gitignore`, `docs/preservation.md` (a short "Vendored copy for apps" section)
- Test: `tests/test_vendor_protocol.py`

**Interfaces:**
- Consumes: `preserve.verify(root, lock)` and `preserve.digest(path)` (existing), and `local.REPO`.
- Produces:
  - `vendor_protocol.FILES = ("cli", "libflagship", "ssl/ankermake-mqtt.crt")`
  - `vendor_protocol.MANIFEST = "MANIFEST.sha256"`. The first line is `# commit <40-hex sha>`. Each later line is `<sha256>  <posix relative path>`, sorted by path. It covers every file under the folder except the manifest itself.
  - `vendor_protocol.build(snapshot: Path, out: Path, lock: dict) -> None`: runs `preserve.verify(snapshot, lock)`, clones `snapshot/repos/<REPO>.bundle` with the same `git -c protocol.allow=never -c protocol.file.allow=always` options `local.protocol()` uses, checks out `FILES` at `lock["sources"][REPO]`, copies them to `out`, and writes the manifest last. Refuses if `out` exists.
  - `vendor_protocol.verify(folder: Path, sha: str) -> None`: raises `local.LocalError` when the manifest is missing, its commit isn't `sha`, any listed file's digest differs, or any file is present but not listed.
  - `vendor_protocol.location() -> Path`: `UNANCHORED_PROTOCOL` if set, else `ROOT / "bundle/ankerctl"`.
  - The CLI: `python3 tools/vendor_protocol.py build [--snapshot data/snapshot] [--out bundle/ankerctl]`.
  - `local.protocol()`: if `vendor_protocol.location()` exists, verify it against `sources.lock.json`'s SHA, put it on `sys.path`, import `pppp` and `ppppapi`, and yield them as today. If verification fails, raise `LocalError` with no git fallback. If the folder is absent, use today's git-bundle path unchanged.

- [ ] **Step 1: Write the failing tests** in `tests/test_vendor_protocol.py`. Make a temporary git repo with `cli/__init__.py`, `libflagship/__init__.py`, `libflagship/pppp.py` (defining `X = 1`), `libflagship/ppppapi.py` and `ssl/ankermake-mqtt.crt`. Bundle it into a fake sealed snapshot, and patch `preserve.verify` to a no-op so no real lock is needed.
  - `test_build_writes_manifest_last_and_complete`: after `build`, the manifest's first line is `# commit <sha>`. It lists exactly the 5 files, and `verify(out, sha)` passes.
  - `test_build_refuses_existing_out`: a second `build` to the same `out` raises.
  - `test_verify_rejects_changed_byte`: append one byte to `libflagship/pppp.py`, and `verify` raises `LocalError`.
  - `test_verify_rejects_extra_file`: add `libflagship/extra.py`, and `verify` raises `LocalError`.
  - `test_verify_rejects_wrong_commit`: `verify(out, "0" * 40)` raises `LocalError`.
  - `test_protocol_loads_vendored`: with `UNANCHORED_PROTOCOL=out` and `sources.lock.json`'s SHA patched to the repo SHA, entering `local.protocol()` yields modules where `pppp.X == 1`. It never calls `subprocess.run`, which is patched to fail.
  - `test_protocol_refuses_tampered_vendored`: after a changed byte, entering `local.protocol()` raises `LocalError` and never calls `subprocess.run`.

- [ ] **Step 2: Run them and confirm they fail.** Run: `python3 -m unittest tests.test_vendor_protocol -v`. Expected: `ModuleNotFoundError: No module named 'tools.vendor_protocol'`.

- [ ] **Step 3: Implement** `tools/vendor_protocol.py` and the `local.protocol()` branch as specified. Add `bundle/` to `.gitignore`. Document the build command in `docs/preservation.md`: it builds from a sealed snapshot only, and the folder is never committed.

- [ ] **Step 4: Run them and confirm they pass.** Run: `python3 -m unittest tests.test_vendor_protocol tests.test_local -v`. Expected: all OK.

- [ ] **Step 5: Commit.** `git add -A tools/vendor_protocol.py tools/local.py tests/test_vendor_protocol.py .gitignore docs/preservation.md && git commit -m "feat: load the pinned protocol from a checksummed folder"`

---

### Task 4: Make `slicer.py` importable, with health, setup routes and optional Cura

**Files:**
- Modify: `tools/slicer.py:27-30,98-100,600-662`, `docker/setup_server.py:289-311`, `tools/broker.py` (`Manager.close`)
- Test: `tests/test_slicer.py` (add classes)

**Interfaces:**
- Consumes: `paths.cura()`, `printer_link.registry()`, and the `setup_server` names `Registry`, `NoReply` and `SetupError`.
- Produces:
  - `slicer.build(bind: str = "127.0.0.1", port: int = 4472) -> ThreadingHTTPServer`. It does everything the old `__main__` did before the `ExitStack`: the registry, job, camera, feed, notifier, timelapse, ledger, plan, tracker and bridge. It does not start the broker or load the protocol. It sets `server.allow_vendor_login = True`, which Part 2 turns off in LAN mode.
  - `slicer.run(server, open_browser: bool = False, ready=None) -> None`. It opens the `ExitStack`, loads the protocol, makes `server.broker = broker.Manager()` and does the existing broker auto-start. Then it calls `ready(server.server_port)` if given, opens the browser if asked, and runs `serve_forever()`. In a `finally` it calls `server.broker.close()` and `server.bridge.stop()` if it exists.
  - `broker.Manager.close() -> None` (new here): stops and closes the relay if one is running. Task 7 extends it to stop a native Mosquitto.
  - `__main__` becomes `run(build(), open_browser=True, ready=lambda p: print("Unanchored at", f"http://127.0.0.1:{p}/", flush=True))`. It no longer exits when Cura is missing.
  - The module constants `ENGINE` and `DEFS` are replaced by `cura_paths() -> tuple[Path, Path] | None`, which returns `(engine, definitions)` from `paths.cura()`. When it returns `None`, the slice route answers `503` with `"Install UltiMaker Cura to slice here. Slicing is tested on macOS only."`
  - New routes on `Handler`, all after the existing `valid()` Host check:
    - `GET /health` returns `200 {"ok": true}`. No other headers are required.
    - `GET /setup` returns `docker/setup.html`. `GET /preview` returns `Liberator.html`, so the setup page's existing link works.
    - `GET /api/printers` with `X-Liberator: setup` returns `{"printers": registry.listing()}`.
    - `POST /api/check|save|recheck|forget` require `Origin == "http://" + Host`, `X-Liberator: setup`, a JSON content type and a body of 1 to 2048 bytes. Each answers through `setup_server.run_action`.
  - `setup_server.run_action(registry, op: str, body: dict, no_reply_hint: str) -> tuple[int, dict]` takes the error mapping now inside `do_POST` (`NoReply`, `SetupError`, `ValueError`/`RecursionError`, `OSError`, `sqlite3.Error`). The container server passes today's Docker hint. The core passes `"Check the IP and that this computer is on the printer's network."`

- [ ] **Step 1: Write the failing tests** in `tests/test_slicer.py`. Start `build(port=0)` with `serve_forever` in a thread and `setup.Registry` pointed at a temp folder. Don't call `run`.
  - `test_health`: `GET /health` with `Host: 127.0.0.1:<port>` returns 200 and `{"ok": true}`.
  - `test_health_wrong_host_refused`: `Host: evil.example` returns 403.
  - `test_setup_page_served`: `GET /setup` returns 200 and the body contains `<html`.
  - `test_setup_post_needs_headers`: `POST /api/save` without `X-Liberator` returns 403.
  - `test_setup_forget_unknown_ok_shape`: a valid-header `POST /api/forget` with `{"id": 999}` returns a JSON answer from `run_action` (status 200 or 400, never 500).
  - `test_slice_without_cura_is_503`: with `slicer.cura_paths` patched to return `None`, a valid slice request returns 503 and the body contains `"Install UltiMaker Cura"`.

- [ ] **Step 2: Run them and confirm they fail.** Run: `python3 -m unittest tests.test_slicer -v`. Expected: `AttributeError: module 'tools.slicer' has no attribute 'build'`.

- [ ] **Step 3: Implement** `build`, `run`, `cura_paths`, the routes and `setup_server.run_action`. Make the container's `do_POST` call `run_action` with its old hint, so its behaviour is unchanged.

- [ ] **Step 4: Run them, plus the setup tests, and confirm they pass.** Run: `python3 -m unittest tests.test_slicer tests.test_setup tests.test_print_page -v`. Expected: all OK, `test_m5_cube` skipped without Cura.

- [ ] **Step 5: Commit.** `git commit -am "feat: importable app server with health, setup routes and optional Cura"`

---

### Task 5: The `serve` entry point

**Files:**
- Create: `tools/serve.py`
- Modify: `README.md` (Quick start: one line for developers, `python3 tools/serve.py`)
- Test: `tests/test_serve.py`

**Interfaces:**
- Consumes: `slicer.build` and `slicer.run` (Task 4).
- Produces: `tools/serve.py` with `main(argv: list[str] | None = None) -> int`.
  - It parses `--data DIR`, `--bind` (default `127.0.0.1`; any other value exits 2 with `"Only 127.0.0.1 is allowed."`, which Part 2 relaxes), `--port N` (default `4472`; `0` picks a free port) and `--open` (opens the browser).
  - It sets `os.environ["UNANCHORED_DATA"]` from `--data` before its first `from tools import slicer`. That import must stay inside `main()`.
  - On a bind failure (`OSError`) it prints `Port <N> is in use. Is Unanchored already running?` to stderr and returns 1.
  - When listening, it prints exactly one stdout line, `{"ready": true, "port": <actual port>}`, flushed.
  - SIGTERM and SIGINT lead to `server.shutdown()`, so `run()`'s `finally` runs. Return 0.

- [ ] **Step 1: Write the failing tests** in `tests/test_serve.py`. Use a child process: `[sys.executable, "tools/serve.py", "--data", tmp, "--port", "0"]` with `cwd=ROOT` and stdout piped.
  - `test_ready_line_then_health`: the first stdout line parses as JSON with `ready` true and `port` above 0. `GET /health` on that port returns 200. After `terminate()`, the process exits within 10 seconds with code 0.
  - `test_data_dir_used`: after a `GET /health`, the `tmp/printer-setup` folder exists.
  - `test_port_in_use`: hold a socket bound to `127.0.0.1:<p>`, then run `serve --port <p>`. The exit code is 1, stdout has no `"ready"`, and stderr contains `"in use"`.
  - `test_lan_bind_refused`: `--bind 0.0.0.0` exits 2.

- [ ] **Step 2: Run them and confirm they fail.** Run: `python3 -m unittest tests.test_serve -v`. Expected: the child process fails because `tools/serve.py` does not exist.

- [ ] **Step 3: Implement** `tools/serve.py` as specified, with the docstring: "Run the whole app on loopback from one process. Used by the desktop app and the container."

- [ ] **Step 4: Run them and confirm they pass.** Run: `python3 -m unittest tests.test_serve -v`. Expected: 4 OK.

- [ ] **Step 5: Commit.** `git add tools/serve.py tests/test_serve.py README.md && git commit -m "feat: one-process serve entry point with a ready line"`

---

### Task 6: Broker certificates in Python

**Files:**
- Modify: `tools/broker.py:39-96`, `requirements-telemetry.txt`
- Test: `tests/test_broker.py` (add a class)

**Interfaces:**
- Produces: `broker.make_certs(base: Path, domain: str) -> None`. It writes the same files the `openssl` calls wrote, with the same parameters:
  - `ca.key` and `server/ca.pem`: RSA 3072, self-signed, `CN=Liberator MQTT CA`, critical `basicConstraints CA:TRUE`, 3650 days.
  - `server/broker.key` and `server/broker.pem`: RSA 2048, `CN=<domain>`, SAN `DNS:<domain>` and `IP:127.0.0.1`, EKU `serverAuth`, critical `basicConstraints CA:FALSE`, 825 days, signed by the CA.
  - `app.key` and `app.pem`: RSA 2048, `CN=liberator`, EKU `clientAuth`, otherwise like the broker certificate.
  - Keys are written unencrypted in PEM, mode `0600`.
  - `provision()` calls `make_certs` in place of its `openssl()` helper. Everything else in `provision()` stays.
- Pin `cryptography` with `==` at the newest release on PyPI when you implement this (check with `python3 -m pip index versions cryptography`), in `requirements-telemetry.txt`.

- [ ] **Step 1: Write the failing tests** in `class Certs(unittest.TestCase)`, decorated `@unittest.skipUnless(importlib.util.find_spec("cryptography"), "needs cryptography")`.
  - `test_chain_and_extensions`: after `make_certs(tmp, "make-mqtt.ankermake.com")`, the broker certificate's issuer equals the CA subject. Its SAN holds the domain and `127.0.0.1`, its EKU is serverAuth, and the app certificate's EKU is clientAuth.
  - `test_tls_handshake_with_client_cert`: a loopback `ssl` server uses `broker.pem/.key` and requires client certs signed by `ca.pem`. A client using `app.pem/.key` and trusting `ca.pem` completes a handshake to `127.0.0.1`.
  - `test_key_permissions`: on POSIX, every `.key` file has mode `0o600`.

- [ ] **Step 2: Run them and confirm they fail.** Run: `python3 -m unittest tests.test_broker.Certs -v`. Expected: `AttributeError: ... make_certs` (or skipped if `cryptography` isn't installed: install it into the dev venv first).

- [ ] **Step 3: Implement** `make_certs` with `cryptography.x509` and wire it into `provision()`. Pin the version.

- [ ] **Step 4: Run them, plus the existing broker tests, and confirm they pass.** Run: `python3 -m unittest tests.test_broker -v`. Expected: all OK.

- [ ] **Step 5: Commit.** `git commit -am "feat: make broker certificates in Python, no openssl CLI"`

---

### Task 7: Run Mosquitto as a child process

**Files:**
- Modify: `tools/broker.py:66-107,145-215`, `docs/local.md` (broker section: native Mosquitto first, Docker as the developer fallback)
- Test: `tests/test_broker.py` (add a class)

**Interfaces:**
- Consumes: `paths.tool("mosquitto")`, `paths.bundled()`, `paths.broker_home()`.
- Produces:
  - `broker.mosquitto_conf(config_dir: str, app_listener: str, printer_listener: str) -> str`. This is today's config text with `/config` replaced by `config_dir`, `listener 8883` by `listener <app_listener>`, and `listener 8789` by `listener <printer_listener>`. `provision()` keeps writing `server/mosquitto.conf` with `("/config", "8883", "8789")` for Docker.
  - `class DockerRunner` with `start()`, `stop()`, `restart()` (today's `compose("up","-d")`, `compose("stop")` and `compose("restart")`) and `hint = "Check Docker Desktop and broker logs."`
  - `class NativeRunner(binary: Path, home: Path)`:
    - `start()` writes `home/"server/native.conf"` from `mosquitto_conf(str(home / "server"), "8883 127.0.0.1", "18789 127.0.0.1")` and starts `[binary, "-c", conf]` with `subprocess.Popen`, stdout and stderr to `home/"broker.log"`. It does nothing if already running.
    - `stop()` terminates, waits 5 seconds, then kills.
    - `restart()` is `stop()` then `start()`.
    - `hint = "Check broker.log in the broker folder."`
  - `broker.runner() -> DockerRunner | NativeRunner`: `NativeRunner` if `paths.tool("mosquitto")` is found. Otherwise `DockerRunner` in developer mode. When `paths.bundled()`, it raises `ValueError("This build is missing its broker. Reinstall Unanchored.")`.
  - `Manager.__init__` sets `self.runner = None`, created lazily on first `action`. `Manager.action` calls `self.runner.start()`, `.stop()` and `.restart()` where it called `compose(...)`, and its handshake error becomes `"MQTT handshake failed. " + self.runner.hint`.
  - `Manager.close()` (from Task 4) also calls `runner.stop()` when the runner is native. It never touches Docker.

- [ ] **Step 1: Write the failing tests** in `class Native(unittest.TestCase)`. Use a fake broker: an executable Python script, written to a temp folder whose name contains a space (`"Application Support"`). It records its argv to a file and then sleeps.
  - `test_conf_native_listeners_loopback`: `mosquitto_conf("/x y", "8883 127.0.0.1", "18789 127.0.0.1")` contains `listener 8883 127.0.0.1`, `listener 18789 127.0.0.1` and `certfile /x y/broker.pem`, and has no `/config`.
  - `test_runner_prefers_native`: with `UNANCHORED_BIN` pointing at the fake script named `mosquitto`, `runner()` returns a `NativeRunner`.
  - `test_bundled_without_mosquitto_message`: with `UNANCHORED_BUNDLED=1` and `paths.tool` patched to return `None`, `runner()` raises `ValueError` containing `"Reinstall Unanchored"`.
  - `test_native_start_stop_no_orphan`: `NativeRunner(fake, home).start()` runs the fake, whose recorded argv is `["-c", str(home/"server/native.conf")]` with the space intact. After `Manager.close()`, the process has exited (`poll()` is not None).
  - `test_close_ignores_docker`: with a `DockerRunner` whose `compose` is patched to fail, `Manager.close()` doesn't raise and doesn't call `compose`.
  - `@skipUnless(shutil.which("mosquitto"))` `test_real_mosquitto_handshake`: provision into a temp home with a space in its path, start a real `mosquitto` with `NativeRunner`, and `check_tls(options)` returns True within 5 seconds. Then stop it.

- [ ] **Step 2: Run them and confirm they fail.** Run: `python3 -m unittest tests.test_broker.Native -v`. Expected: `AttributeError: ... mosquitto_conf`.

- [ ] **Step 3: Implement** the runners, `runner()`, `mosquitto_conf`, and the `Manager` changes. Update `docs/local.md`: the native Mosquitto path, the log location, and the fact that the relay rule (only the saved printer's address on port 8789) is unchanged.

- [ ] **Step 4: Run them, plus the broker tests, and confirm they pass.** Run: `python3 -m unittest tests.test_broker -v`. Expected: all OK. The real-Mosquitto test skips if `mosquitto` isn't installed. Run it once on the Mac after `brew install mosquitto`.

- [ ] **Step 5: Commit.** `git commit -am "feat: run Mosquitto as a child process, Docker as developer fallback"`

---

### Task 8: Vendor keys, from login and import

**Files:**
- Create: `tools/vendor_keys.py`
- Modify: `tools/slicer.py` (three routes), `docker/setup.html` (a "Camera keys" section), `docs/local.md` (sign-in section), `docs/firmware-and-wifi.md` (link from "Do not factory reset" to the backup behaviour)
- Test: `tests/test_vendor_keys.py`

**Interfaces:**
- Consumes: `paths.ankerctl_profile()`, `server.modules` (non-None only inside `run()`'s protocol context), and `server.allow_vendor_login`.
- Produces, all in `tools/vendor_keys.py`:
  - `validate(data: dict) -> int`: requires `account` (a dict with string `user_id` and `region` in `{"us","eu"}`) and a non-empty `printers` list. Each printer needs string `sn`, `model`, `mqtt_key` and `p2p_key`, plus `p2p_duid` or `p2p_did`. Returns the printer count, or raises `ValueError("This is not an ankerctl profile.")`.
  - `save(data: dict, path: Path, replace: bool) -> Path | None`: calls `validate`. If `path` exists and `replace` is false, it raises `ValueError("A profile already exists. Replace it?")`. If it exists and `replace` is true, it first copies it to `path.with_name(f"default.{UTC %Y%m%dT%H%M%SZ}.bak")` with mode `0600` and returns that backup path. It writes atomically (temp file in the same folder, `os.replace`), with the file at `0600` and the folder at `0700`. Returns `None` when there was nothing to back up.
  - `login(email: str, password: str, region: str, captcha_id: str = "", captcha_answer: str = "", path: Path | None = None, replace: bool = False) -> dict`. It imports `cli.config` and `libflagship.httpapi` lazily, so they must already be on `sys.path`.
    - Back up first with the `save` rules. Without `replace` and with an existing profile, raise the same error before any network call.
    - Call `cli.config.fetch_config_by_login(email, password, region, False, captcha_id or None, captcha_answer or None)`.
    - On `APIError` whose `err.json["data"]` has `captcha_id`, return `{"captcha": {"id": ..., "image": data["item"]}}`.
    - Otherwise make `mgr = cli.config.AnkerConfigManager(types.SimpleNamespace(user_config_path=path.parent), classes=(cli.config.Config, cli.config.Account, cli.config.Printer))` and call `cli.config.import_config_from_server(mgr, login, False)`.
    - Return `{"saved": True, "printers": validate(json.loads(path.read_text())), "backup": <name or None>}`.
    - Never log or return the password, token or keys. Wrap other errors as `ValueError("Sign-in failed. Check your email, password and region.")`.
- Routes in `slicer.Handler`, all with the setup header checks from Task 4:
  - `GET /api/vendor/status` returns `{"available": true, "login": server.allow_vendor_login, "exists": paths.ankerctl_profile().is_file()}`.
  - `POST /api/vendor/login` with `{email, password, region, captcha_id?, captcha_answer?, replace?}` and a body up to 2048 bytes. Returns 403 if `not server.allow_vendor_login`, and 503 `"Install the workflow dependencies first."` if `server.modules is None`.
  - `POST /api/vendor/import` with `{profile: {...}, replace?}` and a body up to 65536 bytes.
- `setup.html` gets a "Camera keys" section that stays hidden unless `GET /api/vendor/status` returns `available` (the container's setup server answers 404). The section holds:
  - the existing one-time-login warning text
  - a region select (US, EU), email and password fields, and a Sign in button, hidden when `login` is false
  - a captcha image and an answer field, shown when the server returns `captcha`
  - an "Import default.json" file picker
  - a confirm step when `exists` is true: "Replace your saved keys? The old file is kept as a backup."
  - Follow `docs/design.md`.

- [ ] **Step 1: Write the failing tests** in `tests/test_vendor_keys.py`. Put a fake `cli/config.py` and `libflagship/httpapi.py` package in a temp folder on `sys.path`:
  - The fake `fetch_config_by_login` raises `APIError` with `json={"data": {"captcha_id": "c1", "item": "data:image/png;base64,AA=="}}` when the answer is empty.
  - The fake `import_config_from_server` saves a valid profile through `mgr.config_path("default")`.
  - `test_validate_rejects_garbage`: `validate({"printers": []})` raises.
  - `test_save_refuses_overwrite_without_replace`: with an existing file, `save(..., replace=False)` raises and the file is unchanged.
  - `test_save_replace_keeps_backup`: with `replace=True`, a `default.*.bak` exists with the old bytes, and the new file has mode `0o600`.
  - `test_login_returns_captcha`: `login("a@b.c", "pw", "us", path=p)` returns `{"captcha": {"id": "c1", "image": ...}}` and writes no file.
  - `test_login_saves_profile`: with `captcha_answer="x"`, it returns `saved` True and `printers` 1, and the file exists.
  - `test_login_existing_needs_replace_before_network`: with an existing file and no `replace`, it raises, and the fake login was never called.
  - `test_password_not_in_output`: capture stdout, stderr and logging during a failing login. The password string appears nowhere.
  - `test_route_login_forbidden_when_disabled`: with `build(port=0)`, `server.allow_vendor_login = False` and `server.modules` set to an object, a valid-header `POST /api/vendor/login` returns 403.
  - `test_route_import_ok`: a valid profile posted to `/api/vendor/import` returns 200 and `printers` 1, written under `UNANCHORED_DATA`.

- [ ] **Step 2: Run them and confirm they fail.** Run: `python3 -m unittest tests.test_vendor_keys -v`. Expected: `ModuleNotFoundError: No module named 'tools.vendor_keys'`.

- [ ] **Step 3: Implement** `tools/vendor_keys.py` and the three routes.

- [ ] **Step 4: Run them and confirm they pass.** Run: `python3 -m unittest tests.test_vendor_keys -v`. Expected: all OK.

- [ ] **Step 5: Add the setup page section** to `docker/setup.html` as specified, and update `docs/local.md` and `docs/firmware-and-wifi.md`.

- [ ] **Step 6: Check it visually.** Run `python3 tools/serve.py --data "$(mktemp -d)" --port 0 --open`, open `/setup`, and screenshot the Camera keys section in its empty state and in the replace-confirm state (after an import). Both match `docs/design.md`. A real vendor sign-in is checked by hand later, not here.

- [ ] **Step 7: Run the whole suite.** Run: `python3 -m unittest discover -s tests -v && node --test tests/gcode.test.cjs`. Expected: all OK, 1 skipped.

- [ ] **Step 8: Commit.** `git add -A tools/vendor_keys.py tools/slicer.py docker/setup.html docs tests/test_vendor_keys.py && git commit -m "feat: get camera keys by sign-in or import, with backups"`

---

### Task 9: Docs and plan wrap-up

**Files:**
- Modify: `PLAN.md` (a "Native apps" section with Part 1 ticked and Parts 2 to 5 listed), `docs/safety.md` (one line: the core is still loopback only and the container exception arrives in Part 2), `README.md` (the "What works today" Wi-Fi/camera row mentions sign-in on the setup page)

- [ ] **Step 1: Make the edits.** Plain short sentences, and say that the native broker and vendor sign-in are untested on a printer.
- [ ] **Step 2: Check every relative link and anchor resolves.** Use the same check as PR #67. Expected: `bad 0`.
- [ ] **Step 3: Commit.** `git commit -am "docs: record native apps part 1"`
