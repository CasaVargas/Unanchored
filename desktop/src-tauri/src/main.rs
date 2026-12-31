//! Unanchored for macOS, Windows and Linux: one window around the local core.
//!
//! The window opens on the bundled start page, the core starts on its own thread,
//! and the window moves to the dashboard on 127.0.0.1 once the core is ready. If the
//! core stops, the window shows the failure page with the redacted log tail and a
//! Restart button. It never restarts on its own. Quitting stops the core.

// A release build is a windowed program: no console opens with it. `--self-test`
// still prints when its output is redirected.
#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

#[cfg(target_os = "linux")]
mod appimage;
mod core;
#[cfg(target_os = "macos")]
mod dialogs;
mod navigation;
mod redact;
#[cfg(test)]
mod stage;
mod tree;

use std::io::{Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde::Serialize;
use tauri::webview::{DownloadEvent, NewWindowResponse};
use tauri::{AppHandle, Manager, RunEvent, State, Url, WebviewWindowBuilder};

use crate::core::{Core, CorePaths, StartError};
use crate::navigation::Nav;

const MAIN: &str = "main";
/// The bundled page's address in a build. WebView2 has no custom schemes, so Tauri
/// serves it from a reserved host name there.
const LOCAL_PAGE: &str =
    if cfg!(windows) { "http://tauri.localhost/index.html" } else { "tauri://localhost/index.html" };

/// What opens a link in the default browser.
#[cfg(not(windows))]
const OPENER: &str = if cfg!(target_os = "linux") { "xdg-open" } else { "/usr/bin/open" };

enum Phase {
    /// The core while it starts, so quitting can stop it. None before it is spawned.
    Starting(Option<Core>),
    Running(Core),
    Failed(StartError),
    Quitting,
}

struct Shell {
    phase: Mutex<Phase>,
    paths: Result<CorePaths, String>,
    /// The bundled page: LOCAL_PAGE in a build, the CLI's own server under
    /// `tauri dev`. The only origin with IPC.
    local: Url,
    /// The running core's port. The only other place the window may go.
    port: Mutex<Option<u16>>,
}

#[derive(Serialize)]
struct CoreState {
    state: &'static str,
    message: String,
    tail: Vec<String>,
}

/// What the start and failure page shows. Only the bundled page may call this.
#[tauri::command]
fn core_state(shell: State<'_, Arc<Shell>>) -> CoreState {
    let phase = shell.phase.lock().unwrap();
    match &*phase {
        Phase::Failed(e) => CoreState { state: "failed", message: e.message.clone(), tail: e.tail.clone() },
        Phase::Running(_) => CoreState { state: "running", message: String::new(), tail: vec![] },
        Phase::Starting(_) | Phase::Quitting => {
            CoreState { state: "starting", message: String::new(), tail: vec![] }
        }
    }
}

/// The Restart button. Only acts after a failure, so it can never start a second core.
#[tauri::command]
fn restart_core(app: AppHandle, shell: State<'_, Arc<Shell>>) -> Result<(), String> {
    {
        let mut phase = shell.phase.lock().unwrap();
        if !matches!(*phase, Phase::Failed(_)) {
            return Err("Unanchored is not stopped.".into());
        }
        *phase = Phase::Starting(None);
    }
    show_local(&app, &shell, "");
    launch(app, shell.inner().clone());
    Ok(())
}

/// Navigates the window to the bundled page, with `fragment` ("" or "failed").
fn show_local(app: &AppHandle, shell: &Shell, fragment: &str) {
    if let Some(window) = app.get_webview_window(MAIN) {
        let mut url = shell.local.clone();
        url.set_fragment(if fragment.is_empty() { None } else { Some(fragment) });
        let _ = window.navigate(url);
    }
}

fn fail(app: &AppHandle, shell: &Shell, error: StartError) {
    let mut phase = shell.phase.lock().unwrap();
    if matches!(*phase, Phase::Quitting) {
        return;
    }
    *phase = Phase::Failed(error);
    drop(phase);
    *shell.port.lock().unwrap() = None;
    show_local(app, shell, "failed");
}

/// Starts the core on its own thread. Never call Core::start on the main thread.
/// The starting Core is kept in the phase, so quitting can stop it at any moment.
fn launch(app: AppHandle, shell: Arc<Shell>) {
    thread::spawn(move || {
        let paths = match &shell.paths {
            Ok(paths) => paths,
            Err(message) => {
                return fail(&app, &shell, StartError { message: message.clone(), tail: vec![] })
            }
        };
        let ready = {
            let mut phase = shell.phase.lock().unwrap();
            if !matches!(*phase, Phase::Starting(None)) {
                return; // quitting
            }
            match Core::launch(paths.command()) {
                Ok((core, ready)) => {
                    *phase = Phase::Starting(Some(core));
                    ready
                }
                Err(error) => {
                    drop(phase);
                    return fail(&app, &shell, error);
                }
            }
        };
        let outcome = Core::wait_ready(&ready, core::READY_TIMEOUT);
        let mut phase = shell.phase.lock().unwrap();
        let Phase::Starting(slot) = &mut *phase else { return }; // quit took and stopped it
        let Some(core) = slot.take() else { return };
        match outcome {
            core::Ready::Port(port) => {
                *phase = Phase::Running(core);
                drop(phase);
                *shell.port.lock().unwrap() = Some(port);
                if let (Some(window), Ok(url)) =
                    (app.get_webview_window(MAIN), Url::parse(&format!("http://127.0.0.1:{port}/")))
                {
                    let _ = window.navigate(url);
                }
                supervise(app, shell);
            }
            outcome => {
                // Still holding the lock: a quit now waits for this kill instead of
                // leaving the child behind.
                let error = core.abort(outcome, core::READY_TIMEOUT);
                drop(phase);
                fail(&app, &shell, error);
            }
        }
    });
}

/// Watches the running core and shows the failure page when it exits.
fn supervise(app: AppHandle, shell: Arc<Shell>) {
    loop {
        thread::sleep(Duration::from_millis(400));
        let mut phase = shell.phase.lock().unwrap();
        let Phase::Running(core) = &mut *phase else { return };
        if let Some(message) = core.exited() {
            let tail = core.tail();
            *phase = Phase::Failed(StartError { message, tail });
            drop(phase);
            *shell.port.lock().unwrap() = None;
            return show_local(&app, &shell, "failed");
        }
    }
}

fn stop_core(shell: &Shell) {
    let core = take_for_quit(&mut shell.phase.lock().unwrap());
    if let Some(core) = core {
        core.stop();
    }
}

/// Creates `dir` if needed and makes it 0700, also when it already exists.
#[cfg(unix)]
fn ensure_private_dir(dir: &Path) -> std::io::Result<()> {
    use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
    std::fs::DirBuilder::new().recursive(true).mode(0o700).create(dir)?;
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700))
}

