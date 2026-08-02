// Tauri v2 entry point. Kept in lib.rs (not main.rs) so the same `run()` works
// for desktop and any future mobile target.

use std::fs;
use std::path::PathBuf;

/// Resolve XDG config dir: $XDG_CONFIG_HOME or ~/.config
fn xdg_config_home() -> PathBuf {
    if let Ok(p) = std::env::var("XDG_CONFIG_HOME") {
        if !p.is_empty() {
            return PathBuf::from(p);
        }
    }
    dirs::home_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join(".config")
}

/// Path to the private device credential (mode 600 expected).
fn device_token_path() -> PathBuf {
    if let Ok(p) = std::env::var("XSIMON_DEVICE_TOKEN_FILE") {
        if !p.is_empty() {
            return PathBuf::from(p);
        }
    }
    xdg_config_home().join("xsimon-agent").join("device-token")
}

/// Read the shared device token for backend Authorization headers.
/// Never logs the token value.
#[tauri::command]
fn get_device_token() -> Result<String, String> {
    let path = device_token_path();
    let raw = fs::read_to_string(&path).map_err(|_| {
        format!(
            "Device credential not found at {}. Create it with mode 600.",
            path.display()
        )
    })?;
    let token = raw.trim().to_string();
    if token.is_empty() {
        return Err("Device credential file is empty".into());
    }
    Ok(token)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![get_device_token])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
