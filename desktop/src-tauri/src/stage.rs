//! Is desktop/build/stage complete? Shared by build.rs and the unit tests.

use std::path::Path;

/// Files and folders a packaged app cannot run without, for a Windows app or any other.
pub const fn required(windows: bool) -> [&'static str; 5] {
    if windows {
        ["core/tools/serve.py", "python/python.exe", "bin/mosquitto.exe", "bin/ffmpeg.exe", "licenses/"]
    } else {
        ["core/tools/serve.py", "python/bin/python3", "bin/mosquitto", "bin/ffmpeg", "licenses/"]
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum Plan {
    /// Bundle the staged resources.
    Bundle,
    /// Debug build without a stage: run from the repo checkout.
    Dev,
    /// Release build with an incomplete stage: stop the build.
    Refuse(String),
}

pub fn missing(stage: &Path, windows: bool) -> Vec<&'static str> {
    required(windows)
        .into_iter()
        .filter(|item| match item.strip_suffix('/') {
            Some(dir) => !stage.join(dir).is_dir(),
            None => !stage.join(item).is_file(),
        })
        .collect()
}

/// `profile` is Cargo's PROFILE: "release" or "debug".
pub fn plan(stage: &Path, profile: &str, windows: bool) -> Plan {
    let missing = missing(stage, windows);
    if missing.is_empty() {
        Plan::Bundle
    } else if profile == "release" {
        Plan::Refuse(format!(
            "desktop/build/stage is incomplete, missing: {}. Run the packaging steps before a release build.",
            missing.join(", ")
        ))
    } else {
        Plan::Dev
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn release_refuses_an_incomplete_stage() {
        for windows in [false, true] {
            refuses_an_incomplete_stage(windows);
        }
    }

    fn refuses_an_incomplete_stage(windows: bool) {
        let stage = std::env::temp_dir().join(format!("unanchored-stage-{}-{windows}", std::process::id()));
        let files = &required(windows)[..4];
        let _ = std::fs::remove_dir_all(&stage);
        for dir in ["core", "python", "bin", "licenses"] {
            std::fs::create_dir_all(stage.join(dir)).unwrap();
        }
        // four empty folders are not a stage
        assert_eq!(missing(&stage, windows).len(), 4);
        assert_eq!(plan(&stage, "debug", windows), Plan::Dev);
        match plan(&stage, "release", windows) {
            Plan::Refuse(message) => {
                assert!(message.contains(files[3]), "{message}");
                assert!(message.contains("core/tools/serve.py"), "{message}");
            }
            other => panic!("{other:?}"),
        }
        for file in files {
            let path = stage.join(file);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(path, b"x").unwrap();
        }
        assert!(missing(&stage, windows).is_empty());
        assert_eq!(plan(&stage, "release", windows), Plan::Bundle);
        assert_eq!(plan(&stage, "debug", windows), Plan::Bundle);
        std::fs::remove_dir_all(stage.join("licenses")).unwrap();
        assert_eq!(missing(&stage, windows), vec!["licenses/"]);
        assert!(matches!(plan(&stage, "release", windows), Plan::Refuse(_)));
        let _ = std::fs::remove_dir_all(&stage);
    }
}
