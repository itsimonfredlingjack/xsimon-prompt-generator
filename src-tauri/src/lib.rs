// Tauri v2 entry point. Device credential stays inside the Rust process.
// The webview only ever receives short-lived backend session tokens.

use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Duration, Instant};

struct SessionCache {
    access_token: String,
    expires_at: Instant,
}

struct AppState {
    session: Mutex<Option<SessionCache>>,
}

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
/// Never exposed to the webview.
fn device_token_path() -> PathBuf {
    if let Ok(p) = std::env::var("XSIMON_DEVICE_TOKEN_FILE") {
        if !p.is_empty() {
            return PathBuf::from(p);
        }
    }
    xdg_config_home().join("xsimon-agent").join("device-token")
}

fn read_device_token() -> Result<String, String> {
    let path = device_token_path();
    let raw = fs::read_to_string(&path).map_err(|_| {
        format!(
            "Device credential not found at {}. Create it with mode 600 (node scripts/setup-device-credential.mjs).",
            path.display()
        )
    })?;
    let token = raw.trim().to_string();
    if token.is_empty() {
        return Err("Device credential file is empty".into());
    }
    Ok(token)
}

fn backend_base_url() -> String {
    std::env::var("XSIMON_BACKEND_URL")
        .ok()
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "http://127.0.0.1:54321".to_string())
        .trim_end_matches('/')
        .to_string()
}

#[derive(Serialize, Deserialize, Clone)]
#[serde(rename_all = "camelCase")]
struct SessionInfo {
    access_token: String,
    expires_at: String,
    expires_in: u64,
}

#[derive(Deserialize)]
struct SessionResponse {
    access_token: String,
    expires_at: String,
    expires_in: u64,
}

/// Exchange the long-lived device credential (Rust-only) for a short-lived
/// session token the webview may use. The device credential never leaves Rust.
#[tauri::command]
async fn create_backend_session(
    state: tauri::State<'_, AppState>,
    force: Option<bool>,
) -> Result<SessionInfo, String> {
    let force = force.unwrap_or(false);

    if !force {
        if let Ok(guard) = state.session.lock() {
            if let Some(cached) = guard.as_ref() {
                // Refresh 60s before expiry
                if cached.expires_at > Instant::now() + Duration::from_secs(60) {
                    return Ok(SessionInfo {
                        access_token: cached.access_token.clone(),
                        expires_at: String::new(),
                        expires_in: cached
                            .expires_at
                            .saturating_duration_since(Instant::now())
                            .as_secs(),
                    });
                }
            }
        }
    }

    let device = read_device_token()?;
    let url = format!("{}/api/v1/session", backend_base_url());

    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(15))
        .build()
        .map_err(|e| format!("HTTP client error: {e}"))?;

    let res = client
        .post(&url)
        .header("Authorization", format!("Bearer {device}"))
        .header("Content-Type", "application/json")
        .body("{}")
        .send()
        .await
        .map_err(|e| {
            if e.is_connect() {
                "Cannot reach the local backend. Is the SSH tunnel up and is the Ubuntu backend running?".to_string()
            } else {
                format!("Session exchange failed: {e}")
            }
        })?;

    let status = res.status();
    let body = res
        .text()
        .await
        .map_err(|e| format!("Failed to read session response: {e}"))?;

    if !status.is_success() {
        // Never include device credential; body may say Unauthorized only
        return Err(format!(
            "Session exchange rejected (HTTP {}). {}",
            status.as_u16(),
            body.chars().take(200).collect::<String>()
        ));
    }

    let parsed: SessionResponse = serde_json::from_str(&body)
        .map_err(|e| format!("Invalid session response: {e}"))?;

    let expires_in = parsed.expires_in.max(60);
    let info = SessionInfo {
        access_token: parsed.access_token.clone(),
        expires_at: parsed.expires_at,
        expires_in,
    };

    if let Ok(mut guard) = state.session.lock() {
        *guard = Some(SessionCache {
            access_token: parsed.access_token,
            expires_at: Instant::now() + Duration::from_secs(expires_in),
        });
    }

    Ok(info)
}

/// Drop cached session (local). Does not require returning the device token.
#[tauri::command]
fn clear_backend_session(state: tauri::State<'_, AppState>) -> Result<(), String> {
    if let Ok(mut guard) = state.session.lock() {
        *guard = None;
    }
    Ok(())
}

/// Whether the device credential file is present (boolean only — no secret).
#[tauri::command]
fn has_device_credential() -> bool {
    read_device_token().is_ok()
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .manage(AppState {
            session: Mutex::new(None),
        })
        .invoke_handler(tauri::generate_handler![
            create_backend_session,
            clear_backend_session,
            has_device_credential
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
