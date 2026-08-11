/**
 * xsimon Prompt Generator local backend
 * Fedora Tauri → SSH tunnel → this server → SQLite + Gemma + MCP
 */

import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { existsSync, readFileSync } from "node:fs";
import { corsHeadersFor, jsonResponseFor } from "./cors.ts";
import { getDb, closeDb } from "./db.ts";
import {
  authenticateDeviceCredential,
  loadDeviceToken,
  mintSession,
  revokeSessionToken,
  unauthorizedResponse,
} from "./auth.ts";
import { handleApi } from "./api/rest.ts";
import { handleChat } from "./handlers/chat.ts";
import { handleMemoryExtract } from "./handlers/memory-extract.ts";
import { handleMcpTest } from "./handlers/mcp-test.ts";
import { handlePlanDecision } from "./handlers/plan-decision.ts";
import { handleStorageWatch } from "./handlers/storage-watch.ts";
import { handleToolApproval } from "./handlers/tool-approval.ts";
import { handlePromptRefine } from "./handlers/prompt-refine.ts";
import { handleTranscribe } from "./handlers/transcribe.ts";
import { abortGeneration, abortThreadGenerations } from "./abort-registry.ts";
import { databasePath, deviceTokenPath } from "./paths.ts";
import { authenticateRequest } from "./auth.ts";
import { getLlamaRuntime, initLlamaRuntime } from "./lib/ai-gateway.ts";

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

loadEnvFile(join(backendRoot, ".env.local"));
loadEnvFile(join(backendRoot, ".env"));

const PORT = Number(Deno.env.get("PORT") ?? 54322);
const HOST = Deno.env.get("HOST") ?? "127.0.0.1";

getDb();
const tokenConfigured = !!loadDeviceToken();
if (!tokenConfigured) {
  console.warn(
    `[xsimon-prompt-generator] WARNING: device token not configured (expected env XSIMON_DEVICE_TOKEN or file ${deviceTokenPath()})`,
  );
}

try {
  const rt = await initLlamaRuntime();
  console.log(
    `[xsimon-prompt-generator] llama-server model=${rt.model.modelId} n_ctx=${rt.model.nCtx}`,
  );
} catch (err) {
  console.warn(
    `[xsimon-prompt-generator] WARNING: llama-server discovery failed at startup — will retry on first use:`,
    err instanceof Error ? err.message : err,
  );
}

const functionHandlers: Record<string, (req: Request) => Promise<Response>> = {
  chat: handleChat,
  "memory-extract": handleMemoryExtract,
  "mcp-test": handleMcpTest,
  "plan-decision": handlePlanDecision,
  "prompt-refine": handlePromptRefine,
  "storage-watch": handleStorageWatch,
  "tool-approval": handleToolApproval,
  transcribe: handleTranscribe,
};

function withCors(req: Request, res: Response): Response {
  const cors = corsHeadersFor(req);
  // Reject browser requests from disallowed origins (preflight already handled)
  const origin = req.headers.get("Origin");
  if (origin && !cors["Access-Control-Allow-Origin"]) {
    return jsonResponseFor(req, { error: "Origin not allowed" }, 403);
  }
  const headers = new Headers(res.headers);
  for (const [k, v] of Object.entries(cors)) {
    headers.set(k, v);
  }
  return new Response(res.body, { status: res.status, statusText: res.statusText, headers });
}

async function handleSession(req: Request): Promise<Response> {
  const cors = corsHeadersFor(req);
  if (req.method === "OPTIONS") {
    return new Response(null, { headers: cors });
  }
  if (req.method === "POST") {
    // Device credential → short-lived session (Tauri/Rust only)
    const auth = authenticateDeviceCredential(req);
    if (!auth.ok) return unauthorizedResponse(cors, auth.status, auth.error);
    const session = mintSession(auth.userId);
    return jsonResponseFor(req, session, 200);
  }
  if (req.method === "DELETE") {
    // Revoke current session token
    const auth = authenticateRequest(req);
    if (!auth.ok) return unauthorizedResponse(cors, auth.status, auth.error);
    const header = req.headers.get("Authorization") ?? "";
    const m = header.match(/^Bearer\s+(.+)$/i);
    if (m) revokeSessionToken(m[1].trim());
    return jsonResponseFor(req, { ok: true });
  }
  return jsonResponseFor(req, { error: "Method not allowed" }, 405);
}

