/**
 * Auth for the local xsimon Prompt Generator backend.
 *
 * - Long-lived device credential: only accepted on POST /api/v1/session
 *   (exchanged by the Tauri/Rust shell). Never required in the webview.
 * - Short-lived session tokens: used by the frontend for all other requests.
 * Never logs credential or session token values.
 */

import { randomBytes, timingSafeEqual, createHash } from "node:crypto";
import { deviceTokenPath } from "./paths.ts";

const SESSION_TTL_MS = Number(Deno.env.get("XSIMON_SESSION_TTL_MS") ?? 60 * 60 * 1000); // 1h
const SESSION_MAX = 32;

type SessionRecord = {
  tokenHash: string;
  userId: string;
  expiresAt: number;
  createdAt: number;
};

const sessions = new Map<string, SessionRecord>();

let cachedDeviceToken: string | null | undefined;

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
  if (cachedDeviceToken !== undefined) return cachedDeviceToken;
  const fromEnv = Deno.env.get("XSIMON_DEVICE_TOKEN")?.trim();
  if (fromEnv) {
    cachedDeviceToken = fromEnv;
    return cachedDeviceToken;
  }
  cachedDeviceToken = readTokenFromFile();
  return cachedDeviceToken;
}

/** Clear caches (tests only). */
export function clearTokenCache(): void {
  cachedDeviceToken = undefined;
  sessions.clear();
}

function safeEqual(a: string, b: string): boolean {
  const ab = new TextEncoder().encode(a);
  const bb = new TextEncoder().encode(b);
  if (ab.length !== bb.length) {
    const dummy = new Uint8Array(ab.length);
    timingSafeEqual(ab, dummy);
    return false;
  }
  return timingSafeEqual(ab, bb);
}

function hashToken(token: string): string {
  return createHash("sha256").update(token).digest("hex");
}

function pruneSessions(now = Date.now()): void {
  for (const [id, rec] of sessions) {
    if (rec.expiresAt <= now) sessions.delete(id);
  }
  // Cap concurrent sessions (single-user; drop oldest)
  if (sessions.size > SESSION_MAX) {
    const ordered = [...sessions.entries()].sort((a, b) => a[1].createdAt - b[1].createdAt);
    while (sessions.size > SESSION_MAX && ordered.length) {
      const [id] = ordered.shift()!;
      sessions.delete(id);
    }
  }
}

function extractBearer(req: Request): string | null {
  const header = req.headers.get("Authorization") ?? req.headers.get("authorization");
  if (!header) return null;
  const m = header.match(/^Bearer\s+(.+)$/i);
  return m ? m[1].trim() : null;
}

export function isDeviceCredential(provided: string): boolean {
  const expected = loadDeviceToken();
  if (!expected || !provided) return false;
  return safeEqual(provided, expected);
}

/**
 * Mint a short-lived session token. Caller must have already verified
 * the request presents the long-lived device credential.
 */
export function mintSession(userId = "local"): {
  access_token: string;
  token_type: "Bearer";
  expires_in: number;
  expires_at: string;
} {
  pruneSessions();
  const access_token = randomBytes(32).toString("base64url");
  const now = Date.now();
  const expiresAt = now + SESSION_TTL_MS;
  const id = randomBytes(8).toString("hex");
  sessions.set(id, {
    tokenHash: hashToken(access_token),
    userId,
    expiresAt,
    createdAt: now,
  });
  return {
    access_token,
    token_type: "Bearer",
    expires_in: Math.floor(SESSION_TTL_MS / 1000),
    expires_at: new Date(expiresAt).toISOString(),
  };
}

export function revokeSessionToken(token: string): boolean {
  const h = hashToken(token);
  for (const [id, rec] of sessions) {
    if (rec.tokenHash === h) {
      sessions.delete(id);
      return true;
    }
  }
  return false;
}

function findSession(token: string): SessionRecord | null {
  pruneSessions();
  const h = hashToken(token);
  for (const rec of sessions.values()) {
    if (rec.tokenHash === h && rec.expiresAt > Date.now()) return rec;
  }
  return null;
}

export type AuthResult =
  | { ok: true; userId: string; kind: "session" | "device" }
  | { ok: false; status: number; error: string };

/**
 * Authenticate an API/function request.
 * Accepts short-lived session tokens. Device credential is rejected here
 * so it cannot be used as a standing API key from the frontend.
 */
export function authenticateRequest(req: Request): AuthResult {
  if (!loadDeviceToken()) {
    return {
      ok: false,
      status: 503,
      error: "Backend device token is not configured",
    };
  }

  const provided = extractBearer(req);
  if (!provided) {
    return { ok: false, status: 401, error: "Unauthorized" };
  }

  // Reject raw device credential on normal endpoints
  if (isDeviceCredential(provided)) {
    return {
      ok: false,
      status: 401,
      error: "Device credential cannot be used directly; exchange for a session token",
    };
  }

  const session = findSession(provided);
  if (!session) {
    return { ok: false, status: 401, error: "Unauthorized" };
  }

  return { ok: true, userId: session.userId, kind: "session" };
}

/**
 * Authenticate the session-exchange endpoint only.
 * Requires the long-lived device credential.
 */
export function authenticateDeviceCredential(req: Request): AuthResult {
  const expected = loadDeviceToken();
  if (!expected) {
    return {
      ok: false,
      status: 503,
      error: "Backend device token is not configured",
    };
  }
  const provided = extractBearer(req);
  if (!provided || !safeEqual(provided, expected)) {
    return { ok: false, status: 401, error: "Unauthorized" };
  }
  return { ok: true, userId: "local", kind: "device" };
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

/** Test helper: active session count */
export function sessionCount(): number {
  pruneSessions();
  return sessions.size;
}
