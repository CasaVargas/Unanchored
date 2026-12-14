//! Unanchored for macOS: one window around the local core.
//!
//! The window opens on the bundled start page, the core starts on its own thread,
//! and the window moves to the dashboard on 127.0.0.1 once the core is ready. If the
//! core stops, the window shows the failure page with the redacted log tail and a
//! Restart button. It never restarts on its own. Quitting stops the core.

mod core;
mod redact;

use std::io::{Read, Write};
use std::net::TcpStream;
use std::os::unix::fs::DirBuilderExt;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde::Serialize;
use tauri::{AppHandle, Manager, RunEvent, State, Url, WebviewWindowBuilder};

use crate::core::{Core, CorePaths, StartError};

const MAIN: &str = "main";

enum Phase {
    Starting,
    Running(Core),
    Failed(StartError),
    Quitting,
}

struct Shell {
    phase: Mutex<Phase>,
    paths: Result<CorePaths, String>,
    /// The bundled page's URL, read from the window at launch: tauri://localhost in a
    /// build, the CLI's own server under `tauri dev`. The only origin with IPC.
    local: Mutex<Option<Url>>,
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
        Phase::Starting | Phase::Quitting => {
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
        *phase = Phase::Starting;
    }
    show_local(&app, &shell, "");
    launch(app, shell.inner().clone());
    Ok(())
}

/// Navigates the window to the bundled page, with `fragment` ("" or "failed").
fn show_local(app: &AppHandle, shell: &Shell, fragment: &str) {
    let local = shell.local.lock().unwrap().clone();
    if let (Some(window), Some(mut url)) = (app.get_webview_window(MAIN), local) {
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
    show_local(app, shell, "failed");
}

/// Starts the core on its own thread. Never call Core::start on the main thread.
fn launch(app: AppHandle, shell: Arc<Shell>) {
    thread::spawn(move || {
        let paths = match &shell.paths {
            Ok(paths) => paths,
            Err(message) => {
                return fail(&app, &shell, StartError { message: message.clone(), tail: vec![] })
            }
        };
        match Core::start(paths) {
            Ok((core, port)) => {
                let mut phase = shell.phase.lock().unwrap();
                if matches!(*phase, Phase::Quitting) {
                    drop(phase);
                    return core.stop();
                }
                *phase = Phase::Running(core);
                drop(phase);
                if let (Some(window), Ok(url)) =
                    (app.get_webview_window(MAIN), Url::parse(&format!("http://127.0.0.1:{port}/")))
                {
                    let _ = window.navigate(url);
                }
                supervise(app, shell);
            }
            Err(error) => fail(&app, &shell, error),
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
            return show_local(&app, &shell, "failed");
        }
    }
}

fn stop_core(shell: &Shell) {
    let previous = std::mem::replace(&mut *shell.phase.lock().unwrap(), Phase::Quitting);
    if let Phase::Running(core) = previous {
        core.stop();
    }
}

/// `~/Library/Application Support/Unanchored`, created with mode 0700.
fn data_folder(app: &AppHandle) -> Result<PathBuf, String> {
    let data = app.path().data_dir().map_err(|e| e.to_string())?.join("Unanchored");
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&data)
        .map_err(|_| format!("Could not create the data folder {}.", redact::line(&data.display().to_string())))?;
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
            let shell = Arc::new(Shell {
                phase: Mutex::new(Phase::Starting),
                paths: core_paths(&handle),
                local: Mutex::new(None),
            });
            app.manage(shell.clone());
            let config = app.config().app.windows.iter().find(|w| w.label == MAIN).cloned();
            let window =
                WebviewWindowBuilder::from_config(app, &config.expect("main window in tauri.conf.json"))?.build()?;
            *shell.local.lock().unwrap() = Some(window.url()?);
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
