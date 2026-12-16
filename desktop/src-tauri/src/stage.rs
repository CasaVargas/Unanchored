//! Is desktop/build/stage complete? Shared by build.rs and the unit tests.

use std::path::Path;

/// Files and folders a packaged app cannot run without.
pub const REQUIRED: [&str; 5] =
    ["core/tools/serve.py", "python/bin/python3", "bin/mosquitto", "bin/ffmpeg", "licenses/"];

#[derive(Debug, PartialEq, Eq)]
pub enum Plan {
    /// Bundle the staged resources.
    Bundle,
    /// Debug build without a stage: run from the repo checkout.
    Dev,
    /// Release build with an incomplete stage: stop the build.
    Refuse(String),
}

pub fn missing(stage: &Path) -> Vec<&'static str> {
    REQUIRED
        .iter()
        .copied()
        .filter(|item| match item.strip_suffix('/') {
            Some(dir) => !stage.join(dir).is_dir(),
            None => !stage.join(item).is_file(),
        })
        .collect()
}

/// `profile` is Cargo's PROFILE: "release" or "debug".
pub fn plan(stage: &Path, profile: &str) -> Plan {
    let missing = missing(stage);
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
        let stage = std::env::temp_dir().join(format!("unanchored-stage-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&stage);
        for dir in ["core", "python", "bin", "licenses"] {
            std::fs::create_dir_all(stage.join(dir)).unwrap();
        }
        // four empty folders are not a stage
        assert_eq!(missing(&stage).len(), 4);
        assert_eq!(plan(&stage, "debug"), Plan::Dev);
        match plan(&stage, "release") {
            Plan::Refuse(message) => {
                assert!(message.contains("bin/ffmpeg"), "{message}");
                assert!(message.contains("core/tools/serve.py"), "{message}");
            }
            other => panic!("{other:?}"),
        }
        for file in ["core/tools/serve.py", "python/bin/python3", "bin/mosquitto", "bin/ffmpeg"] {
            let path = stage.join(file);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(path, b"x").unwrap();
        }
        assert!(missing(&stage).is_empty());
        assert_eq!(plan(&stage, "release"), Plan::Bundle);
        assert_eq!(plan(&stage, "debug"), Plan::Bundle);
        std::fs::remove_dir_all(stage.join("licenses")).unwrap();
        assert_eq!(missing(&stage), vec!["licenses/"]);
        assert!(matches!(plan(&stage, "release"), Plan::Refuse(_)));
        let _ = std::fs::remove_dir_all(&stage);
    }
}
