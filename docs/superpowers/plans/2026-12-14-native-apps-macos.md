# Native Apps Part 3: macOS App Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A universal, signed and notarized macOS `.dmg` that runs the existing
Unanchored core in one window. No Python, Docker, git or terminal needed.

**Architecture:** A Tauri v2 shell in `desktop/` starts the bundled core
(`tools/serve.py` on a relocatable CPython 3.12) as a child process on
loopback, waits for its ready line, then points its one window at the core.
Every native piece is built from pinned, checksummed sources and merged into
universal (arm64 + x86_64) binaries:

- the Python runtime
- the wheels
- Mosquitto with a static OpenSSL
- an LGPL FFmpeg

Our own script signs the bundle inside-out and notarizes it.

**Tech Stack:**

- Tauri v2 (Rust, plain HTML for the shell's own two pages)
- python-build-standalone CPython 3.12
- Mosquitto 2.0.x
- OpenSSL 3.5 LTS
- FFmpeg 7.1.x
- `codesign`, `notarytool`, `hdiutil`
- GitHub Actions on `macos-15`

**Spec:** `docs/superpowers/specs/2026-12-14-native-apps-design.md`. See
"2. Desktop app", "Build and release" and "Order of work" step 3. Issue #72.

**Base:** branch `docs/native-apps-part3`, stacked on
`docs/native-apps-part2` (PR #69). Rebase onto `main` once #69 merges. Part 3
uses Part 2's `vendor_protocol notices` and `verify`, the 0755 bundle folders
and the loopback guard in `slicer.run()`.

## Global Constraints

- Anti-goal: "An app that contacts anything without the user asking: no telemetry, no automatic update checks, no vendor fallback." The updater is Part 5, not here.
- Anti-goal: "Requiring Docker, Python or git on a desktop."
- Anti-goal: "Losing the hardware-verified behaviour of the LAN session and camera."
- Desktop binds `127.0.0.1` only. Never `--lan`.
- Shell: "Tauri v2 in a new `desktop/` folder. It holds one webview window, no custom UI and no app logic."
- Python: "a relocatable CPython 3.12 from python-build-standalone, plus the pinned wheels from `requirements-workflow.txt` and the core as plain `.py` files."
- Lifecycle: "It waits up to 20 seconds for the ready line … On quit it stops the child: terminate, a grace period, then kill. Only one instance runs, and a second launch focuses the first window. If the core exits, the window shows the last 50 log lines with identifiers removed, plus a Restart button. It never restarts on its own."
- Data: `~/Library/Application Support/Unanchored`. Uninstalling leaves it. No migration of the repo's `data/`; the docs say which files to copy.
- FFmpeg: "an LGPL build with its license and source link in the app."
- Mosquitto: "Built from a pinned source release in CI for macOS (universal) … EPL-2.0/EDL-1.0, notices included."
- Packages: "macOS universal `.dmg`, signed and notarized." Notarization credentials live in repository secrets, which the owner adds.
- Every release carries ankerctl's source link and licence (GPL-3.0).
- New pinned material goes in a NEW lock file (`desktop.lock.json`). Never add entries to `sources.lock.json`. Never regenerate a checksum to make a failure pass.
- Minimum macOS: **12.0** (my call). Every Mach-O in the bundle must have `minos` ≤ 12.0 and carry both `arm64` and `x86_64`.
- Nothing is written inside the app bundle at runtime. Python runs with `-B -E -s`.
- Identifiers (serials, MACs, keys, tokens) never appear in the log tail, logs or reports.
- Print start and control stay simulation-tested. Docs say so.
- Tests: `python3 -m unittest discover -s tests` on `/opt/homebrew/bin/python3.12` and `python3.14`, `node --test tests/gcode.test.cjs`, and `cargo test` in `desktop/src-tauri`. Rust lives at `~/.cargo/bin`; prepend it to PATH.

## Review Focus

1. **Quitting or crashing the app while a print runs.** Expected: the core exits within the grace period, and no Python or Mosquitto process outlives the app. Quitting sends nothing to the printer. Covered by Task 1 (`test_stdin_close_stops_without_printer_command`) and Task 7 (`stop_closes_stdin_then_kills`).
2. **The app run from the read-only `.dmg` or a translocated path.** Expected: it starts and writes nothing into the bundle. Covered by Task 4 (`test_runtime_runs_read_only`) and Task 6 (no `__pycache__` after a self-test).
3. **An unwritable data folder.** Expected: the window shows the core's own message in the log tail, not a blank page. Covered by Task 7 (`failure_tail_shows_core_message`).
4. **A Mac on macOS 12 or an Intel Mac.** Expected: it launches. Covered by Task 6's `minos` and architecture checks over every Mach-O, which run in CI.
5. **A home folder with spaces or non-ASCII ("Jörg Smith").** Expected: the core starts and data lands there. Covered by Task 7 (`spawn_handles_unicode_paths`).

---

### Task 1: Core: exit when the parent goes away, and child Pythons that never write bytecode

**Files:**
- Modify: `tools/serve.py`
- Modify: `tools/printer_link.py:48-56`
- Test: `tests/test_serve.py`, `tests/test_printer_link.py`

**Interfaces:**
- Produces: `serve.py --exit-with-stdin`. With this flag, a daemon thread reads `sys.stdin.buffer` until EOF, then stops the server the same way SIGTERM does (`threading.Thread(target=server.shutdown)`). It closes the broker through the existing `slicer.run` cleanup. Task 7 relies on this as the desktop shutdown protocol, and it also covers the deferred Part 1 minor about Windows `terminate()`.
- Produces: when `paths.bundled()`, `printer_link.run_session` starts the child as `[sys.executable, "-B", "-E", "-s", script, ...]`.

- [ ] **Step 1: Write the failing tests**
  - `test_stdin_close_exits`: run `serve.py --exit-with-stdin --port 0 --data <tmp>` with `stdin=PIPE`. Read the ready line, close stdin, and assert the process exits with code 0 within 5 s.
  - `test_without_flag_stdin_ignored`: without the flag, closing stdin leaves the server answering `/health`. Then SIGTERM it.
  - `test_stdin_close_stops_without_printer_command`: start the server in-process against `experiments/printer_sim.py` with a session open. Trigger the stdin-EOF path and assert the simulator logged no command after shutdown began.
  - `test_bundled_child_flags`: patch `subprocess.run` and set `UNANCHORED_BUNDLED=1` with no `data/lan` venv. Assert `cmd[:4] == [Path(sys.executable), "-B", "-E", "-s"]`.
- [ ] **Step 2:** Run them and see each fail.
- [ ] **Step 3:** Implement as described in Interfaces. stdin EOF must not print anything identifying.
- [ ] **Step 4:** Run the focused tests, then the full suite on 3.12 and 3.14.
- [ ] **Step 5: Commit** `feat: serve exits when stdin closes; bundled child Python never writes bytecode`

### Task 2: Core: desktop hints for Local Network

**Files:**
- Modify: `tools/slicer.py` (the `/setup` state answer), `docker/setup.html`
- Test: `tests/test_slicer.py`

**Interfaces:**
- Produces: when `UNANCHORED_DESKTOP=1`, the setup state JSON carries `"desktop": "macos"` (from `sys.platform == "darwin"`). Task 7 sets this variable.
- Copy (exact). This is shown under the printer search on the setup page when `desktop == "macos"`:
  > macOS asks to let Unanchored find devices on your local network. Choose Allow, or the search finds nothing.
- Copy (exact). This is shown when a search finds nothing and `desktop == "macos"`:
  > Nothing found. If you chose Don't Allow, turn on Unanchored in System Settings, Privacy & Security, Local Network.

- [ ] **Step 1:** Write the failing tests. `test_setup_state_desktop` covers the flag set and unset; without the variable there is no `desktop` key. `test_setup_page_has_local_network_copy` greps `setup.html` for both strings exactly.
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Implement. The text only appears for macOS desktop; the container and developer mode are unchanged.
- [ ] **Step 4:** Run the tests. Check visually in Chrome with `UNANCHORED_DESKTOP=1 python3 tools/serve.py --port 0`: the note shows, the empty-result hint shows, and with the variable unset neither shows. Stop the server by PID.
- [ ] **Step 5: Commit** `feat: Local Network hints on the desktop setup page`

### Task 3: Desktop lock and core staging

**Files:**
- Create: `desktop.lock.json`, `desktop/scripts/stage_core.py`
- Modify: `.gitignore` (add `desktop/build/`, `desktop/src-tauri/target/`, `desktop/node_modules/`)
- Test: `tests/test_desktop_build.py`

**Interfaces:**
- `desktop.lock.json` follows the `preserve.py` schema, so `python3 tools/preserve.py fetch data/desktop --lock desktop.lock.json` seals it to `data/desktop`:
  - `sources: {}`
  - `assets`: two python-build-standalone release assets, `cpython-3.12.<latest>+<tag>-aarch64-apple-darwin-install_only_stripped.tar.gz` and the `x86_64-apple-darwin` one, under `astral-sh/python-build-standalone/<tag>/<file>`, with SHA-256 values.
  - `exports`: `eclipse-mosquitto/mosquitto@<sha of latest v2.0.x tag>`, `openssl/openssl@<sha of latest openssl-3.5.x tag>` and `FFmpeg/FFmpeg@<sha of latest n7.1.x tag>`, each with `paths: ["."]` and its archive SHA-256.

  Resolve the exact tags at implementation time. Record them in the commit message, and fetch once to produce the hashes.
- `stage_core.py --snapshot S --out O` builds the core tree under `O/core/`:
  - `tools/*.py`
  - `docker/setup_server.py`, `docker/setup.html`, `docker/signin.html`
  - `Liberator.html`, `sources.lock.json`, `LICENSE`
  - `bundle/ankerctl` (via `vendor_protocol build`), then `vendor_protocol verify --folder` on it
  - `licenses/` (via `vendor_protocol notices`)

  It refuses an existing `O`. `CORE_FILES` is a module-level tuple of those repo paths.

- [ ] **Step 1: Write the failing tests**
  - `test_core_files_match_image`: parse `docker/Dockerfile.server` `COPY` sources. The repo files must equal `CORE_FILES`, so the image and the app ship the same core.
  - `test_lock_schema`: `desktop.lock.json` has `sources == {}`, two assets whose names end `-aarch64-apple-darwin-install_only_stripped.tar.gz` and `-x86_64-apple-darwin-install_only_stripped.tar.gz`, three exports with `paths == ["."]`, and every hash is 64 hex characters.
  - `test_sources_lock_untouched`: the SHA-256 of `sources.lock.json` equals the value at `main`'s merge base. Hard-code it in the test.
  - `test_stage_core_tree`: use the `tests/test_vendor_protocol.py` fixture snapshot. After staging, every `CORE_FILES` entry exists, `bundle/ankerctl` verifies, `licenses/ankerctl-LICENSE.txt` exists, and no `__pycache__` exists.
  - `test_stage_refuses_existing_out`.
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Write the lock (fetch online once) and `stage_core.py`. Reuse `vendor_protocol.build`, `verify` and `notices`; don't reimplement them.
- [ ] **Step 4:** Run the tests. Run `python3 tools/preserve.py verify data/desktop --lock desktop.lock.json` offline. Expected: `Verified 0 Git restores, 2 assets and 3 exports`.
- [ ] **Step 5: Commit** `build: desktop lock and core staging`

### Task 4: Universal Python runtime

**Files:**
- Create: `desktop/scripts/universal.py`, `desktop/scripts/build_runtime.py`, `desktop/requirements-macos.txt`
- Test: `tests/test_desktop_build.py`

**Interfaces:**
- `universal.merge(arm: Path, intel: Path, out: Path) -> None`:
  - It walks both trees. The relative paths must match, or it raises `ValueError("Only in one architecture: <path>")`.
  - Mach-O files (by magic bytes) are joined with `lipo -create`.
  - Other files must be byte-identical, or it raises `ValueError("Differs between architectures: <path>")`. The exception is `*.py` files under `site-packages/*/_build_info*`; there should be none, and the list starts empty.
  - Symlinks are copied as symlinks only if they stay inside the tree; otherwise it raises.
- `desktop/requirements-macos.txt` holds the full pinned set from `requirements-workflow.txt`, including transitive dependencies, with `--hash` lines covering both architectures' wheels and the sdists that have no wheel (`crcmod`, `tinyec`). Generate it with `pip download` per platform and `pip hash`, and note the command in the file header.
- `build_runtime.py --lock-dir data/desktop --out desktop/build/runtime`:
  1. Extract each architecture's python-build-standalone tarball.
  2. Run that architecture's interpreter: `arch -x86_64` for Intel, which works under Rosetta on Apple silicon. Each runs `-m pip install --require-hashes --no-deps --no-compile -r desktop/requirements-macos.txt`, building sdists natively for that architecture with `MACOSX_DEPLOYMENT_TARGET=12.0`.
  3. Delete `test/`, `idlelib/`, `tkinter/`, `turtledemo/`, `ensurepip/`, every `__pycache__` and `lib/libtcl*` and `lib/libtk*`.
  4. Merge with `universal.merge` into `out/python`.

- [ ] **Step 1: Write the failing tests** (skip unless `sys.platform == "darwin"`)
  - `test_merge_lipos_thin_slices`: use `lipo -thin` on `/bin/ls` to make arm64 and x86_64 slices in two trees. After the merge, `lipo -archs` lists both.
  - `test_merge_rejects_one_sided_file`.
  - `test_merge_rejects_differing_text`.
  - `test_merge_rejects_escaping_symlink`.
  - `test_requirements_cover_workflow`: every name pinned in `requirements-workflow.txt`, followed through its `-r` includes, appears in `requirements-macos.txt` at the same version, and every requirement line has at least one `--hash=sha256:`.
  - `test_runtime_runs_read_only` (skip unless `desktop/build/runtime` exists): copy the staged core and runtime to a temp folder, run `chmod -R a-w` on it, and start `python/bin/python3 -B -E -s core/tools/serve.py --port 0 --data <writable tmp>` with `UNANCHORED_BUNDLED=1`. It gets the ready line and `/health` returns `"protocol": true`. Afterwards no `__pycache__` exists in the copy. Restore permissions in `tearDown`.
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Build once locally with `python3 desktop/scripts/build_runtime.py`, then check that `lipo -archs desktop/build/runtime/python/bin/python3.12` shows `x86_64 arm64` and that the read-only test passes.
- [ ] **Step 5: Commit** `build: universal Python runtime from pinned sources`

### Task 5: Mosquitto and FFmpeg from pinned sources

**Files:**
- Create: `desktop/scripts/build_tools.sh`
- Test: `tests/test_desktop_build.py`

**Interfaces:**
- `build_tools.sh <lock-dir> <out>` builds into `<out>/bin/` with `MACOSX_DEPLOYMENT_TARGET=12.0`, once per architecture (`-arch arm64` or `-arch x86_64`), then joins the results with `lipo`:
  1. **OpenSSL.** Static only: `no-shared no-tests`, configured as `darwin64-arm64-cc` or `darwin64-x86_64-cc`.
  2. **Mosquitto.** The broker only, linked to that static OpenSSL. CMake flags: `-DWITH_TLS=ON -DWITH_CLIENTS=OFF -DWITH_APPS=OFF -DWITH_PLUGINS=OFF -DWITH_CJSON=OFF -DDOCUMENTATION=OFF -DWITH_STATIC_LIBRARIES=OFF -DCMAKE_OSX_ARCHITECTURES=<arch>`. The output is `bin/mosquitto`.
  3. **FFmpeg.** Static, LGPL (never `--enable-gpl` or `--enable-nonfree`): `--disable-autodetect --disable-doc --disable-ffplay --disable-ffprobe --disable-network-tls-libs`, keeping the defaults for decoders and demuxers. The output is `bin/ffmpeg`.
- It writes `<out>/licenses/` with Mosquitto `LICENSE.txt`, `epl-v20` and `edl-v10`, OpenSSL `LICENSE.txt` and FFmpeg `COPYING.LGPLv2.1`. It also writes `ffmpeg-SOURCE.txt` and `mosquitto-SOURCE.txt`, each giving the repo URL, the full commit and the configure line.
- Sources come only from the sealed `data/desktop` exports. No network. It fails if `preserve.py verify` fails.

- [ ] **Step 1: Write the failing tests** (skip unless `desktop/build/tools` exists)
  - `test_tools_universal`: `lipo -archs` on both binaries shows `arm64` and `x86_64`.
  - `test_ffmpeg_lgpl`: `ffmpeg -version` exits 0, and its configuration line contains neither `--enable-gpl` nor `--enable-nonfree`.
  - `test_mosquitto_runs`: `mosquitto -h` prints usage that names version `2.0.` (it exits non-zero; assert on the text, not the code).
  - `test_broker_with_built_mosquitto`: run the existing broker tests (`tests/test_broker.py`, the native runner) with `UNANCHORED_BIN=desktop/build/tools/bin` and assert they pass.
  - `test_tool_licenses_present`.
- [ ] **Step 2:** Run them and see them skip or fail.
- [ ] **Step 3:** Implement. Use `set -euo pipefail` and quote every path.
- [ ] **Step 4:** Build locally (expect tens of minutes), then run the tests.
- [ ] **Step 5: Commit** `build: universal Mosquitto and LGPL FFmpeg from pinned sources`

### Task 6: Bundle checker

**Files:**
- Create: `desktop/scripts/check_bundle.py`
- Test: `tests/test_desktop_build.py`

**Interfaces:**
- `check(app: Path) -> list[str]` returns the problems it finds; an empty list means the bundle passes. The CLI exits 1 and prints each problem. It checks:
  - Every Mach-O under `Contents/` has the archs `{arm64, x86_64}` (via `lipo -archs`).
  - `minos` is ≤ `12.0` (from `otool -l`, `LC_BUILD_VERSION` or `LC_VERSION_MIN_MACOSX`).
  - No load command (`otool -L`) points outside the bundle or system paths. Only `/usr/lib/`, `/System/` and `@rpath`, `@loader_path` and `@executable_path` are allowed. That catches `/opt/homebrew` and `/usr/local`.
  - No `__pycache__`, `*.pyc` or `*.pyo` files.
  - `Contents/Resources/licenses/` holds the ankerctl, Python, Mosquitto, OpenSSL, FFmpeg and wheel licences, and `THIRD-PARTY-RUST.txt`.
  - `Info.plist` has `LSMinimumSystemVersion == "12.0"` and a non-empty `NSLocalNetworkUsageDescription`.

- [ ] **Step 1: Write the failing tests** (skip unless darwin). Build fixture bundles in a temp folder by copying `/bin/ls` slices and writing a plist:
  - `test_flags_thin_binary`
  - `test_flags_high_minos`, using a slice whose `minos` is patched with `vtool -set-build-version macos 27.0 27.0`
  - `test_flags_homebrew_load`, using a tiny binary built with `cc` and linked against a fake dylib under the temp folder
  - `test_flags_pycache`
  - `test_flags_missing_licence`
  - `test_flags_plist`
  - `test_good_bundle_passes`
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests.
- [ ] **Step 5: Commit** `build: check every Mach-O, licence and plist key in the app`

### Task 7: Tauri shell

**Files:**
- Create:
  - `desktop/package.json` and `package-lock.json` (pinned `@tauri-apps/cli` 2.x, devDependency only)
  - `desktop/src/index.html` (the "Starting Unanchored…" page and the failure view, following `docs/design.md`)
  - `desktop/src-tauri/Cargo.toml`, `Cargo.lock`, `build.rs`
  - `desktop/src-tauri/tauri.conf.json`, `capabilities/local.json`, `Info.plist`, `entitlements.plist`
  - `desktop/src-tauri/src/main.rs`, `src/core.rs`, `src/redact.rs`
- Test: Rust unit tests in those modules, plus `tests/test_desktop_shell.py` (static checks)

**Interfaces:**
- **`core.rs`**
  - `struct Core` owns a `std::process::Child` with piped stdin, stdout and stderr, plus a 50-line ring buffer.
  - `Core::start(paths: &CorePaths) -> Result<(Core, u16), StartError>`:
    - It spawns `<python> -B -E -s <core>/tools/serve.py --exit-with-stdin --bind 127.0.0.1 --port 0 --data <data>` with the env `UNANCHORED_BUNDLED=1`, `UNANCHORED_BIN=<resources>/bin` and `UNANCHORED_DESKTOP=1`.
    - It passes arguments as a vector and never through a shell.
    - It reads stdout until `parse_ready(line) -> Option<u16>` matches `{"ready": true, "port": N}`, with a 20 s timeout. stderr lines go into the ring buffer through `redact::line`.
    - Using `--port 0` and reading the port back is my call: there is no race between choosing a free port and binding it.
  - `Core::stop(self)` closes stdin, waits up to 5 s, then calls `kill()` and `wait()`.
  - `Core::tail() -> Vec<String>` returns the redacted last 50 lines.
  - `CorePaths::bundled(resources)` and `CorePaths::dev(repo)`. Dev mode uses `UNANCHORED_DEV_PYTHON` (or `python3`) and the repo checkout, so `npm run tauri dev` works without a built runtime.
- **`redact.rs`**
  - `pub fn line(s: &str) -> String` removes:
    - `(UUID|SN|MAC|SERIAL)\s*[:=]\s*\S+`, case-insensitive (the same rule as `tools/console.py` `IDENTIFIER`), as `<label>:[removed]`;
    - MAC addresses;
    - runs of 24 or more hex or base64url characters, as `[removed]`;
    - the user's home path, as `~`.
- **`main.rs`**
  - `tauri-plugin-single-instance`: a second launch focuses the existing window.
  - The window starts on `index.html`. After the ready line it navigates to `http://127.0.0.1:<port>/`.
  - If the core exits, or doesn't become ready, the window shows `index.html#failed` with `tail()` and a Restart button, which calls the `restart_core` command. It never restarts on its own.
  - On `RunEvent::Exit` it runs `Core::stop`.
  - `--self-test`: start the core, GET `/health` and require `ok` and `protocol` to be true, stop the core, print `self-test ok` and exit 0. Otherwise print the tail and exit 1. No window. CI uses this.
  - Data folder: `app.path().data_dir()?.join("Unanchored")`, created with mode 0700.
- **`capabilities/local.json`** grants the `restart_core` command only to the local `index.html` origin. The remote `http://127.0.0.1:*` origin gets no IPC at all, so Liberator never sees Tauri APIs.
- **`Info.plist`**:
  - `NSLocalNetworkUsageDescription` = "Unanchored looks for your printer on your local network."
  - `LSMinimumSystemVersion` = `12.0`
- **`entitlements.plist`** starts empty: the Python runtime is a child process. Add an entitlement only if a hardened-runtime run proves one is needed, and record why in a comment.
- **`tauri.conf.json`**:
  - `identifier`: `com.casavargas.unanchored`
  - `productName`: `Unanchored`
  - `bundle.resources` maps `desktop/build/stage/{core,python,bin,licenses}` into `Resources/`
  - no updater plugin, and `bundle.createUpdaterArtifacts` false
  - a CSP for the local page
  - the window is 1280×860, resizable

- [ ] **Step 1: Write the failing tests**
  - Rust `parse_ready_accepts_only_exact_shape`: `{"ready": true, "port": 4472}` gives `Some(4472)`. `{"ready": false, …}`, garbage and port 0 give `None`.
  - Rust `redact_removes_identifiers`: covers the console rule, a MAC, a 32-character hex token and the home path. Plain text is unchanged.
  - Rust `ring_keeps_last_50`.
  - Rust `stop_closes_stdin_then_kills`: start a fake core (`python3 -c` that prints a ready line and then ignores stdin EOF). Assert `stop` returns within 6 s and the PID is gone. A second fake that exits on EOF stops in under 1 s.
  - Rust `spawn_handles_unicode_paths`: put the data folder at `<tmp>/Jörg Smith/data`. The dev-mode core starts and the folder is created.
  - Rust `failure_tail_shows_core_message`: with an unwritable data folder, `start` returns an error and `tail()` contains `Could not start`.
  - Python `test_shell_static`: `tauri.conf.json` has no updater and the right identifier. The capability file names only the local origin. `Info.plist` has both keys. `Cargo.toml` pins `tauri = "2.x.y"` exactly.
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Implement. Nothing blocking runs in Tauri's `setup` hook: start the core on a thread and send events back, so the window never goes white (see the Tolaria note "Blank window on launch: two Tauri traps").
- [ ] **Step 4:** Run `cargo test`, then `npm run tauri dev` from `desktop/` against the repo checkout. Check visually: the start page shows, then the dashboard. Kill the Python child by PID and the failure view shows, with the tail and Restart. Restart brings the dashboard back. Quitting leaves no Python process (`pgrep -f exit-with-stdin` is empty). Take screenshots.
- [ ] **Step 5: Commit** `feat: Tauri shell that runs the core in one window`

### Task 8: Package, sign and notarize

**Files:**
- Create: `desktop/scripts/package_macos.sh`, `desktop/scripts/rust_notices.py`
- Test: `tests/test_desktop_shell.py`

**Interfaces:**
- `package_macos.sh` runs these steps in order. Each one stops on failure.
  1. `stage_core.py`
  2. `build_runtime.py`
  3. `build_tools.sh`
  4. assemble `desktop/build/stage/{core,python,bin,licenses}`. `licenses/` merges the core, tool and wheel licences (from each `dist-info`) with `THIRD-PARTY-RUST.txt` from `rust_notices.py`, which reads `cargo metadata` and copies each crate's licence file.
  5. `npm run tauri build -- --target universal-apple-darwin --bundles app`
  6. sign
  7. `check_bundle.py`
  8. `Unanchored.app/Contents/MacOS/unanchored --self-test`
  9. make the DMG
  10. notarize and staple
- Signing:
  - If `UNANCHORED_SIGN_IDENTITY` is set, sign inside-out with `codesign --force --options runtime --timestamp --sign "$UNANCHORED_SIGN_IDENTITY"`. First every Mach-O under `Contents/Resources` (deepest first), then `Contents/MacOS/unanchored` with `entitlements.plist`, then the app.
  - Otherwise sign ad hoc (`--sign -`).
  - Then run `codesign --verify --deep --strict`.
- DMG: `hdiutil create -volname Unanchored -srcfolder <app> -format UDZO dist/Unanchored-<version>-macos-universal.dmg`, then sign the DMG when an identity is set.
- Notarize only when an identity is set and either `UNANCHORED_NOTARY_PROFILE` (a local keychain profile) or `APPLE_API_KEY_PATH`, `APPLE_API_KEY_ID` and `APPLE_API_ISSUER` (CI) are set. Run `xcrun notarytool submit --wait`, then `xcrun stapler staple` on the DMG, and check `spctl -a -vvv -t open --context context:primary-signature`.
- The version comes from `desktop/src-tauri/tauri.conf.json`. Never stamp files with `sed`.

- [ ] **Step 1: Write the failing tests**
  - `test_package_script_order`: the steps appear in the order above.
  - `test_no_secrets_in_script`: no literal identity, team ID or key; only environment variables.
  - `test_signs_inside_out`: the codesign call for Resources comes before the one for the app.
  - `test_rust_notices_lists_crates`: run `rust_notices.py` on `desktop/src-tauri`. The output names `tauri` with an MIT or Apache-2.0 licence text.
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Package locally, ad hoc: `check_bundle` passes and `--self-test` prints `self-test ok`. Open the DMG, drag the app to a temp folder and launch it: the dashboard shows. Signed and notarized runs happen only when the owner sets the identity and profile. Report which ran.
- [ ] **Step 5: Commit** `build: package, sign and notarize the macOS app`

### Task 9: macOS CI

**Files:**
- Create: `.github/workflows/desktop-macos.yml`
- Test: `tests/test_desktop_shell.py`

**Interfaces:**
- Triggers: `pull_request` with paths `desktop/**`, `desktop.lock.json`, `tools/**`, `docker/setup*.html`, `docker/signin.html`, `docker/setup_server.py`, `Liberator.html`, `requirements*.txt` and the workflow itself; `workflow_dispatch`; `push` of `v*` tags. No `pull_request_target`.
- Workflow `permissions: contents: read`. Actions are pinned by 40-hex SHA with a version comment (the Part 2 R4 regex).
- Job `macos` on `macos-15`:
  1. Restore and verify the `data/ci-snapshot` cache (keyed on the `sources.lock.json` hash) and the `data/desktop` cache (keyed on the `desktop.lock.json` hash), fetching on a miss.
  2. Restore and verify the `desktop/build/tools` cache, keyed on the `desktop.lock.json` and `build_tools.sh` hashes.
  3. Run the unit tests and `cargo test`.
  4. Run `package_macos.sh`.
  5. Upload the DMG as an artifact.
- Signing and notarization run only when `secrets.MACOS_CERT_P12` is non-empty. The certificate goes into a temporary keychain that is deleted in an `always()` step. The App Store Connect API key is written to `$RUNNER_TEMP` with mode 0600 and removed afterwards. Forks and PRs without secrets get the ad-hoc build.
- No publishing to Releases; that is Part 5.

- [ ] **Step 1:** Write the failing static tests:
  - `test_macos_workflow_pins`
  - `test_macos_workflow_permissions`
  - `test_macos_workflow_no_pull_request_target`
  - `test_secrets_only_in_signing_steps`
  - `test_keychain_deleted_always`
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Implement. `/opt/homebrew/bin/actionlint` must be clean.
- [ ] **Step 4:** Run the tests and `actionlint`.
- [ ] **Step 5: Commit** `ci: build and self-test the macOS app`

### Task 10: Docs

**Files:**
- Create: `docs/desktop.md`
- Modify: `README.md` (quick start, the "What works today" row and the guides list), `PLAN.md`, `docs/unraid.md` (one line pointing desktop users to `docs/desktop.md`)

**Content (all required):**
- Install: open the DMG and drag the app to Applications. It needs macOS 12 or later, on Apple silicon or Intel.
- First run: the setup page, the Local Network prompt (with the exact copy from Task 2), finding and saving the printer, and the optional one-time vendor sign-in with the existing warning.
- Data folder: `~/Library/Application Support/Unanchored`. Uninstalling leaves it.
- Moving from the repo's `data/`: copy `printer-setup/`, `macros.json`, `spools.json`, `spool-log.jsonl`, `heat-presets.json`, `upload-key`, `plan.json`, `profiles/mine/`, `notify.json` and `homeassistant.json` with the app quit. Keys under `ankerctl/default.json` go in through the setup page's import, not by copying.
- When the core stops: the window shows the log tail with identifiers removed, plus Restart. The app never restarts it on its own.
- What's inside, with the licences: Python, Mosquitto, OpenSSL, FFmpeg (LGPL, with its source link), ankerctl (GPL-3.0, with its source link) and the Rust crates.
- What is untested: no hardware check yet (issue #72's last item); print start and control are simulation-only; the Intel build is checked only by `lipo` and `minos` unless someone runs it on an Intel Mac.
- Building it yourself: run `package_macos.sh`. List the environment variables for signing and notarization, and say that unsigned builds need right-click, Open.
- PLAN.md: tick the Part 3 code items. Leave "Hardware check: macOS app" open.

- [ ] **Step 1:** Write the docs.
- [ ] **Step 2:** Link check (`lc.py`): `bad 0`.
- [ ] **Step 3: Commit** `docs: macOS app`
