//! Runs the Python core as a child process and watches it.
//!
//! Arguments go to the child as a vector, never through a shell. The core binds
//! 127.0.0.1 only and stops by itself when its standard input closes.

use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Read};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use crate::redact;

pub const READY_TIMEOUT: Duration = Duration::from_secs(20);
pub const STOP_GRACE: Duration = Duration::from_secs(5);
pub const TAIL_LINES: usize = 50;

/// Where the core and its Python live, and the data folder it writes to.
pub struct CorePaths {
    pub python: PathBuf,
    /// The folder holding `tools/serve.py`.
    pub core: PathBuf,
    /// The bundled tools folder (FFmpeg, Mosquitto). None in dev mode.
    pub bin: Option<PathBuf>,
    pub data: PathBuf,
}

impl CorePaths {
    /// The packaged app: everything comes from `Contents/Resources`.
    pub fn bundled(resources: &Path, data: &Path) -> Self {
        CorePaths {
            python: resources.join("python/bin/python3"),
            core: resources.join("core"),
            bin: Some(resources.join("bin")),
            data: data.to_path_buf(),
        }
    }

    /// `tauri dev`: the repo checkout and UNANCHORED_DEV_PYTHON (or python3 on the PATH).
    pub fn dev(repo: &Path, data: &Path) -> Self {
        CorePaths {
            python: PathBuf::from(
                std::env::var_os("UNANCHORED_DEV_PYTHON").unwrap_or_else(|| "python3".into()),
            ),
            core: repo.to_path_buf(),
            bin: None,
            data: data.to_path_buf(),
        }
    }

    pub fn command(&self) -> Command {
        let mut cmd = Command::new(&self.python);
        cmd.args(["-B", "-E", "-s"])
            .arg(self.core.join("tools/serve.py"))
            .args(["--exit-with-stdin", "--bind", "127.0.0.1", "--port", "0", "--data"])
            .arg(&self.data)
            .current_dir(&self.core)
            .env("UNANCHORED_DESKTOP", "1");
        // Dev mode runs the repo checkout with its own venvs, so it is not "bundled".
        if let Some(bin) = &self.bin {
            cmd.env("UNANCHORED_BUNDLED", "1").env("UNANCHORED_BIN", bin);
        }
        cmd
    }
}

#[derive(Debug, Clone)]
pub struct StartError {
    pub message: String,
    /// The redacted last lines the core wrote.
    pub tail: Vec<String>,
}

/// The last TAIL_LINES lines, oldest first.
pub struct Ring {
    lines: VecDeque<String>,
}

impl Ring {
    pub fn new() -> Self {
        Ring { lines: VecDeque::with_capacity(TAIL_LINES) }
    }
    pub fn push(&mut self, line: String) {
        if self.lines.len() == TAIL_LINES {
            self.lines.pop_front();
        }
        self.lines.push_back(line);
    }
    pub fn lines(&self) -> Vec<String> {
        self.lines.iter().cloned().collect()
    }
}

/// `{"ready": true, "port": N}` with nothing else, and 0 < N < 65536.
pub fn parse_ready(line: &str) -> Option<u16> {
    let value: serde_json::Value = serde_json::from_str(line.trim()).ok()?;
    let object = value.as_object()?;
    if object.len() != 2 || object.get("ready")? != &serde_json::Value::Bool(true) {
        return None;
    }
    let port = object.get("port")?.as_u64()?;
    u16::try_from(port).ok().filter(|p| *p != 0)
}

pub struct Core {
    child: Child,
    stdin: Option<ChildStdin>,
    ring: Arc<Mutex<Ring>>,
    readers: Vec<JoinHandle<()>>,
}

/// Reads lines (lossy UTF-8) until EOF and hands each to `each`.
fn read_lines(stream: impl Read, mut each: impl FnMut(String)) {
    let mut reader = BufReader::new(stream);
    let mut buf = Vec::new();
    loop {
        buf.clear();
        match reader.read_until(b'\n', &mut buf) {
            Ok(0) | Err(_) => return,
            Ok(_) => each(String::from_utf8_lossy(&buf).trim_end_matches(['\r', '\n']).to_string()),
        }
    }
}

fn push(ring: &Mutex<Ring>, line: &str) {
    if let Ok(mut ring) = ring.lock() {
        ring.push(redact::line(line));
    }
}

impl Core {
    pub fn start(paths: &CorePaths) -> Result<(Core, u16), StartError> {
        Core::spawn(paths.command(), READY_TIMEOUT)
    }

