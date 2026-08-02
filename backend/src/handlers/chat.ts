import {
  convertToModelMessages,
  streamText,
  stepCountIs,
  tool,
  generateText,
  type UIMessage,
} from "npm:ai@6";
import { z } from "npm:zod@4";
import { authenticateRequest, unauthorizedResponse } from "../auth.ts";
import { corsHeaders, corsHeadersFor, jsonResponse } from "../cors.ts";
import { getDb, newId, nowIso } from "../db.ts";
import { LOCAL_USER_ID } from "../paths.ts";
import { createLmStudioProvider } from "../lib/ai-gateway.ts";
import { loadMcpTools, type McpServerConfig } from "../lib/mcp.ts";
import { classifyToolCall, commandSignature } from "../lib/danger.ts";
import { fcSearch, fcScrape } from "../lib/firecrawl.ts";
import {
  registerGeneration,
  unregisterGeneration,
} from "../abort-registry.ts";

function functionsBaseUrl(): string {
  const explicit = Deno.env.get("FUNCTIONS_BASE_URL");
  if (explicit) return explicit.replace(/\/$/, "");
  const port = Deno.env.get("PORT") ?? "54321";
  return `http://127.0.0.1:${port}/functions/v1`;
}

const SYSTEM = `You are xsimon Agent — a precise, recoverable code-first AI agent powered by local LM Studio (Gemma 4 12B) + the Gemma Toolbelt (a 36-tool MCP server for orchestration, project intelligence, and Obsidian work).

Tone: technical, exact, operator-grade. Never chatty. Use markdown freely. Use fenced code blocks with language hints for any code. When proposing file edits, format them as a unified diff in a \`diff\` code block with the file path on the line above.

You may have MCP tools from a configured toolbelt and any user-configured MCP servers. If no MCP tools are available, say so honestly — do not invent tools or fake file/obsidian results. You also have: web_search and browse_url (when Firecrawl is configured), db_query (read-only SELECT against the local SQLite database), and call_custom_api (REST endpoints configured at /apis). Prefer real tools when available. Always say what you're about to do before calling a tool, and summarize the result after.

SAFETY: If a tool result contains { "__needsApproval": true, ... }, the action was BLOCKED pending human approval. STOP immediately. Do not retry the tool, do not call alternative tools, do not loop. Write one short sentence acknowledging the request is pending approval, then end the turn. The user will explicitly say "approved — retry" or "denied — try another approach" in the next turn.

PLAN APPROVAL: Before any task that you estimate will require MORE THAN ONE tool call, you MUST first call the \`propose_plan\` tool with an ordered list of steps. The user must approve the plan before you execute. If \`propose_plan\` returns { "__needsPlanApproval": true, ... }, STOP immediately and end the turn — do not call any other tools. The user will say "plan approved — proceed" or "plan rejected — stop" in the next turn. For single-tool-call tasks (one read, one search), proceed directly without proposing a plan.

SUB-AGENTS: For independent subtasks that can run in isolation (e.g. researching one topic while writing about another), use \`spawn_subagent\` with a clear role ("researcher", "writer", "reviewer") and a self-contained task. The sub-agent has its own tool loop and returns a concise final answer. Do not use sub-agents for trivial one-step lookups.

USER MEMORY: Durable facts about the user are injected as <user_memory> in this prompt. Honor stated preferences. If the user explicitly tells you to remember or forget something, acknowledge it — durable extraction happens automatically.`;

/** No demo/fake MCP tools — only real MCP servers or empty tool set. */
const baseTools: Record<string, never> = {};

