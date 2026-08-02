/**
 * Load the private device credential for backend auth.
 * In the Tauri shell this is read from XDG config via a Rust command.
 * Never place the token in Vite env vars or the JS bundle.
 */

import { invoke } from "@tauri-apps/api/core";
import { isDesktop } from "@/lib/platform";

let cached: string | null | undefined;

/**
 * Returns the device token, or null if unavailable.
 * Does not log the value.
 */
export async function getDeviceToken(): Promise<string | null> {
  if (cached !== undefined) return cached;

  if (isDesktop()) {
    try {
      const token = await invoke<string>("get_device_token");
      cached = token && token.length > 0 ? token : null;
      return cached;
    } catch {
      cached = null;
      return null;
    }
  }

  // Browser-only local dev: optional file is not readable from the webview.
  // Allow a non-bundled runtime override via sessionStorage for manual testing.
  try {
    const fromSession = sessionStorage.getItem("xsimon_device_token");
    cached = fromSession && fromSession.length > 0 ? fromSession : null;
  } catch {
    cached = null;
  }
  return cached;
}

export function clearDeviceTokenCache(): void {
  cached = undefined;
}

export async function authHeaders(
  extra: Record<string, string> = {},
): Promise<Record<string, string>> {
  const token = await getDeviceToken();
  const headers: Record<string, string> = { ...extra };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}