async function handleCancel(req: Request): Promise<Response> {
  const cors = corsHeadersFor(req);
  if (req.method === "OPTIONS") return new Response(null, { headers: cors });
  const auth = authenticateRequest(req);
  if (!auth.ok) return unauthorizedResponse(cors, auth.status, auth.error);
  let body: { threadId?: string; generationId?: string } = {};
  try {
    body = await req.json();
  } catch {
    /* empty */
  }
  if (body.generationId) {
    const ok = abortGeneration(body.generationId);
    return jsonResponseFor(req, { ok, aborted: ok ? 1 : 0 });
  }
  if (body.threadId) {
    const n = abortThreadGenerations(body.threadId);
    return jsonResponseFor(req, { ok: n > 0, aborted: n });
  }
  return jsonResponseFor(req, { error: "threadId or generationId required" }, 400);
}

async function handleStatus(req: Request): Promise<Response> {
  const cors = corsHeadersFor(req);
  if (req.method === "OPTIONS") return new Response(null, { headers: cors });
  const auth = authenticateRequest(req);
  if (!auth.ok) return unauthorizedResponse(cors, auth.status, auth.error);
  const toolbeltUrl = Deno.env.get("MCP_TOOLBELT_URL")?.trim() ?? "";
  const rt = getLlamaRuntime();
  return jsonResponseFor(req, {
    ok: true,
    userId: auth.userId,
    mcp: {
      toolbeltConfigured: toolbeltUrl.length > 0,
      toolbeltName: Deno.env.get("MCP_TOOLBELT_NAME") ?? "toolbelt",
    },
    lm: {
      baseUrlConfigured: !!(Deno.env.get("LLAMA_SERVER_BASE_URL")?.trim()),
      model: rt?.model.modelId ?? Deno.env.get("LLAMA_SERVER_MODEL") ?? null,
      nCtx: rt?.model.nCtx ?? null,
      discovered: !!rt,
    },
  });
}

console.log(`[xsimon-prompt-generator] listening on http://${HOST}:${PORT}`);
console.log(`[xsimon-prompt-generator] database: ${databasePath()}`);
console.log(`[xsimon-prompt-generator] device token configured: ${tokenConfigured}`);
console.log(`[xsimon-prompt-generator] API: /api/v1/*  functions: /functions/v1/*`);

Deno.serve({ port: PORT, hostname: HOST }, async (req) => {
  const url = new URL(req.url);
  const path = url.pathname;

  if (req.method === "OPTIONS") {
    const cors = corsHeadersFor(req);
    const origin = req.headers.get("Origin");
    if (origin && !cors["Access-Control-Allow-Origin"]) {
      return jsonResponseFor(req, { error: "Origin not allowed" }, 403);
    }
    return new Response(null, { status: 204, headers: cors });
  }

  try {
    // Public process liveness (no secrets)
    if (path === "/" || path === "/health") {
      return withCors(
        req,
        jsonResponseFor(req, {
          ok: true,
          service: "xsimon-prompt-generator",
          authConfigured: tokenConfigured,
        }),
      );
    }

    // Session exchange / revoke
    if (path === "/api/v1/session") {
      return withCors(req, await handleSession(req));
    }

    // Cancel active generation
    if (path === "/api/v1/chat/cancel" || path === "/functions/v1/chat-cancel") {
      return withCors(req, await handleCancel(req));
    }

    // Backend capability status (auth required)
    if (path === "/api/v1/status") {
      return withCors(req, await handleStatus(req));
    }

    if (path.startsWith("/api/v1")) {
      return withCors(req, await handleApi(req, path));
    }

    const fnMatch = path.match(/^\/functions\/v1\/([^/]+)\/?$/);
    if (fnMatch) {
      const name = fnMatch[1];
      const handler = functionHandlers[name];
      if (!handler) {
        return withCors(req, jsonResponseFor(req, { error: `Unknown function: ${name}` }, 404));
      }
      return withCors(req, await handler(req));
    }

    return withCors(req, jsonResponseFor(req, { error: "Not found" }, 404));
  } catch (err) {
    console.error("request error", err);
    return withCors(req, jsonResponseFor(req, { error: "Internal error" }, 500));
  }
});

globalThis.addEventListener?.("unload", () => {
  closeDb();
});
