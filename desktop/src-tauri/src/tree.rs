//! The core and the programs it starts (FFmpeg, Mosquitto), ended together.
//!
//! macOS and Linux: the core leads its own process group. Windows: the core is in a job
//! object that ends everything in it when the app closes it, or crashes.

use std::io;
use std::process::{Child, Command};

#[cfg(unix)]
mod os {
    use super::*;
    use std::os::unix::process::CommandExt;

    pub struct Tree(u32);

    /// Call before spawning.
    pub fn prepare(cmd: &mut Command) {
        cmd.process_group(0);
    }

    impl Tree {
        pub fn of(child: &Child) -> io::Result<Tree> {
            Ok(Tree(child.id()))
        }

        /// Call only while the core is not reaped, so its id cannot have been reused.
        pub fn kill(&self) {
            if let Ok(pgid) = libc::pid_t::try_from(self.0) {
                // SAFETY: plain syscall; the group is ours (process_group(0) at spawn).
                unsafe { libc::killpg(pgid, libc::SIGKILL) };
            }
        }
    }
}

#[cfg(windows)]
mod os {
    use super::*;
    use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
    use std::os::windows::process::CommandExt;
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows_sys::Win32::System::Threading::CREATE_NO_WINDOW;

    /// The only handle to the job, and children do not inherit it, so when it
    /// closes Windows ends whatever is left in the job.
    pub struct Tree(OwnedHandle);

    /// Call before spawning. Python is a console program: without this a
    /// console window opens next to the app. Its children share the hidden console.
    pub fn prepare(cmd: &mut Command) {
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    fn check(ok: i32) -> io::Result<()> {
        if ok == 0 { Err(io::Error::last_os_error()) } else { Ok(()) }
    }

    impl Tree {
        /// Programs the core starts from now on join the job by themselves.
        pub fn of(child: &Child) -> io::Result<Tree> {
            // SAFETY: plain calls. `job` is checked before it is owned, `limits` is a
            // plain C struct that is valid as zeros, and the child's handle is open.
            unsafe {
                let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if job.is_null() {
                    return Err(io::Error::last_os_error());
                }
                let tree = Tree(OwnedHandle::from_raw_handle(job));
                let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
                limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                check(SetInformationJobObject(
                    job,
                    JobObjectExtendedLimitInformation,
                    std::ptr::from_ref(&limits).cast(),
                    std::mem::size_of_val(&limits) as u32,
                ))?;
                check(AssignProcessToJobObject(job, child.as_raw_handle()))?;
                Ok(tree)
            }
        }

        pub fn kill(&self) {
            // SAFETY: plain call on a handle this struct owns.
            unsafe { TerminateJobObject(self.0.as_raw_handle(), 1) };
        }
    }
}

pub use os::{prepare, Tree};

/// Is this process running? For tests.
#[cfg(test)]
pub fn alive(pid: u32) -> bool {
    #[cfg(unix)]
    return Command::new("kill")
        .args(["-0", &pid.to_string()])
        .stderr(std::process::Stdio::null())
        .status()
        .is_ok_and(|s| s.success());
    #[cfg(windows)]
    return Command::new("tasklist")
        .args(["/NH", "/FO", "CSV", "/FI", &format!("PID eq {pid}")])
        .output()
        .is_ok_and(|o| String::from_utf8_lossy(&o.stdout).contains(&format!("\"{pid}\"")));
}
