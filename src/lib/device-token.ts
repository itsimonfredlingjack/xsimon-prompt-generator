/**
 * Short-lived backend session tokens for the webview.
 *
 * The long-lived device credential is NEVER loaded into JavaScript.
 * On desktop, Rust exchanges it for a session token via create_backend_session.
 *
 * Browser-only: session exchange is unavailable without Tauri (no device
 * credential path). There is no sessionStorage fallback for the device secret.
 */

import { invoke } from "@tauri-apps/api/core";
import { isDesktop } from "@/lib/platform";

export type BackendSession = {
  access_token: string;
  expires_at: string;
  expires_in: number;
};

let cachedSession: BackendSession | null | undefined;
let inflight: Promise<BackendSession | null> | null = null;

function sessionStillValid(s: BackendSession): boolean {
  // Prefer expires_in clock from mint time is not stored; use expires_at if ISO
  if (s.expires_at) {
    const t = Date.parse(s.expires_at);
    if (!Number.isNaN(t)) return t - Date.now() > 60_000;
  }
  // If Rust returned only expires_in on cache hit, treat as valid while cached
  return !!(s.access_token && s.expires_in > 60);
}

/**
 * Obtain a short-lived session token (never the device credential).
 */
export async function getSessionToken(force = false): Promise<string | null> {
  if (!force && cachedSession !== undefined && cachedSession && sessionStillValid(cachedSession)) {
    return cachedSession.access_token;
  }

  if (!isDesktop()) {
    // Development without Tauri: no device credential may enter the browser.
    // Set VITE_ALLOW_BROWSER_DEV_SESSION only for local non-desktop debugging
    // of UI shells that talk to a backend which already trusts another agent.
    if (import.meta.env.VITE_ALLOW_BROWSER_DEV_SESSION === "true") {
      const dev = import.meta.env.VITE_DEV_SESSION_TOKEN as string | undefined;
      cachedSession = dev
        ? { access_token: dev, expires_at: "", expires_in: 3600 }
        : null;
      return cachedSession?.access_token ?? null;
    }
    cachedSession = null;
    return null;
  }

  if (!inflight) {
    inflight = (async () => {
      try {
        const session = await invoke<BackendSession>("create_backend_session", {
          force,
        });
        if (!session?.access_token) {
          cachedSession = null;
          return null;
        }
        cachedSession = session;
        return session;
      } catch (e) {
        cachedSession = null;
        // Preserve error message for AuthContext (never log token values).
        const msg = e instanceof Error ? e.message : String(e);
        throw new Error(msg || "create_backend_session failed");
      } finally {
        inflight = null;
      }
    })();
  }

  const s = await inflight;
  return s?.access_token ?? null;
}

/** @deprecated name kept for call sites; returns session token only */
export async function getDeviceToken(): Promise<string | null> {
  return getSessionToken(false);
}

export function clearDeviceTokenCache(): void {
  cachedSession = undefined;
  inflight = null;
  if (isDesktop()) {
    void invoke("clear_backend_session").catch(() => {
      /* ignore */
    });
  }
}

export async function authHeaders(
  extra: Record<string, string> = {},
): Promise<Record<string, string>> {
  const token = await getSessionToken(false);
  const headers: Record<string, string> = { ...extra };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

export async function hasDeviceCredential(): Promise<boolean> {
  if (!isDesktop()) return false;
  try {
    return await invoke<boolean>("has_device_credential");
  } catch {
    return false;
  }
}
