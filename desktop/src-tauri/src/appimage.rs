//! Keeps the AppImage's own environment away from the programs the app starts.
//!
//! An AppImage's start script points LD_LIBRARY_PATH, PATH, PYTHONHOME, the GTK
//! folders and more into the AppImage. The window needs that. The core has its own
//! Python, and a browser, FFmpeg or CuraEngine must use the system's libraries.

use std::env;
use std::ffi::{OsStr, OsString};
use std::path::Path;
use std::process::Command;

/// Set by the AppImage for itself, with values that are not paths inside it.
const OWN: [&str; 6] = ["APPDIR", "APPIMAGE", "ARGV0", "OWD", "GDK_BACKEND", "GTK_THEME"];

/// Gives `cmd` the environment from before the AppImage started. No change outside one.
pub fn clean(cmd: &mut Command) {
    let Some(appdir) = env::var_os("APPDIR").filter(|d| Path::new(d).is_absolute()) else { return };
    for (name, value) in changes(Path::new(&appdir), env::vars_os()) {
        match value {
            Some(value) => cmd.env(name, value),
            None => cmd.env_remove(name),
        };
    }
}

/// The variables to change: without the entries inside `appdir`, or removed (None)
/// when nothing else is left.
fn changes(
    appdir: &Path,
    vars: impl Iterator<Item = (OsString, OsString)>,
) -> Vec<(OsString, Option<OsString>)> {
    let inside = |entry: &Path| entry.starts_with(appdir);
    vars.filter_map(|(name, value)| {
        if OWN.iter().any(|own| name == OsStr::new(own)) {
            return Some((name, None));
        }
        if !env::split_paths(&value).any(|entry| inside(&entry)) {
            return None;
        }
        // An empty entry would mean the current folder. The start script leaves some.
        let kept = env::split_paths(&value).filter(|e| !inside(e) && !e.as_os_str().is_empty());
        let kept = env::join_paths(kept).ok().filter(|kept| !kept.is_empty());
        Some((name, kept))
    })
    .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn run(vars: &[(&str, &str)]) -> Vec<(String, Option<String>)> {
        let vars = vars.iter().map(|(n, v)| (OsString::from(n), OsString::from(v)));
        let text = |s: OsString| s.into_string().unwrap();
        changes(Path::new("/tmp/.mount_Unanch"), vars).into_iter().map(|(n, v)| (text(n), v.map(text))).collect()
    }

    #[test]
    fn drops_only_what_points_into_the_appimage() {
        let got = run(&[
            ("PATH", "/tmp/.mount_Unanch/usr/bin:/tmp/.mount_Unanch//usr/sbin:/usr/local/bin:/usr/bin"),
            ("LD_LIBRARY_PATH", "/tmp/.mount_Unanch/usr/lib:/tmp/.mount_Unanch/usr/lib64:"),
            ("PYTHONHOME", "/tmp/.mount_Unanch/usr/"),
            ("XDG_DATA_DIRS", "/tmp/.mount_Unanch/usr/share:/usr/share"),
            ("GTK_THEME", "Adwaita:light"),
            ("APPDIR", "/tmp/.mount_Unanch"),
            ("HOME", "/home/someone"),
            ("OTHER", "/tmp/.mount_Unanchored/usr/lib"),
            ("LANG", "fr_FR.UTF-8"),
            ("EMPTY", ""),
        ]);
        let want: Vec<(String, Option<String>)> = [
            ("PATH", Some("/usr/local/bin:/usr/bin")),
            ("LD_LIBRARY_PATH", None),
            ("PYTHONHOME", None),
            ("XDG_DATA_DIRS", Some("/usr/share")),
            ("GTK_THEME", None),
            ("APPDIR", None),
        ]
        .map(|(n, v)| (n.to_string(), v.map(str::to_string)))
        .into();
        assert_eq!(got, want);
    }
}
