use std::path::Path;

/// The packaging step fills desktop/build/stage. Until then (cargo test, `tauri dev`)
/// the resources are left out, so the shell builds and runs from the repo checkout.
fn main() {
    let stage = Path::new("../build/stage");
    println!("cargo:rerun-if-changed=../build/stage");
    let staged = ["core", "python", "bin", "licenses"].iter().all(|d| stage.join(d).is_dir());
    if !staged {
        println!("cargo:warning=desktop/build/stage is not complete; building without bundled resources (dev mode)");
        let mut patch: serde_json::Value = std::env::var("TAURI_CONFIG")
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_else(|| serde_json::json!({}));
        patch["bundle"]["resources"] = serde_json::Value::Null;
        std::env::set_var("TAURI_CONFIG", patch.to_string());
    }
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(
            tauri_build::AppManifest::new().commands(&["core_state", "restart_core"]),
        ),
    )
    .expect("tauri build step failed");
}
