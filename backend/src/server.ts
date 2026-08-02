/**
 * xsimon Agent local backend
 * Fedora Tauri → SSH tunnel → this server → SQLite + Gemma + MCP
 */

import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { existsSync, readFileSync } from "node:fs";
import { corsHeaders, jsonResponse } from "./cors.ts";
import { getDb, closeDb } from "./db.ts";
import { loadDeviceToken } from "./auth.ts";
import { handleApi } from "./api/rest.ts";
import { handleChat } from "./handlers/chat.ts";
import { handleMemoryExtract } from "./handlers/memory-extract.ts";
import { handleMcpTest } from "./handlers/mcp-test.ts";
import { handlePlanDecision } from "./handlers/plan-decision.ts";
import { handleStorageWatch } from "./handlers/storage-watch.ts";
import { handleToolApproval } from "./handlers/tool-approval.ts";
import { handleTranscribe } from "./handlers/transcribe.ts";
import { databasePath, deviceTokenPath } from "./paths.ts";

const __dirname = dirname(fileURLToPath(import.meta.url));
const backendRoot = join(__dirname, "..");

function loadEnvFile(path: string) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const idx = trimmed.indexOf("=");
    if (idx === -1) continue;
    const key = trimmed.slice(0, idx).trim();
    let value = trimmed.slice(idx + 1).trim();
    if (
      (value.startsWith('"') && value.endsWith('"')) ||
      (value.startsWith("'") && value.endsWith("'"))
    ) {
      value = value.slice(1, -1);
    }
    if (Deno.env.get(key) === undefined) {
      Deno.env.set(key, value);
    }
  }
}

// Load .env.local without printing secrets
loadEnvFile(join(backendRoot, ".env.local"));
loadEnvFile(join(backendRoot, ".env"));

const PORT = Number(Deno.env.get("PORT") ?? 54321);
const HOST = Deno.env.get("HOST") ?? "127.0.0.1";

// Eager init DB + token presence check
getDb();
const tokenConfigured = !!loadDeviceToken();
if (!tokenConfigured) {
  console.warn(
    `[xsimon-backend] WARNING: device token not configured (expected env XSIMON_DEVICE_TOKEN or file ${deviceTokenPath()})`,
  );
}

const functionHandlers: Record<string, (req: Request) => Promise<Response>> = {
  chat: handleChat,
  "memory-extract": handleMemoryExtract,
  "mcp-test": handleMcpTest,
  "plan-decision": handlePlanDecision,
  "storage-watch": handleStorageWatch,
  "tool-approval": handleToolApproval,
  transcribe: handleTranscribe,
};

console.log(`[xsimon-backend] listening on http://${HOST}:${PORT}`);
console.log(`[xsimon-backend] database: ${databasePath()}`);
console.log(`[xsimon-backend] device token configured: ${tokenConfigured}`);
console.log(`[xsimon-backend] API: /api/v1/*  functions: /functions/v1/*`);

Deno.serve({ port: PORT, hostname: HOST }, async (req) => {
  const url = new URL(req.url);
  const path = url.pathname;

  if (req.method === "OPTIONS") {
    return new Response(null, { headers: corsHeaders });
  }

  // Root health (unauthenticated — only says the process is up)
  if (path === "/" || path === "/health") {
    return jsonResponse({
      ok: true,
      service: "xsimon-backend",
      authConfigured: tokenConfigured,
    });
  }

  if (path.startsWith("/api/v1")) {
    return handleApi(req, path);
  }

  const fnMatch = path.match(/^\/functions\/v1\/([^/]+)\/?$/);
  if (fnMatch) {
    const name = fnMatch[1];
    const handler = functionHandlers[name];
    if (!handler) {
      return jsonResponse({ error: `Unknown function: ${name}` }, 404);
    }
    return handler(req);
  }

  return jsonResponse({ error: "Not found" }, 404);
});

globalThis.addEventListener?.("unload", () => {
  closeDb();
});
