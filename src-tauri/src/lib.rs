// Tauri v2 entry point. Device credential stays inside the Rust process.
// The webview only ever receives short-lived backend session tokens.

use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

struct SessionCache {
    access_token: String,
    /// Absolute wall-clock expiry (UNIX seconds).
    expires_at_unix: u64,
    /// ISO-8601 expiry returned by the backend (or derived).
    expires_at_iso: String,
    /// Monotonic deadline for local refresh decisions.
    expires_at_mono: Instant,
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
    xdg_config_home()
        .join("xsimon-prompt-generator")
        .join("device-token")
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
        .unwrap_or_else(|| "http://127.0.0.1:54322".to_string())
        .trim_end_matches('/')
        .to_string()
}

fn now_unix() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Parse backend expires_at ISO, or fall back to now + expires_in.
fn resolve_expiry(expires_at: &str, expires_in: u64) -> (u64, String) {
    if !expires_at.is_empty() {
        if let Ok(dt) = chrono_lite_parse_rfc3339(expires_at) {
            return (dt, expires_at.to_string());
        }
    }
    let unix = now_unix().saturating_add(expires_in.max(60));
    let iso = unix_to_rfc3339(unix);
    (unix, iso)
}

/// Minimal RFC3339 parser for `YYYY-MM-DDTHH:MM:SS[.fff]Z` (what the backend sends).
fn chrono_lite_parse_rfc3339(s: &str) -> Result<u64, ()> {
    // Prefer time crate-free parse via DateTime::parse isn't available without chrono;
    // use a tiny parser for our fixed backend format.
    let s = s.trim();
    if s.len() < 20 {
        return Err(());
    }
    let bytes = s.as_bytes();
    // 2024-01-15T12:34:56Z or with fractional seconds
    let year: u64 = std::str::from_utf8(&bytes[0..4])
        .ok()
        .and_then(|x| x.parse().ok())
        .ok_or(())?;
    let month: u64 = std::str::from_utf8(&bytes[5..7])
        .ok()
        .and_then(|x| x.parse().ok())
        .ok_or(())?;
    let day: u64 = std::str::from_utf8(&bytes[8..10])
        .ok()
        .and_then(|x| x.parse().ok())
        .ok_or(())?;
    let hour: u64 = std::str::from_utf8(&bytes[11..13])
        .ok()
        .and_then(|x| x.parse().ok())
        .ok_or(())?;
    let min: u64 = std::str::from_utf8(&bytes[14..16])
        .ok()
        .and_then(|x| x.parse().ok())
        .ok_or(())?;
    let sec: u64 = std::str::from_utf8(&bytes[17..19])
        .ok()
        .and_then(|x| x.parse().ok())
        .ok_or(())?;
    if !(1..=12).contains(&month) || !(1..=31).contains(&day) || hour > 23 || min > 59 || sec > 60
    {
        return Err(());
    }
    // Days from civil date (Howard Hinnant algorithm) → UNIX seconds.
    let y = if month <= 2 { year - 1 } else { year };
    let m = if month <= 2 { month + 9 } else { month - 3 };
    let era = y / 400;
    let yoe = y - era * 400;
    let doy = (153 * m + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = (era * 146097 + doe) as i64 - 719468;
    if days < 0 {
        return Err(());
    }
    Ok((days as u64) * 86400 + hour * 3600 + min * 60 + sec)
}

fn unix_to_rfc3339(unix: u64) -> String {
    let secs = unix;
    let days = (secs / 86400) as i64;
    let rem = secs % 86400;
    let hour = rem / 3600;
    let min = (rem % 3600) / 60;
    let sec = rem % 60;
    // Civil from days (Howard Hinnant)
    let z = days + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = (z - era * 146097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z",
        y, m, d, hour, min, sec
    )
}

/// Returned to the webview as snake_case JSON (matches BackendSession in TS).
#[derive(Serialize, Deserialize, Clone)]
struct SessionInfo {
    access_token: String,
    expires_at: String,
    expires_in: u64,
}

#[derive(Deserialize)]
struct SessionResponse {
    access_token: String,
    #[serde(default)]
    expires_at: String,
    expires_in: u64,
}

fn session_info_from_cache(cached: &SessionCache) -> SessionInfo {
    let remaining = cached
        .expires_at_unix
        .saturating_sub(now_unix())
        .max(0);
    // Prefer stored ISO; if somehow empty, derive from unix.
    let expires_at = if cached.expires_at_iso.is_empty() {
        unix_to_rfc3339(cached.expires_at_unix)
    } else {
        cached.expires_at_iso.clone()
    };
    SessionInfo {
        access_token: cached.access_token.clone(),
        expires_at,
        expires_in: remaining,
    }
}

/// Exchange the long-lived device credential (Rust-only) for a short-lived
/// session token the webview may use. The device credential never leaves Rust.
///
/// Always returns a non-empty `expires_at` ISO timestamp (fresh mint and cache hit).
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
                if cached.expires_at_mono > Instant::now() + Duration::from_secs(60)
                    && cached.expires_at_unix > now_unix() + 60
                {
                    return Ok(session_info_from_cache(cached));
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
    let (expires_at_unix, expires_at_iso) = resolve_expiry(&parsed.expires_at, expires_in);

    let info = SessionInfo {
        access_token: parsed.access_token.clone(),
        expires_at: expires_at_iso.clone(),
        expires_in: expires_at_unix.saturating_sub(now_unix()).max(1),
    };

    if let Ok(mut guard) = state.session.lock() {
        *guard = Some(SessionCache {
            access_token: parsed.access_token,
            expires_at_unix,
            expires_at_iso,
            expires_at_mono: Instant::now() + Duration::from_secs(expires_in),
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_and_format_rfc3339_roundtrip_hour() {
        let unix = chrono_lite_parse_rfc3339("2026-08-02T15:30:00Z").unwrap();
        let iso = unix_to_rfc3339(unix);
        assert_eq!(iso, "2026-08-02T15:30:00Z");
    }

    #[test]
    fn session_info_never_empty_expires_at() {
        let cached = SessionCache {
            access_token: "tok".into(),
            expires_at_unix: now_unix() + 3600,
            expires_at_iso: "2026-08-02T16:00:00Z".into(),
            expires_at_mono: Instant::now() + Duration::from_secs(3600),
        };
        let info = session_info_from_cache(&cached);
        assert!(!info.expires_at.is_empty());
        assert!(info.expires_in > 0);
    }

    #[test]
    fn resolve_expiry_derives_when_empty() {
        let (unix, iso) = resolve_expiry("", 120);
        assert!(unix > now_unix());
        assert!(iso.ends_with('Z'));
        assert!(!iso.is_empty());
    }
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
