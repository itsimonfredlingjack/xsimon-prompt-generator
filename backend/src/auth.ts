/**
 * Private device credential auth between Fedora Tauri and Ubuntu backend.
 * Never logs the credential value.
 */

import { timingSafeEqual } from "node:crypto";
import { deviceTokenPath } from "./paths.ts";

let cachedToken: string | null | undefined;

function readTokenFromFile(): string | null {
  const path = deviceTokenPath();
  try {
    const raw = Deno.readTextFileSync(path).trim();
    return raw.length > 0 ? raw : null;
  } catch {
    return null;
  }
}

/** Load device token from env or config file. Env wins. */
export function loadDeviceToken(): string | null {
  if (cachedToken !== undefined) return cachedToken;
  const fromEnv = Deno.env.get("XSIMON_DEVICE_TOKEN")?.trim();
  if (fromEnv) {
    cachedToken = fromEnv;
    return cachedToken;
  }
  cachedToken = readTokenFromFile();
  return cachedToken;
}

/** Clear cache (tests only). */
export function clearTokenCache(): void {
  cachedToken = undefined;
}

function safeEqual(a: string, b: string): boolean {
  const ab = new TextEncoder().encode(a);
  const bb = new TextEncoder().encode(b);
  if (ab.length !== bb.length) {
    // Still do a compare of equal-length buffers to reduce timing leaks.
    const dummy = new Uint8Array(ab.length);
    timingSafeEqual(ab, dummy);
    return false;
  }
  return timingSafeEqual(ab, bb);
}

export type AuthResult =
  | { ok: true; userId: string }
  | { ok: false; status: number; error: string };

/**
 * Validate Authorization: Bearer <device-token>.
 * Single-user local app — any valid token maps to the local user.
 */
export function authenticateRequest(req: Request): AuthResult {
  const expected = loadDeviceToken();
  if (!expected) {
    return {
      ok: false,
      status: 503,
      error: "Backend device token is not configured",
    };
  }

  const header = req.headers.get("Authorization") ?? req.headers.get("authorization");
  if (!header) {
    return { ok: false, status: 401, error: "Unauthorized" };
  }

  const m = header.match(/^Bearer\s+(.+)$/i);
  if (!m) {
    return { ok: false, status: 401, error: "Unauthorized" };
  }

  const provided = m[1].trim();
  if (!provided || !safeEqual(provided, expected)) {
    return { ok: false, status: 401, error: "Unauthorized" };
  }

  return { ok: true, userId: "local" };
}

export function unauthorizedResponse(
  corsHeaders: Record<string, string>,
  status = 401,
  error = "Unauthorized",
): Response {
  return new Response(JSON.stringify({ error }), {
    status,
    headers: { ...corsHeaders, "Content-Type": "application/json" },
  });
}
