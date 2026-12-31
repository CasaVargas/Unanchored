//! Runs the Python core as a child process and watches it.
//!
//! Arguments go to the child as a vector, never through a shell. The core binds
//! 127.0.0.1 only and stops by itself when its standard input closes.

use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Read};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use crate::redact;
use crate::tree::{self, Tree};

pub const READY_TIMEOUT: Duration = Duration::from_secs(20);
pub const STOP_GRACE: Duration = Duration::from_secs(5);
pub const TAIL_LINES: usize = 50;
/// The longest line kept in the tail, in bytes.
pub const LINE_MAX: usize = 4096;
/// The core's usual port. Page settings and the slicer's upload address depend on it,
/// so it stays the same between launches. The core takes a free one if it is in use.
const PORT: &str = "4472";
/// Python's name on the PATH. The Windows installer has no python3.exe.
const PATH_PYTHON: &str = if cfg!(windows) { "python" } else { "python3" };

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
    /// The packaged app: everything comes from its resources folder
    /// (`Contents/Resources` on macOS, the install folder on Windows,
    /// `usr/lib/Unanchored` on Linux).
    pub fn bundled(resources: &Path, data: &Path) -> Self {
        CorePaths {
            python: resources.join(if cfg!(windows) { "python/python.exe" } else { "python/bin/python3" }),
            core: resources.join("core"),
            bin: Some(resources.join("bin")),
            data: data.to_path_buf(),
        }
    }

    /// `tauri dev`: the repo checkout and UNANCHORED_DEV_PYTHON (or Python on the PATH).
    pub fn dev(repo: &Path, data: &Path) -> Self {
        CorePaths {
            python: PathBuf::from(
                std::env::var_os("UNANCHORED_DEV_PYTHON").unwrap_or_else(|| PATH_PYTHON.into()),
            ),
            core: repo.to_path_buf(),
            bin: None,
            data: data.to_path_buf(),
        }
    }

    pub fn command(&self) -> Command {
        let mut cmd = Command::new(&self.python);
        #[cfg(target_os = "linux")]
        crate::appimage::clean(&mut cmd);
        // UTF-8 mode: without it Python reads and writes files in Windows' ANSI code page.
        cmd.args(["-B", "-E", "-s", "-X", "utf8"])
            .arg(self.core.join("tools/serve.py"))
            .args(["--exit-with-stdin", "--bind", "127.0.0.1", "--port", PORT, "--or-free-port", "--data"])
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
    /// Keeps at most LINE_MAX bytes of the line, cut on a character boundary.
    pub fn push(&mut self, mut line: String) {
        if line.len() > LINE_MAX {
            let mut cut = LINE_MAX;
            while !line.is_char_boundary(cut) {
                cut -= 1;
            }
            line.truncate(cut);
            line.push('…');
        }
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
    /// The core and everything it started (FFmpeg, Mosquitto).
    tree: Tree,
    stdin: Option<ChildStdin>,
    ring: Arc<Mutex<Ring>>,
    readers: Vec<JoinHandle<()>>,
}

/// Reads lines (lossy UTF-8) until EOF and hands each to `each`. Holds at most
/// 2 × LINE_MAX bytes of one line; the rest of a longer line is dropped.
fn read_lines(stream: impl Read, mut each: impl FnMut(String)) {
    let mut reader = BufReader::new(stream);
    let mut line = Vec::new();
    loop {
        let (used, end) = match reader.fill_buf() {
            Ok([]) | Err(_) => break,
            Ok(chunk) => match chunk.iter().position(|b| *b == b'\n') {
                Some(i) => {
                    keep(&mut line, &chunk[..i]);
                    (i + 1, true)
                }
                None => {
                    keep(&mut line, chunk);
                    (chunk.len(), false)
                }
            },
        };
        reader.consume(used);
        if end {
            each(String::from_utf8_lossy(&line).trim_end_matches('\r').to_string());
            line.clear();
        }
    }
    if !line.is_empty() {
        each(String::from_utf8_lossy(&line).to_string());
    }
}

fn keep(line: &mut Vec<u8>, bytes: &[u8]) {
    let room = (2 * LINE_MAX).saturating_sub(line.len());
    line.extend_from_slice(&bytes[..bytes.len().min(room)]);
}

fn push(ring: &Mutex<Ring>, line: &str) {
    if let Ok(mut ring) = ring.lock() {
        ring.push(redact::line(line));
    }
}

/// How the wait for the ready line ended.
#[derive(Debug, PartialEq, Eq)]
pub enum Ready {
    Port(u16),
    TimedOut,
    /// stdout closed first: the core is exiting (or misbehaving).
    Closed,
}

impl Core {
    pub fn start(paths: &CorePaths) -> Result<(Core, u16), StartError> {
        Core::spawn(paths.command(), READY_TIMEOUT)
    }

    /// Spawns `cmd` and waits up to `timeout` for the ready line.
    pub fn spawn(cmd: Command, timeout: Duration) -> Result<(Core, u16), StartError> {
        let (core, ready) = Core::launch(cmd)?;
        match Core::wait_ready(&ready, timeout) {
            Ready::Port(port) => Ok((core, port)),
            outcome => Err(core.abort(outcome, timeout)),
        }
    }

    /// Spawns `cmd` in its own process tree with piped stdio. The receiver gets
    /// the port from the ready line. Keep the Core where quitting can reach it.
    pub fn launch(mut cmd: Command) -> Result<(Core, Receiver<u16>), StartError> {
        cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());
        tree::prepare(&mut cmd);
        let failed = |e: std::io::Error| StartError {
            message: format!("Could not run the bundled Python: {}", redact::line(&e.to_string())),
            tail: Vec::new(),
        };
        let mut child = cmd.spawn().map_err(failed)?;
        let tree = Tree::of(&child).map_err(|e| {
            let _ = child.kill();
            let _ = child.wait();
            failed(e)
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
        let core = Core { stdin: child.stdin.take(), child, tree, ring, readers: vec![err_reader, out_reader] };
        Ok((core, ready_rx))
    }

    /// Waits for the ready line. Needs no lock on the Core.
    pub fn wait_ready(ready: &Receiver<u16>, timeout: Duration) -> Ready {
        match ready.recv_timeout(timeout) {
            Ok(port) => Ready::Port(port),
            Err(RecvTimeoutError::Timeout) => Ready::TimedOut,
            Err(RecvTimeoutError::Disconnected) => Ready::Closed,
        }
    }

    /// Ends a start that did not become ready and says why, with the tail.
    pub fn abort(mut self, outcome: Ready, timeout: Duration) -> StartError {
        let message = match outcome {
            Ready::TimedOut => {
                self.halt(Duration::ZERO);
                format!("Unanchored did not start within {} seconds.", timeout.as_secs_f32().round())
            }
            // Usually already exiting. A core that closed stdout but keeps running is
            // given the normal grace period, then killed.
            _ => stopped(self.halt(STOP_GRACE)),
        };
        self.drain();
        StartError { message, tail: self.tail() }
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
            Err(_) => {
                self.halt(Duration::ZERO);
                Some(stopped(None))
            }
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

    /// Closes stdin, waits up to `grace` for a clean exit, then kills the core's
    /// whole process tree (FFmpeg, Mosquitto) and reaps it. Returns the exit code.
    fn halt(&mut self, grace: Duration) -> Option<i32> {
        drop(self.stdin.take());
        let deadline = Instant::now() + grace;
        loop {
            match self.child.try_wait() {
                Ok(Some(status)) => return status.code(),
                Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(25)),
                _ => break,
            }
        }
        self.tree.kill();
        let _ = self.child.kill();
        self.child.wait().ok().and_then(|s| s.code())
    }

    /// Closes stdin (the core shuts down cleanly), waits STOP_GRACE, then kills.
    pub fn stop(mut self) {
        self.halt(STOP_GRACE);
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
    use crate::tree::alive;
    use std::time::Instant;

    fn python() -> String {
        std::env::var("UNANCHORED_DEV_PYTHON").unwrap_or_else(|_| {
            let brew = "/opt/homebrew/bin/python3.12";
            if Path::new(brew).exists() { brew.into() } else { PATH_PYTHON.into() }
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

    // Windows has no folder modes. tests/test_serve.py covers the message itself.
    #[cfg(unix)]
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
    fn stop_during_start_kills_the_child() {
        let silent = "import time\ntime.sleep(60)";
        let (core, ready) = Core::launch(fake(silent)).unwrap();
        let pid = core.pid();
        let waiter = std::thread::spawn(move || ready.recv_timeout(READY_TIMEOUT));
        std::thread::sleep(Duration::from_millis(300));
        let started = Instant::now();
        core.stop();
        assert!(started.elapsed() < Duration::from_secs(6));
        assert!(!alive(pid));
        assert!(waiter.join().unwrap().is_err(), "no ready line after stop");
    }

    #[test]
    fn forced_stop_kills_the_process_tree() {
        let parent = "import json,subprocess,sys,time\n\
            p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n\
            print(p.pid, file=sys.stderr, flush=True)\n\
            print(json.dumps({'ready': True, 'port': 8}), flush=True)\n\
            time.sleep(60)";
        let (core, _) = Core::spawn(fake(parent), READY_TIMEOUT).unwrap();
        let deadline = Instant::now() + Duration::from_secs(2);
        while core.tail().is_empty() && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(20));
        }
        let grandchild: u32 = core.tail()[0].trim().parse().unwrap();
        assert!(alive(grandchild));
        core.stop();
        std::thread::sleep(Duration::from_millis(200));
        assert!(!alive(grandchild), "FFmpeg-like grandchild must die with the core");
    }

    #[test]
    fn closed_stdout_without_exit_is_bounded() {
        let sneaky = "import os,time\nos.close(1)\ntime.sleep(60)";
        let started = Instant::now();
        let err = Core::spawn(fake(sneaky), READY_TIMEOUT).err().unwrap();
        assert!(started.elapsed() < STOP_GRACE + Duration::from_secs(3), "{:?}", started.elapsed());
        assert!(err.message.contains("stopped"), "{}", err.message);
    }

    #[test]
    fn long_lines_are_capped() {
        let mut ring = Ring::new();
        ring.push("x ".repeat(10_000));
        ring.push("é".repeat(5_000));
        for line in ring.lines() {
            assert!(line.len() <= LINE_MAX + 3, "{}", line.len());
            assert!(line.ends_with('…'));
        }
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