/// Creates `dir` if needed. Windows lets only this user, administrators and the
/// system read the user's own AppData folder, and a new folder inherits that.
#[cfg(windows)]
fn ensure_private_dir(dir: &Path) -> std::io::Result<()> {
    std::fs::create_dir_all(dir)
}

/// Takes the core out for quitting, running or still starting, and marks the shell Quitting.
fn take_for_quit(phase: &mut Phase) -> Option<Core> {
    match std::mem::replace(phase, Phase::Quitting) {
        Phase::Running(core) | Phase::Starting(Some(core)) => Some(core),
        _ => None,
    }
}

/// What the window does with a link or navigation: see navigation::decide.
fn allow_navigation(shell: &Shell, url: &Url) -> bool {
    let port = *shell.port.lock().unwrap();
    match navigation::decide(url, &shell.local, port) {
        Nav::Allow => true,
        Nav::External => {
            open_external(url);
            false
        }
        Nav::Deny => false,
    }
}

/// Only downloads of the bundled page's or the core's own data, never a remote file.
fn allow_download(shell: &Shell, url: &Url) -> bool {
    let port = *shell.port.lock().unwrap();
    navigation::decide(url, &shell.local, port) == Nav::Allow
}

/// Where a download goes. WebKit's handler numbers a taken name at its first dot
/// ("Calibration 0-0 (1).1 M5.gcode"); undo that and number before the extension
/// ("Calibration 0-0.1 M5 (1).gcode"). Never an existing file.
fn download_path(proposed: &Path) -> PathBuf {
    let (Some(dir), Some(name)) = (proposed.parent(), proposed.file_name().and_then(|n| n.to_str())) else {
        return proposed.to_path_buf();
    };
    let mangled = regex::Regex::new(r"^([^.]*) \(\d+\)(\..*)$").unwrap();
    let original = match mangled.captures(name) {
        Some(c) if dir.join(format!("{}{}", &c[1], &c[2])).exists() => format!("{}{}", &c[1], &c[2]),
        _ => name.to_string(),
    };
    let first = dir.join(&original);
    if !first.exists() {
        return first;
    }
    let (stem, ext) = match original.rsplit_once('.') {
        Some((stem, ext)) if !stem.is_empty() => (stem.to_string(), format!(".{ext}")),
        _ => (original.clone(), String::new()),
    };
    (1..).map(|n| dir.join(format!("{stem} ({n}){ext}"))).find(|p| !p.exists()).unwrap()
}

