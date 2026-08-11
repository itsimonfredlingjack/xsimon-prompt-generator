/**
 * Narrow CORS for Tauri desktop + local Vite dev.
 * No wildcard origins.
 */

const DEFAULT_ORIGINS = [
  "http://localhost:8081",
  "http://127.0.0.1:8081",
  "http://localhost:1420",
  "http://127.0.0.1:1420",
  "http://tauri.localhost",
  "https://tauri.localhost",
  "tauri://localhost",
];

function allowedOrigins(): string[] {
  const extra = Deno.env.get("XSIMON_CORS_ORIGINS");
  if (extra) {
    return [
      ...DEFAULT_ORIGINS,
      ...extra.split(",").map((s) => s.trim()).filter(Boolean),
    ];
  }
  return DEFAULT_ORIGINS;
}

export function resolveCorsOrigin(req: Request): string | null {
  const origin = req.headers.get("Origin");
  if (!origin) return null; // non-browser / same-origin tools
  const list = allowedOrigins();
  return list.includes(origin) ? origin : null;
}

export function corsHeadersFor(req: Request): Record<string, string> {
  const origin = resolveCorsOrigin(req);
  const headers: Record<string, string> = {
    "Access-Control-Allow-Headers":
      "authorization, content-type, x-storage-watch-secret, x-xsimon-request-id",
    "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
    "Access-Control-Max-Age": "600",
    Vary: "Origin",
  };
  if (origin) {
    headers["Access-Control-Allow-Origin"] = origin;
  }
  // When Origin is absent (curl, Rust client), do not set ACAO — not a browser CORS request.
  return headers;
}

/** @deprecated use corsHeadersFor(req) — kept for handlers during migration */
export const corsHeaders: Record<string, string> = {
  "Access-Control-Allow-Headers":
    "authorization, content-type, x-storage-watch-secret, x-xsimon-request-id",
  "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
  Vary: "Origin",
};

export function jsonResponse(
  body: unknown,
  status = 200,
  extraHeaders: Record<string, string> = {},
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      ...corsHeaders,
      "Content-Type": "application/json",
      ...extraHeaders,
    },
  });
}

export function jsonResponseFor(
  req: Request,
  body: unknown,
  status = 200,
  extraHeaders: Record<string, string> = {},
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      ...corsHeadersFor(req),
      "Content-Type": "application/json",
      ...extraHeaders,
    },
  });
}