    /// Spawns `cmd` with piped stdio and waits up to `timeout` for the ready line.
    pub fn spawn(mut cmd: Command, timeout: Duration) -> Result<(Core, u16), StartError> {
        let mut child = cmd
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| StartError {
                message: format!("Could not run the bundled Python: {}", redact::line(&e.to_string())),
                tail: Vec::new(),
            })?;
        let ring = Arc::new(Mutex::new(Ring::new()));
        let stderr = child.stderr.take().expect("piped stderr");
        let stdout = child.stdout.take().expect("piped stdout");
        let err_ring = ring.clone();
        let err_reader = thread::spawn(move || read_lines(stderr, |l| push(&err_ring, &l)));
        let (ready_tx, ready_rx) = mpsc::channel();
        let out_ring = ring.clone();
        let out_reader = thread::spawn(move || {
            let mut ready_tx = Some(ready_tx);
            read_lines(stdout, |l| match ready_tx.as_ref().and_then(|_| parse_ready(&l)) {
                Some(port) => {
                    let _ = ready_tx.take().map(|tx| tx.send(port));
                }
                None => push(&out_ring, &l),
            });
        });
        let mut core = Core { stdin: child.stdin.take(), child, ring, readers: vec![err_reader, out_reader] };
        match ready_rx.recv_timeout(timeout) {
            Ok(port) => Ok((core, port)),
            Err(RecvTimeoutError::Timeout) => {
                let _ = core.child.kill();
                let _ = core.child.wait();
                core.drain();
                Err(StartError {
                    message: format!("Unanchored did not start within {} seconds.", timeout.as_secs_f32().round()),
                    tail: core.tail(),
                })
            }
            Err(RecvTimeoutError::Disconnected) => {
                // stdout closed before the ready line: the core has exited.
                let status = core.child.wait().ok().and_then(|s| s.code());
                core.drain();
                Err(StartError { message: stopped(status), tail: core.tail() })
            }
        }
    }

    #[cfg(test)]
    pub fn pid(&self) -> u32 {
        self.child.id()
    }

    /// Some(message) once the core has exited. Never blocks for long.
    pub fn exited(&mut self) -> Option<String> {
        match self.child.try_wait() {
            Ok(Some(status)) => {
                self.drain();
                Some(stopped(status.code()))
            }
            Ok(None) => None,
            Err(_) => Some(stopped(None)),
        }
    }

    /// Lets the readers finish the last lines. Bounded, because a grandchild
    /// (FFmpeg, Mosquitto) may still hold the pipes open.
    fn drain(&mut self) {
        let deadline = Instant::now() + Duration::from_secs(1);
        while self.readers.iter().any(|r| !r.is_finished()) && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(10));
        }
    }

    /// Closes stdin (the core shuts down cleanly), waits STOP_GRACE, then kills.
    pub fn stop(mut self) {
        drop(self.stdin.take());
        let deadline = Instant::now() + STOP_GRACE;
        while Instant::now() < deadline {
            match self.child.try_wait() {
                Ok(Some(_)) | Err(_) => return,
                Ok(None) => thread::sleep(Duration::from_millis(25)),
            }
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }

    /// The redacted last 50 lines the core wrote.
    pub fn tail(&self) -> Vec<String> {
        self.ring.lock().map(|r| r.lines()).unwrap_or_default()
    }
}

