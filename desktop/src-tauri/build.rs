use std::path::Path;

#[path = "src/stage.rs"]
mod stage;

use stage::Plan;

/// The packaging step fills desktop/build/stage. A debug build without it (cargo test,
/// `tauri dev`) leaves the resources out and runs from the repo checkout. A release
/// build refuses an incomplete stage.
fn main() {
    println!("cargo:rerun-if-changed=../build/stage");
    println!("cargo:rerun-if-changed=src/stage.rs");
    let profile = std::env::var("PROFILE").unwrap_or_default();
    // The target, not this machine: the shell can be cross-checked from another system.
    let windows = std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows");
    match stage::plan(Path::new("../build/stage"), &profile, windows) {
        Plan::Bundle => {}
        Plan::Refuse(message) => panic!("{message}"),
        Plan::Dev => {
            println!("cargo:warning=desktop/build/stage is not complete; debug build without bundled resources (dev mode)");
            let mut patch: serde_json::Value = std::env::var("TAURI_CONFIG")
                .ok()
                .and_then(|s| serde_json::from_str(&s).ok())
                .unwrap_or_else(|| serde_json::json!({}));
            patch["bundle"]["resources"] = serde_json::Value::Null;
            std::env::set_var("TAURI_CONFIG", patch.to_string());
        }
    }
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(
            tauri_build::AppManifest::new().commands(&["core_state", "restart_core"]),
        ),
    )
    .expect("tauri build step failed");
}