/// Opens an http(s) link in the default browser. Argument vector, no shell.
fn open_external(url: &Url) {
    if !matches!(url.scheme(), "http" | "https") {
        return;
    }
    #[cfg(windows)]
    shell_open(url.as_str());
    #[cfg(not(windows))]
    {
        let mut cmd = std::process::Command::new(OPENER);
        #[cfg(target_os = "linux")]
        appimage::clean(&mut cmd);
        if let Ok(mut child) = cmd.arg(url.as_str()).spawn() {
            thread::spawn(move || child.wait());
        }
    }
}

/// Hands an http(s) address to the default browser.
#[cfg(windows)]
fn shell_open(address: &str) {
    use windows_sys::Win32::UI::{Shell::ShellExecuteW, WindowsAndMessaging::SW_SHOWNORMAL};
    let wide = |s: &str| s.encode_utf16().chain([0]).collect::<Vec<u16>>();
    let (verb, address) = (wide("open"), wide(address));
    let none = std::ptr::null();
    // SAFETY: both strings end in a zero and outlive the call. The rest may be null.
    unsafe { ShellExecuteW(std::ptr::null_mut(), verb.as_ptr(), address.as_ptr(), none, none, SW_SHOWNORMAL) };
}

/// `~/Library/Application Support/Unanchored`, created with mode 0700. On Windows
/// `%LOCALAPPDATA%\Unanchored`: timelapses and history should not roam. On Linux
/// `~/.local/share/Unanchored`.
fn data_folder(app: &AppHandle) -> Result<PathBuf, String> {
    let data = app.path().local_data_dir().map_err(|e| e.to_string())?.join("Unanchored");
    ensure_private_dir(&data).map_err(|_| format!("Could not create the data folder {}.", redact::line(&data.display().to_string())))?;
    Ok(data)
}

fn core_paths(app: &AppHandle) -> Result<CorePaths, String> {
    let data = data_folder(app)?;
    if let Ok(resources) = app.path().resource_dir() {
        if resources.join("core/tools/serve.py").is_file() {
            return Ok(CorePaths::bundled(&resources, &data));
        }
    }
    if cfg!(debug_assertions) {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        return Ok(CorePaths::dev(&repo.canonicalize().unwrap_or(repo), &data));
    }
    Err("This copy of Unanchored is missing its core files. Download it again.".into())
}

/// GET /health on the core and return the JSON body.
fn health(port: u16) -> Result<serde_json::Value, String> {
    let mut stream = TcpStream::connect(("127.0.0.1", port)).map_err(|e| e.to_string())?;
    stream.set_read_timeout(Some(Duration::from_secs(10))).map_err(|e| e.to_string())?;
    write!(stream, "GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n")
        .map_err(|e| e.to_string())?;
    let mut response = String::new();
    stream.read_to_string(&mut response).map_err(|e| e.to_string())?;
    let (head, body) = response.split_once("\r\n\r\n").ok_or("no HTTP body")?;
    if !head.starts_with("HTTP/1.1 200") && !head.starts_with("HTTP/1.0 200") {
        return Err(head.lines().next().unwrap_or("").to_string());
    }
    serde_json::from_str(body.trim()).map_err(|e| e.to_string())
}

/// `--self-test`: start the core, require /health ok and protocol, stop it. No window.
fn self_test(app: &AppHandle) -> i32 {
    let paths = match core_paths(app) {
        Ok(paths) => paths,
        Err(message) => {
            eprintln!("{message}");
            return 1;
        }
    };
    let (core, port) = match Core::start(&paths) {
        Ok(started) => started,
        Err(error) => {
            eprintln!("{}", error.message);
            error.tail.iter().for_each(|l| eprintln!("{l}"));
            return 1;
        }
    };
    let result = health(port);
    let tail = core.tail();
    core.stop();
    match result {
        Ok(body) if body["ok"] == true && body["protocol"] == true => {
            println!("self-test ok");
            0
        }
        other => {
            eprintln!("self-test failed: {}", match other {
                Ok(body) => redact::line(&body.to_string()),
                Err(e) => redact::line(&e),
            });
            tail.iter().for_each(|l| eprintln!("{l}"));
            1
        }
    }
}

