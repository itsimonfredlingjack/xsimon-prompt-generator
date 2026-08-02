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
/** Coalesce concurrent 401-driven remints. */
let remintInflight: Promise<string | null> | null = null;

function sessionStillValid(s: BackendSession): boolean {
  if (s.expires_at) {
    const t = Date.parse(s.expires_at);
    if (!Number.isNaN(t)) return t - Date.now() > 60_000;
  }
  // expires_at must be present from Rust; if missing, treat as expired so we remint.
  return false;
}

/**
 * Obtain a short-lived session token (never the device credential).
 * @param force when true, discard local cache and mint (or remint) via Rust.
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
        ? {
            access_token: dev,
            expires_at: new Date(Date.now() + 3600_000).toISOString(),
            expires_in: 3600,
          }
        : null;
      return cachedSession?.access_token ?? null;
    }
    cachedSession = null;
    return null;
  }

  if (force) {
    cachedSession = undefined;
  }

  if (!inflight) {
    inflight = (async () => {
      try {
        const session = await invoke<BackendSession>("create_backend_session", {
          force: force || undefined,
        });
        if (!session?.access_token) {
          cachedSession = null;
          return null;
        }
        // Require accurate expiry; if Rust omitted it, synthesize from expires_in.
        if (!session.expires_at) {
          const sec = Math.max(60, Number(session.expires_in) || 3600);
          session.expires_at = new Date(Date.now() + sec * 1000).toISOString();
        }
        cachedSession = session;
        return session;
      } catch (e) {
        cachedSession = null;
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

/**
 * After a 401: clear caches, mint once (coalesced), return new token or null.
 * Does not itself call APIs — callers retry the original request once.
 */
export async function remintSessionAfter401(): Promise<string | null> {
  if (remintInflight) return remintInflight;
  remintInflight = (async () => {
    try {
      cachedSession = undefined;
      if (isDesktop()) {
        try {
          await invoke("clear_backend_session");
        } catch {
          /* ignore */
        }
      }
      return await getSessionToken(true);
    } catch {
      return null;
    } finally {
      remintInflight = null;
    }
  })();
  return remintInflight;
}

/** @deprecated name kept for call sites; returns session token only */
export async function getDeviceToken(): Promise<string | null> {
  return getSessionToken(false);
}

export function clearDeviceTokenCache(): void {
  cachedSession = undefined;
  inflight = null;
  remintInflight = null;
  if (isDesktop()) {
    void invoke("clear_backend_session").catch(() => {
      /* ignore */
    });
  }
}

export async function authHeaders(
  extra: Record<string, string> = {},
  force = false,
): Promise<Record<string, string>> {
  const token = await getSessionToken(force);
  const headers: Record<string, string> = { ...extra };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

/**
 * fetch wrapper: on 401, remint session once and retry exactly once.
 * Prevents infinite retry loops (single remint + single retry).
 */
export async function authenticatedFetch(
  input: RequestInfo | URL,
  init?: RequestInit,
  retried = false,
): Promise<Response> {
  const baseHeaders = new Headers(init?.headers);
  // If caller did not set Authorization, attach current session.
  if (!baseHeaders.has("Authorization")) {
    const token = await getSessionToken(false);
    if (token) baseHeaders.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(input, { ...init, headers: baseHeaders });

  if (res.status !== 401 || retried) {
    return res;
  }

  const token = await remintSessionAfter401();
  if (!token) {
    return res;
  }

  const retryHeaders = new Headers(init?.headers);
  retryHeaders.set("Authorization", `Bearer ${token}`);
  // Body may be a stream consumed once; only retry when body is safe to resend.
  const body = init?.body;
  if (
    body != null &&
    typeof body !== "string" &&
    !(body instanceof Blob) &&
    !(body instanceof ArrayBuffer) &&
    !ArrayBuffer.isView(body) &&
    !(body instanceof URLSearchParams) &&
    !(body instanceof FormData)
  ) {
    // ReadableStream cannot be rewound — surface original 401.
    return res;
  }

  return authenticatedFetch(input, { ...init, headers: retryHeaders }, true);
}

export async function hasDeviceCredential(): Promise<boolean> {
  if (!isDesktop()) return false;
  try {
    return await invoke<boolean>("has_device_credential");
  } catch {
    return false;
  }
}
