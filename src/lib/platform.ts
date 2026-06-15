/**
 * Runtime platform detection.
 *
 * Tauri v2 injects `window.__TAURI_INTERNALS__` into the webview before any app
 * code runs, so this is a safe, dependency-free check. It returns `false` on the
 * plain web build (e.g. the Lovable-hosted preview) and `true` inside the desktop
 * shell, which lets shared components branch on environment without importing the
 * Tauri API everywhere.
 */
export function isDesktop(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}
