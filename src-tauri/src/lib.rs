// Tauri v2 entry point. Kept in lib.rs (not main.rs) so the same `run()` works
// for desktop and any future mobile target.
#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        // Lets the frontend open external URLs in the system browser — needed
        // later for the OAuth/"open in browser" flows (Task 2).
        .plugin(tauri_plugin_opener::init())
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