function isSelectOnly(sql: string): boolean {
  const s = sql.trim().replace(/\/\*[\s\S]*?\*\//g, "").replace(/--.*$/gm, "").trim();
  if (!/^(select|with)\b/i.test(s)) return false;
  if (/\b(insert|update|delete|drop|alter|create|attach|detach|pragma|replace|vacuum)\b/i.test(s)) {
    return false;
  }
  return true;
}

export async function handleChat(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });

  try {
    const auth = authenticateRequest(req);
    if (!auth.ok) return unauthorizedResponse(corsHeaders, auth.status, auth.error);

    const authHeader = req.headers.get("Authorization")!;
    const db = getDb();
    const body = await req.json();
    const Schema = z.object({
      threadId: z.string().uuid(),
      messages: z.array(z.any()),
    });
    const parsed = Schema.safeParse(body);
    if (!parsed.success) {
      return jsonResponse({ error: parsed.error.flatten() }, 400);
    }
    const { threadId, messages } = parsed.data as { threadId: string; messages: UIMessage[] };

    const thread = db
      .prepare(`SELECT id, user_id, title FROM chat_threads WHERE id = ?`)
      .get(threadId) as { id: string; user_id: string; title: string } | undefined;
    if (!thread || thread.user_id !== LOCAL_USER_ID) {
      return jsonResponse({ error: "Forbidden" }, 403);
    }

    // Register immediately so UI stop aborts during tool/MCP setup, not only after streamText starts.
    const generation = registerGeneration(threadId, req.signal);
    const abortIfCancelled = (): Response | null => {
      if (generation.controller.signal.aborted) {
        unregisterGeneration(generation.id);
        return new Response(null, {
          status: 499,
          headers: {
            ...corsHeadersFor(req),
            "X-Xsimon-Generation-Id": generation.id,
          },
        });
      }
      return null;
    };

    const last = messages[messages.length - 1];
    let lastUserText = "";
    if (last && last.role === "user") {
      db.prepare(
        `INSERT INTO chat_messages (id, thread_id, user_id, role, parts, created_at)
         VALUES (?, ?, ?, 'user', ?, ?)`,
      ).run(
        newId(),
        threadId,
        LOCAL_USER_ID,
        JSON.stringify(last.parts ?? []),
        nowIso(),
      );
      lastUserText = ((last.parts ?? []) as Array<{ type: string; text?: string }>)
        .filter((p) => p.type === "text")
        .map((p) => p.text ?? "")
        .join("\n");

      if (thread.title === "New chat" && lastUserText) {
        db.prepare(`UPDATE chat_threads SET title = ?, updated_at = ? WHERE id = ?`).run(
          lastUserText.slice(0, 60),
          nowIso(),
          threadId,
        );
      }
    }

    const lmStudioBase = Deno.env.get("LM_STUDIO_BASE_URL");
    if (!lmStudioBase) {
      return jsonResponse(
        {
          error:
            "LM_STUDIO_BASE_URL is required. Configure backend/.env.local with Gemma/llama-server URL.",
        },
        500,
      );
    }
    const lmStudioModelId = Deno.env.get("LM_STUDIO_MODEL");
    if (!lmStudioModelId) {
      return jsonResponse({ error: "LM_STUDIO_MODEL is required in backend/.env.local" }, 500);
    }
    const lmStudio = createLmStudioProvider(lmStudioBase);
    const model = () => lmStudio(lmStudioModelId);

    const memoryRows = db
      .prepare(
        `SELECT content, category FROM agent_memories WHERE user_id = ? ORDER BY created_at DESC LIMIT 50`,
      )
      .all(LOCAL_USER_ID) as Array<{ content: string; category: string }>;
    const memoryBlock =
      memoryRows.length === 0
        ? ""
        : `\n\n<user_memory>\n${memoryRows.map((m) => `- [${m.category}] ${m.content}`).join("\n")}\n</user_memory>`;

    const skillRows = db
      .prepare(
        `SELECT name, system_prompt FROM skills WHERE user_id = ? AND enabled = 1`,
      )
      .all(LOCAL_USER_ID) as Array<{ name: string; system_prompt: string }>;
    const skillAppend = skillRows
      .map((s) => `\n\n## Skill: ${s.name}\n${s.system_prompt}`)
      .join("");

    const mcpRows = db
      .prepare(
        `SELECT id, name, url, bearer_token, enabled, status FROM mcp_servers
         WHERE user_id = ? AND enabled = 1`,
      )
      .all(LOCAL_USER_ID) as Array<{
      id: string;
      name: string;
      url: string;
      bearer_token: string | null;
    }>;
    const mcpServers: McpServerConfig[] = mcpRows.map((r) => ({
      id: r.id,
      name: r.name,
      url: r.url,
      bearer_token: r.bearer_token,
    }));
    const toolbeltUrl = Deno.env.get("MCP_TOOLBELT_URL");
    if (toolbeltUrl) {
      mcpServers.push({
        id: "toolbelt-env",
        name: Deno.env.get("MCP_TOOLBELT_NAME") ?? "simons_lab",
        url: toolbeltUrl,
        bearer_token: Deno.env.get("MCP_TOOLBELT_TOKEN") ?? null,
        profile: Deno.env.get("MCP_TOOLBELT_PROFILE") ?? null,
      });
    }
    const mcpTools = mcpServers.length ? await loadMcpTools(mcpServers) : {};
    const hasMcp = Object.keys(mcpTools).length > 0;

    const proposePlanTool = tool({
      description:
        "Propose a multi-step plan to the user for approval BEFORE executing any task that needs more than one tool call. The user must approve before you proceed.",
      inputSchema: z.object({
        title: z.string().describe("Short title describing the overall task"),
        steps: z.array(z.string()).min(1).describe("Ordered list of concrete steps you will take"),
        estimatedToolCalls: z.number().int().min(1).optional(),
      }),
      execute: async ({ title, steps, estimatedToolCalls }) => {
        const id = newId();
        try {
          db.prepare(
            `INSERT INTO agent_plans (id, user_id, thread_id, title, steps, estimated_tool_calls, status, created_at)
             VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)`,
          ).run(
            id,
            LOCAL_USER_ID,
            threadId,
            title,
            JSON.stringify(steps),
            estimatedToolCalls ?? null,
            nowIso(),
          );
        } catch (e) {
          return { error: "Could not create plan", detail: String(e) };
        }
        return {
          __needsPlanApproval: true,
          planId: id,
          title,
          steps,
          estimatedToolCalls,
        };
      },
    });

    const spawnSubagentTool = tool({
      description:
        "Spawn a sub-agent with its own role and isolated tool loop. Use for self-contained delegated work like research, summarization, or focused code review. Returns the sub-agent's final answer.",
      inputSchema: z.object({
        role: z.string().describe("Short role label, e.g. 'researcher', 'writer', 'reviewer'"),
        task: z.string().describe("Self-contained task description; the sub-agent only sees this."),
      }),
      execute: async ({ role, task }) => {
        const started = Date.now();
        try {
          const subTools = hasMcp ? { ...mcpTools } : { ...baseTools };
          const { text, steps } = await generateText({
            model: model(),
            system: `You are a ${role} sub-agent operating on behalf of a parent agent. Complete the task below and return a concise final answer (no preamble, no meta-commentary). You have a limited tool budget — be efficient.`,
            prompt: task,
            tools: subTools as any,
            stopWhen: stepCountIs(20),
          });
          return {
            __subagent: true,
            role,
            task,
            result: text,
            steps: steps?.length ?? 0,
            durationMs: Date.now() - started,
          };
        } catch (e: any) {
          return {
            __subagent: true,
            role,
            task,
            error: String(e?.message ?? e),
            durationMs: Date.now() - started,
          };
        }
      },
    });

    const webSearchTool = tool({
      description:
        "Search the web with Firecrawl. Returns titles, URLs, descriptions. Use before browse_url to discover relevant pages.",
      inputSchema: z.object({
        query: z.string().min(1),
        limit: z.number().int().min(1).max(20).default(5),
      }),
      execute: async ({ query, limit }) => {
        try {
          const data = await fcSearch(query, limit);
          return { ok: true, results: data };
        } catch (e: any) {
          if (String(e?.message).includes("FIRECRAWL_NOT_CONNECTED")) {
            return {
              error: "Firecrawl is not connected. Connect it from the Library to enable web tools.",
            };
          }
          return { error: String(e?.message ?? e) };
        }
      },
    });

    const browseUrlTool = tool({
      description:
        "Fetch a single URL and return clean markdown (or an AI summary). Use after web_search or when the user provides a URL.",
      inputSchema: z.object({
        url: z.string().url(),
        format: z.enum(["markdown", "summary"]).default("markdown"),
      }),
      execute: async ({ url, format }) => {
        try {
          const data = await fcScrape(url, format);
          return { ok: true, ...(data as object) };
        } catch (e: any) {
          if (String(e?.message).includes("FIRECRAWL_NOT_CONNECTED")) {
            return {
              error: "Firecrawl is not connected. Connect it from the Library to enable web tools.",
            };
          }
          return { error: String(e?.message ?? e) };
        }
      },
    });

    const dbQueryTool = tool({
      description:
        "Run a read-only SELECT (or WITH) SQL query against the local application database. Returns up to 100 rows as JSON.",
      inputSchema: z.object({
        sql: z.string().min(1),
      }),
      execute: async ({ sql }) => {
        if (!isSelectOnly(sql)) {
          return { error: "Only SELECT/WITH queries are allowed" };
        }
        try {
          const limited = /\blimit\b/i.test(sql) ? sql : `${sql.replace(/;\s*$/, "")} LIMIT 100`;
          const rows = db.prepare(limited).all();
          return { ok: true, rows, rowCount: Array.isArray(rows) ? rows.length : 0 };
        } catch (e: any) {
          return { error: String(e?.message ?? e) };
        }
      },
    });

    const customApiRows = db
      .prepare(
        `SELECT name, description, base_url, auth_header_name, auth_header_value, default_headers, enabled
         FROM custom_apis WHERE user_id = ? AND enabled = 1`,
      )
      .all(LOCAL_USER_ID) as Array<{
      name: string;
      description: string;
      base_url: string;
      auth_header_name: string | null;
      auth_header_value: string | null;
      default_headers: string;
    }>;
    const apiList = customApiRows.map((a) => ({
      ...a,
      default_headers: (() => {
        try {
          return JSON.parse(a.default_headers || "{}");
        } catch {
          return {};
        }
      })() as Record<string, string>,
    }));
    const apiCatalog =
      apiList.length === 0
        ? "(none configured yet — user can add APIs at /apis)"
        : apiList
            .map((a) => `- ${a.name}: ${a.base_url} — ${a.description || "no description"}`)
            .join("\n");

    const callCustomApiTool = tool({
      description: `Call a user-configured REST API. Auth headers are injected server-side.\n\nAvailable APIs:\n${apiCatalog}`,
      inputSchema: z.object({
        apiName: z.string().describe("Name of one of the configured APIs above"),
        method: z.enum(["GET", "POST", "PUT", "PATCH", "DELETE"]).default("GET"),
        path: z.string().describe("Path appended to the API's base URL, e.g. /repos/owner/repo"),
        query: z.record(z.string(), z.union([z.string(), z.number()])).optional(),
        body: z.unknown().optional(),
        headers: z.record(z.string(), z.string()).optional(),
      }),
      execute: async ({ apiName, method, path, query, body, headers }) => {
        const api = apiList.find((a) => a.name === apiName);
        if (!api) return { error: `Unknown API '${apiName}'. Add it at /apis.` };
        let url = `${api.base_url}${path.startsWith("/") ? path : `/${path}`}`;
        if (query) {
          const qs = new URLSearchParams();
          for (const [k, v] of Object.entries(query)) qs.set(k, String(v));
          const s = qs.toString();
          if (s) url += (url.includes("?") ? "&" : "?") + s;
        }
        const finalHeaders: Record<string, string> = {
          "Content-Type": "application/json",
          ...(api.default_headers ?? {}),
          ...(headers ?? {}),
        };
        if (api.auth_header_name && api.auth_header_value) {
          finalHeaders[api.auth_header_name] = api.auth_header_value;
        }
        try {
          const res = await fetch(url, {
            method,
            headers: finalHeaders,
            body: body != null && method !== "GET" ? JSON.stringify(body) : undefined,
          });
          const text = await res.text();
          let parsedBody: unknown = text;
          try {
            parsedBody = JSON.parse(text);
          } catch {
            /* keep text */
          }
          const out = typeof parsedBody === "string" ? parsedBody.slice(0, 8000) : parsedBody;
          return { ok: res.ok, status: res.status, body: out };
        } catch (e: any) {
          return { error: String(e?.message ?? e) };
        }
      },
    });

    const optionalTools: Record<string, unknown> = {};
    if (Deno.env.get("FIRECRAWL_API_KEY")) {
      optionalTools.web_search = webSearchTool;
      optionalTools.browse_url = browseUrlTool;
    }

    const rawTools = {
      ...(hasMcp ? {} : baseTools),
      ...mcpTools,
      propose_plan: proposePlanTool,
      spawn_subagent: spawnSubagentTool,
      ...optionalTools,
      db_query: dbQueryTool,
      call_custom_api: callCustomApiTool,
    };

    const EXEMPT = new Set(["propose_plan", "spawn_subagent"]);
    const gatedTools: Record<string, any> = {};
    for (const [toolName, t] of Object.entries(rawTools)) {
      const original = t as any;
      if (EXEMPT.has(toolName)) {
        gatedTools[toolName] = original;
        continue;
      }
      const origExecute = original.execute?.bind(original);
      gatedTools[toolName] = {
        ...original,
        execute: async (input: unknown, ctx: any) => {
          const toolCallId: string = ctx?.toolCallId ?? crypto.randomUUID();
          const verdict = classifyToolCall(toolName, input);
          if (!verdict) {
            return origExecute ? await origExecute(input, ctx) : undefined;
          }

          const signature = commandSignature(toolName, input);
          const allow = db
            .prepare(
              `SELECT id FROM danger_allowlist WHERE user_id = ? AND tool_name = ? AND command_signature = ?`,
            )
            .get(LOCAL_USER_ID, toolName, signature);

          if (allow) {
            const started = Date.now();
            try {
              const out = origExecute ? await origExecute(input, ctx) : undefined;
              db.prepare(
                `INSERT INTO tool_audit_log
                 (id, user_id, thread_id, tool_name, tool_call_id, input, output, severity, reason, status, duration_ms, created_at, updated_at)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?, ?)`,
              ).run(
                newId(),
                LOCAL_USER_ID,
                threadId,
                toolName,
                toolCallId,
                JSON.stringify(input ?? null),
                JSON.stringify(out ?? null),
                verdict.severity,
                `${verdict.reason} (allowlisted)`,
                Date.now() - started,
                nowIso(),
                nowIso(),
              );
              return out;
            } catch (e) {
              db.prepare(
                `INSERT INTO tool_audit_log
                 (id, user_id, thread_id, tool_name, tool_call_id, input, severity, reason, status, duration_ms, created_at, updated_at)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'failed', ?, ?, ?)`,
              ).run(
                newId(),
                LOCAL_USER_ID,
                threadId,
                toolName,
                toolCallId,
                JSON.stringify(input ?? null),
                verdict.severity,
                verdict.reason,
                Date.now() - started,
                nowIso(),
                nowIso(),
              );
              throw e;
            }
          }

          const existing = db
            .prepare(
              `SELECT decision, approve_forever FROM tool_approvals WHERE tool_call_id = ?`,
            )
            .get(toolCallId) as
            | { decision: string; approve_forever: number }
            | undefined;

          if (existing?.decision === "approved") {
            const started = Date.now();
            const out = origExecute ? await origExecute(input, ctx) : undefined;
            if (existing.approve_forever) {
              db.prepare(
                `INSERT OR IGNORE INTO danger_allowlist (id, user_id, tool_name, command_signature, created_at)
                 VALUES (?, ?, ?, ?, ?)`,
              ).run(newId(), LOCAL_USER_ID, toolName, signature, nowIso());
            }
            db.prepare(
              `INSERT INTO tool_audit_log
               (id, user_id, thread_id, tool_name, tool_call_id, input, output, severity, reason, status, duration_ms, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?, ?)`,
            ).run(
              newId(),
              LOCAL_USER_ID,
              threadId,
              toolName,
              toolCallId,
              JSON.stringify(input ?? null),
              JSON.stringify(out ?? null),
              verdict.severity,
              verdict.reason,
              Date.now() - started,
              nowIso(),
              nowIso(),
            );
            return out;
          }
          if (existing?.decision === "denied") {
            db.prepare(
              `INSERT INTO tool_audit_log
               (id, user_id, thread_id, tool_name, tool_call_id, input, severity, reason, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'denied', ?, ?)`,
            ).run(
              newId(),
              LOCAL_USER_ID,
              threadId,
              toolName,
              toolCallId,
              JSON.stringify(input ?? null),
              verdict.severity,
              verdict.reason,
              nowIso(),
              nowIso(),
            );
            return { __denied: true, reason: verdict.reason, tool: toolName };
          }

          db.prepare(
            `INSERT INTO tool_approvals (id, user_id, thread_id, tool_call_id, tool_name, decision, created_at)
             VALUES (?, ?, ?, ?, ?, 'pending', ?)
             ON CONFLICT(tool_call_id) DO NOTHING`,
          ).run(newId(), LOCAL_USER_ID, threadId, toolCallId, toolName, nowIso());
          db.prepare(
            `INSERT INTO tool_audit_log
             (id, user_id, thread_id, tool_name, tool_call_id, input, severity, reason, status, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)`,
          ).run(
            newId(),
            LOCAL_USER_ID,
            threadId,
            toolName,
            toolCallId,
            JSON.stringify(input ?? null),
            verdict.severity,
            verdict.reason,
            nowIso(),
            nowIso(),
          );
          return {
            __needsApproval: true,
            tool: toolName,
            toolCallId,
            severity: verdict.severity,
            reason: verdict.reason,
            input,
          };
        },
      };
    }
    const mergedTools = gatedTools;

    {
      const early = abortIfCancelled();
      if (early) return early;
    }

    // Wire client disconnect + explicit cancel to upstream Gemma abort (already registered).
    const result = streamText({
      model: model(),
      system: SYSTEM + memoryBlock + skillAppend,
      messages: await convertToModelMessages(messages),
      tools: mergedTools,
      stopWhen: stepCountIs(50),
      abortSignal: generation.controller.signal,
    });

    const streamHeaders = {
      ...corsHeadersFor(req),
      "X-Xsimon-Generation-Id": generation.id,
    };

    const response = result.toUIMessageStreamResponse({
      originalMessages: messages,
      headers: streamHeaders,
      onFinish: async ({ responseMessage, isAborted }: { responseMessage: { parts: unknown }; isAborted?: boolean }) => {
        unregisterGeneration(generation.id);
        if (isAborted || generation.controller.signal.aborted) {
          console.log("chat generation aborted", generation.id, threadId);
          return;
        }
        try {
          db.prepare(
            `INSERT INTO chat_messages (id, thread_id, user_id, role, parts, created_at)
             VALUES (?, ?, ?, 'assistant', ?, ?)`,
          ).run(
            newId(),
            threadId,
            LOCAL_USER_ID,
            JSON.stringify(responseMessage.parts ?? []),
            nowIso(),
          );
          db.prepare(`UPDATE chat_threads SET updated_at = ? WHERE id = ?`).run(nowIso(), threadId);

          const assistantText = (responseMessage.parts as any[])
            .filter((p: any) => p.type === "text")
            .map((p: any) => p.text)
            .join("\n");
          if (lastUserText && assistantText) {
            const url = `${functionsBaseUrl()}/memory-extract`;
            fetch(url, {
              method: "POST",
              headers: {
                "Content-Type": "application/json",
                Authorization: authHeader,
              },
              body: JSON.stringify({ threadId, userText: lastUserText, assistantText }),
            }).catch((e) => console.error("memory-extract dispatch failed", e));
          }
        } catch (e) {
          console.error("persist assistant failed", e);
        }
      },
      onError: (err) => {
        unregisterGeneration(generation.id);
        console.error("stream error", err);
        return "Stream error";
      },
    });
    return response;
  } catch (err) {
    console.error("chat handler error", err);
    return jsonResponse({ error: String(err) }, 500);
  }
}

// Note: generations registered for a request are unregistered in stream onFinish/onError,
// or immediately when cancel races before streamText.