fn stopped(code: Option<i32>) -> String {
    match code {
        Some(code) => format!("It stopped with exit code {code}."),
        None => "It stopped unexpectedly.".to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Instant;

    fn python() -> String {
        std::env::var("UNANCHORED_DEV_PYTHON").unwrap_or_else(|_| {
            let brew = "/opt/homebrew/bin/python3.12";
            if Path::new(brew).exists() { brew.into() } else { "python3".into() }
        })
    }

    fn repo() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..").canonicalize().unwrap()
    }

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("unanchored-shell-{}-{}", name, std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn alive(pid: u32) -> bool {
        Command::new("kill").args(["-0", &pid.to_string()]).stderr(std::process::Stdio::null())
            .status().map(|s| s.success()).unwrap_or(false)
    }

    fn fake(script: &str) -> Command {
        let mut cmd = Command::new(python());
        cmd.args(["-c", script]);
        cmd
    }

    #[test]
    fn parse_ready_accepts_only_exact_shape() {
        assert_eq!(parse_ready(r#"{"ready": true, "port": 4472}"#), Some(4472));
        assert_eq!(parse_ready("{\"ready\": true, \"port\": 4472}\n"), Some(4472));
        assert_eq!(parse_ready(r#"{"ready": false, "port": 4472}"#), None);
        assert_eq!(parse_ready(r#"{"ready": true, "port": 0}"#), None);
        assert_eq!(parse_ready(r#"{"ready": true, "port": 70000}"#), None);
        assert_eq!(parse_ready(r#"{"ready": true, "port": "4472"}"#), None);
        assert_eq!(parse_ready(r#"{"ready": 1, "port": 4472}"#), None);
        assert_eq!(parse_ready(r#"{"ready": true, "port": 4472, "x": 1}"#), None);
        assert_eq!(parse_ready(r#"{"port": 4472}"#), None);
        assert_eq!(parse_ready("ready 4472"), None);
        assert_eq!(parse_ready(""), None);
    }

    #[test]
    fn ring_keeps_last_50() {
        let mut ring = Ring::new();
        for i in 0..120 {
            ring.push(format!("line {i}"));
        }
        let lines = ring.lines();
        assert_eq!(lines.len(), TAIL_LINES);
        assert_eq!(lines.first().unwrap(), "line 70");
        assert_eq!(lines.last().unwrap(), "line 119");
    }

    #[test]
    fn stop_closes_stdin_then_kills() {
        let stubborn = "import json,time\nprint(json.dumps({'ready': True, 'port': 5}), flush=True)\ntime.sleep(60)";
        let (core, port) = Core::spawn(fake(stubborn), READY_TIMEOUT).unwrap();
        assert_eq!(port, 5);
        let pid = core.pid();
        let started = Instant::now();
        core.stop();
        assert!(started.elapsed() < Duration::from_secs(6), "{:?}", started.elapsed());
        assert!(!alive(pid));

        let polite = "import json,sys\nprint(json.dumps({'ready': True, 'port': 6}), flush=True)\nsys.stdin.read()";
        let (core, _) = Core::spawn(fake(polite), READY_TIMEOUT).unwrap();
        let pid = core.pid();
        let started = Instant::now();
        core.stop();
        assert!(started.elapsed() < Duration::from_secs(1), "{:?}", started.elapsed());
        assert!(!alive(pid));
    }

    #[test]
    fn ready_timeout_kills_the_child() {
        let silent = "import time\ntime.sleep(60)";
        let started = Instant::now();
        let err = Core::spawn(fake(silent), Duration::from_millis(500)).err().unwrap();
        assert!(started.elapsed() < Duration::from_secs(5));
        assert!(err.message.contains("did not start"), "{}", err.message);
    }

    #[test]
    fn spawn_handles_unicode_paths() {
        let data = scratch("unicode").join("Jörg Smith/data");
        let mut paths = CorePaths::dev(&repo(), &data);
        paths.python = PathBuf::from(python());
        let (core, port) = Core::start(&paths).unwrap_or_else(|e| panic!("{} {:?}", e.message, e.tail));
        assert!(port > 0);
        assert!(data.is_dir());
        core.stop();
    }

    #[test]
    fn failure_tail_shows_core_message() {
        use std::os::unix::fs::PermissionsExt;
        let locked = scratch("locked");
        std::fs::set_permissions(&locked, std::fs::Permissions::from_mode(0o500)).unwrap();
        let mut paths = CorePaths::dev(&repo(), &locked.join("data"));
        paths.python = PathBuf::from(python());
        let result = Core::start(&paths);
        std::fs::set_permissions(&locked, std::fs::Permissions::from_mode(0o700)).unwrap();
        let err = result.err().expect("start must fail");
        assert!(err.tail.iter().any(|l| l.contains("Could not start")), "{:?}", err.tail);
    }

    #[test]
    fn stderr_is_redacted_in_tail() {
        let noisy = "import json,sys\nprint('SN: AK7001234 joined', file=sys.stderr, flush=True)\nprint(json.dumps({'ready': True, 'port': 7}), flush=True)\nsys.stdin.read()";
        let (core, _) = Core::spawn(fake(noisy), READY_TIMEOUT).unwrap();
        let deadline = Instant::now() + Duration::from_secs(2);
        while core.tail().is_empty() && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(20));
        }
        assert_eq!(core.tail(), vec!["SN:[removed] joined".to_string()]);
        core.stop();
    }
}