fn main() {
    let self_testing = std::env::args().skip(1).any(|a| a == "--self-test");
    let mut builder = tauri::Builder::default();
    if !self_testing {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window(MAIN) {
                let _ = window.unminimize();
                let _ = window.show();
                let _ = window.set_focus();
            }
        }));
    }
    let app = builder
        .invoke_handler(tauri::generate_handler![core_state, restart_core])
        .setup(move |app| {
            if self_testing {
                return Ok(());
            }
            let handle = app.handle().clone();
            // `tauri dev` serves the page from the CLI's server (devUrl); a build from LOCAL_PAGE.
            let local = match &app.config().build.dev_url {
                Some(dev) => dev.join("index.html")?,
                None => Url::parse(LOCAL_PAGE)?,
            };
            let shell = Arc::new(Shell {
                phase: Mutex::new(Phase::Starting(None)),
                paths: core_paths(&handle),
                local,
                port: Mutex::new(None),
            });
            app.manage(shell.clone());
            let config = app.config().app.windows.iter().find(|w| w.label == MAIN).cloned();
            let (nav, popup, saver) = (shell.clone(), shell.clone(), shell.clone());
            #[cfg_attr(not(target_os = "macos"), allow(unused_variables))]
            let window = WebviewWindowBuilder::from_config(app, &config.expect("main window in tauri.conf.json"))?
                .on_navigation(move |url| allow_navigation(&nav, url))
                // target="_blank" and window.open: never a new webview; web links go to the browser
                .on_new_window(move |url, _features| {
                    allow_navigation(&popup, &url);
                    NewWindowResponse::Deny
                })
                // Download links (G-code, reports) from the dashboard itself go to ~/Downloads under
                // their own name, numbered if taken. Without a handler WebKit cancels every download.
                .on_download(move |_webview, event| match event {
                    DownloadEvent::Requested { url, destination } => {
                        *destination = download_path(destination);
                        allow_download(&saver, &url)
                    }
                    _ => true,
                })
                .build()?;
            // WebView2 and WebKitGTK show their own dialogs. In WKWebView confirm(), prompt() and
            // alert() need a native answer, or confirm() is always false.
            #[cfg(target_os = "macos")]
            window.with_webview(|webview| {
                let webview = unsafe { &*(webview.inner() as *const objc2_web_kit::WKWebView) };
                dialogs::install(webview);
            })?;
            launch(handle, shell);
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("could not start the Unanchored window");

    if self_testing {
        std::process::exit(self_test(app.handle()));
    }
    app.run(|app, event| {
        if let RunEvent::Exit = event {
            if let Some(shell) = app.try_state::<Arc<Shell>>() {
                stop_core(&shell);
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::tree::alive;
    use std::time::Instant;

    #[test]
    fn download_numbers_before_the_extension() {
        let dir = std::env::temp_dir().join(format!("unanchored-dl-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let name = "Calibration pa-line 0-0.1 M5.gcode";
        assert_eq!(download_path(&dir.join(name)), dir.join(name));
        std::fs::write(dir.join(name), "").unwrap();
        let wry = dir.join("Calibration pa-line 0-0 (1).1 M5.gcode");
        assert_eq!(download_path(&wry), dir.join("Calibration pa-line 0-0.1 M5 (1).gcode"));
        std::fs::write(dir.join("Calibration pa-line 0-0.1 M5 (1).gcode"), "").unwrap();
        assert_eq!(download_path(&wry), dir.join("Calibration pa-line 0-0.1 M5 (2).gcode"));
        // A name that only looks numbered, with no original beside it, is kept.
        assert_eq!(download_path(&dir.join("notes (3).txt")), dir.join("notes (3).txt"));
        assert_eq!(download_path(&dir.join("README")), dir.join("README"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[cfg(unix)]
    #[test]
    fn data_folder_is_private_even_if_it_exists() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("unanchored-private-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        ensure_private_dir(&dir.join("new")).unwrap();
        assert_eq!(std::fs::metadata(dir.join("new")).unwrap().permissions().mode() & 0o777, 0o700);
        std::fs::create_dir_all(dir.join("old")).unwrap();
        std::fs::set_permissions(dir.join("old"), std::fs::Permissions::from_mode(0o755)).unwrap();
        ensure_private_dir(&dir.join("old")).unwrap();
        assert_eq!(std::fs::metadata(dir.join("old")).unwrap().permissions().mode() & 0o777, 0o700);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn quit_while_starting_stops_the_child() {
        // Any child that keeps running will do. Both are on every machine, CI runners included.
        let mut cmd = std::process::Command::new(if cfg!(windows) { "ping" } else { "/bin/sleep" });
        if cfg!(windows) {
            cmd.args(["-n", "60", "127.0.0.1"]);
        } else {
            cmd.arg("60");
        }
        let (core, _ready) = Core::launch(cmd).unwrap();
        let pid = core.pid();
        let mut phase = Phase::Starting(Some(core));
        let started = Instant::now();
        take_for_quit(&mut phase).expect("the starting core").stop();
        assert!(started.elapsed() < Duration::from_secs(6));
        assert!(matches!(phase, Phase::Quitting));
        assert!(!alive(pid));
        assert!(take_for_quit(&mut phase).is_none());
    }
}
