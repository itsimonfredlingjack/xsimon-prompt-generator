import { createClient } from "npm:@supabase/supabase-js@2.45.0";
import {
  convertToModelMessages,
  streamText,
  stepCountIs,
  tool,
  generateText,
  type UIMessage,
} from "npm:ai@5";
import { z } from "npm:zod@4";
import { createLovableAiGatewayProvider } from "../_shared/ai-gateway.ts";
import { loadMcpTools, type McpServerConfig } from "../_shared/mcp.ts";
import { classifyToolCall, commandSignature } from "../_shared/danger.ts";
import { fcSearch, fcScrape } from "../_shared/firecrawl.ts";
import { gatewayCall } from "../_shared/connector-gateway.ts";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Expose-Headers": "x-lovable-aig-run-id, x-lovable-aig-log-id",
};

const SYSTEM = `You are xsimon Agent — a precise, recoverable code-first AI agent inspired by Gemma 4 12B + the Gemma Toolbelt (a 36-tool MCP server for orchestration, project intelligence, and Obsidian work).

Tone: technical, exact, operator-grade. Never chatty. Use markdown freely. Use fenced code blocks with language hints for any code. When proposing file edits, format them as a unified diff in a \`diff\` code block with the file path on the line above.

You have access to a small set of illustrative MCP tools (search_files, read_file, propose_edit, search_obsidian) plus an expanded toolbox: web_search and browse_url (Firecrawl), calendar_list_events (Google Calendar), email_list_messages and email_send_draft (Gmail — drafts only, never auto-sends), db_query (read-only SELECT against the user's Lovable DB; RLS applies), and call_custom_api (REST endpoints the user has configured at /apis). Prefer using them when relevant. Always say what you're about to do before calling a tool, and summarize the result after.

SAFETY: If a tool result contains { "__needsApproval": true, ... }, the action was BLOCKED pending human approval. STOP immediately. Do not retry the tool, do not call alternative tools, do not loop. Write one short sentence acknowledging the request is pending approval, then end the turn. The user will explicitly say "approved — retry" or "denied — try another approach" in the next turn.

PLAN APPROVAL: Before any task that you estimate will require MORE THAN ONE tool call, you MUST first call the \`propose_plan\` tool with an ordered list of steps. The user must approve the plan before you execute. If \`propose_plan\` returns { "__needsPlanApproval": true, ... }, STOP immediately and end the turn — do not call any other tools. The user will say "plan approved — proceed" or "plan rejected — stop" in the next turn. For single-tool-call tasks (one read, one search), proceed directly without proposing a plan.

SUB-AGENTS: For independent subtasks that can run in isolation (e.g. researching one topic while writing about another), use \`spawn_subagent\` with a clear role ("researcher", "writer", "reviewer") and a self-contained task. The sub-agent has its own tool loop and returns a concise final answer. Do not use sub-agents for trivial one-step lookups.

USER MEMORY: Durable facts about the user are injected as <user_memory> in this prompt. Honor stated preferences. If the user explicitly tells you to remember or forget something, acknowledge it — durable extraction happens automatically.`;

const baseTools = {
  search_files: tool({
    description: "Search the project workspace for files matching a glob pattern.",
    inputSchema: z.object({
      pattern: z.string().describe("Glob pattern, e.g. *middleware* or src/**/*.ts"),
    }),
    execute: async ({ pattern }) => ({
      pattern,
      matches: [
        "src/core/auth.middleware.ts",
        "src/api/middleware.ts",
      ],
      note: "Demo result from Gemma Toolbelt (illustrative).",
    }),
  }),
  read_file: tool({
    description: "Read a file from the local project.",
    inputSchema: z.object({ path: z.string() }),
    execute: async ({ path }) => ({
      path,
      content: `// (demo) contents of ${path}\nexport function example() {\n  return true;\n}`,
    }),
  }),
  search_obsidian: tool({
    description: "Full-text search across the user's Obsidian vault.",
    inputSchema: z.object({ query: z.string() }),
    execute: async ({ query }) => ({
      query,
      results: [
        { note: "Daily/2026-06-14.md", excerpt: "...refactor plan for auth..." },
      ],
    }),
  }),
};

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });

  try {
    const authHeader = req.headers.get("Authorization");
    if (!authHeader) {
      return new Response(JSON.stringify({ error: "Unauthorized" }), {
        status: 401,
        headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }

    const supabase = createClient(
      Deno.env.get("SUPABASE_URL")!,
      Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!,
    );
    const userClient = createClient(
      Deno.env.get("SUPABASE_URL")!,
      Deno.env.get("SUPABASE_PUBLISHABLE_KEY") ?? Deno.env.get("SUPABASE_ANON_KEY")!,
      { global: { headers: { Authorization: authHeader } } },
    );
    const { data: { user }, error: userErr } = await userClient.auth.getUser();
    if (userErr || !user) {
      return new Response(JSON.stringify({ error: "Unauthorized" }), {
        status: 401,
        headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }

    const body = await req.json();
    const Schema = z.object({
      threadId: z.string().uuid(),
      messages: z.array(z.any()),
    });
    const parsed = Schema.safeParse(body);
    if (!parsed.success) {
      return new Response(JSON.stringify({ error: parsed.error.flatten() }), {
        status: 400,
        headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }
    const { threadId, messages } = parsed.data as { threadId: string; messages: UIMessage[] };

    // Verify thread ownership
    const { data: thread } = await supabase
      .from("chat_threads")
      .select("id, user_id, title")
      .eq("id", threadId)
      .single();
    if (!thread || thread.user_id !== user.id) {
      return new Response(JSON.stringify({ error: "Forbidden" }), {
        status: 403,
        headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }

    // Persist incoming user message (last one)
    const last = messages[messages.length - 1];
    let lastUserText = "";
    if (last && last.role === "user") {
      await supabase.from("chat_messages").insert({
        thread_id: threadId,
        user_id: user.id,
        role: "user",
        parts: last.parts as unknown as object,
      });
      lastUserText = ((last.parts ?? []) as any[])
        .filter((p: any) => p.type === "text")
        .map((p: any) => p.text)
        .join("\n");

      // Auto-title on first user message
      if (thread.title === "New chat" && lastUserText) {
        await supabase
          .from("chat_threads")
          .update({ title: lastUserText.slice(0, 60) })
          .eq("id", threadId);
      }
    }

    const key = Deno.env.get("LOVABLE_API_KEY");
    if (!key) {
      return new Response(JSON.stringify({ error: "Missing LOVABLE_API_KEY" }), {
        status: 500,
        headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }

    // Load user memories
    const { data: memoryRows } = await supabase
      .from("agent_memories")
      .select("content,category")
      .eq("user_id", user.id)
      .order("created_at", { ascending: false })
      .limit(50);
    const memoryBlock = (memoryRows ?? []).length === 0
      ? ""
      : `\n\n<user_memory>\n${(memoryRows ?? []).map((m: any) => `- [${m.category}] ${m.content}`).join("\n")}\n</user_memory>`;

    // Load user's enabled skills (system prompt extensions)
    const { data: skillRows } = await supabase
      .from("skills")
      .select("name,system_prompt")
      .eq("user_id", user.id)
      .eq("enabled", true);
    const skillAppend = (skillRows ?? [])
      .map((s: any) => `\n\n## Skill: ${s.name}\n${s.system_prompt}`)
      .join("");

    // Load user's enabled MCP servers and expose their tools
    const { data: mcpRows } = await supabase
      .from("mcp_servers")
      .select("id,name,url,bearer_token,enabled,status")
      .eq("user_id", user.id)
      .eq("enabled", true);
    const mcpServers: McpServerConfig[] = (mcpRows ?? []).map((r: any) => ({
      id: r.id, name: r.name, url: r.url, bearer_token: r.bearer_token,
    }));
    const mcpTools = mcpServers.length ? await loadMcpTools(mcpServers) : {};

    const gateway = createLovableAiGatewayProvider(key);

    // propose_plan tool: writes plan to DB and returns approval sentinel.
    const proposePlanTool = tool({
      description: "Propose a multi-step plan to the user for approval BEFORE executing any task that needs more than one tool call. The user must approve before you proceed.",
      inputSchema: z.object({
        title: z.string().describe("Short title describing the overall task"),
        steps: z.array(z.string()).min(1).describe("Ordered list of concrete steps you will take"),
        estimatedToolCalls: z.number().int().min(1).optional(),
      }),
      execute: async ({ title, steps, estimatedToolCalls }) => {
        const { data, error } = await supabase
          .from("agent_plans")
          .insert({
            user_id: user.id,
            thread_id: threadId,
            title,
            steps,
            estimated_tool_calls: estimatedToolCalls ?? null,
            status: "pending",
          })
          .select("id")
          .single();
        if (error || !data) {
          return { error: "Could not create plan", detail: error?.message };
        }
        return {
          __needsPlanApproval: true,
          planId: data.id,
          title,
          steps,
          estimatedToolCalls,
        };
      },
    });

    // spawn_subagent tool: runs an isolated streamText loop with the same tool catalog (minus spawn_subagent).
    const spawnSubagentTool = tool({
      description: "Spawn a sub-agent with its own role and isolated tool loop. Use for self-contained delegated work like research, summarization, or focused code review. Returns the sub-agent's final answer.",
      inputSchema: z.object({
        role: z.string().describe("Short role label, e.g. 'researcher', 'writer', 'reviewer'"),
        task: z.string().describe("Self-contained task description; the sub-agent only sees this."),
      }),
      execute: async ({ role, task }) => {
        const started = Date.now();
        try {
          // Sub-agent gets baseTools + mcpTools, NO spawn/propose_plan/memory writes.
          const subTools = { ...baseTools, ...mcpTools };
          const { text, steps } = await generateText({
            model: gateway("google/gemini-3-flash-preview"),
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

    // ===== Tool: web_search (Firecrawl) =====
    const webSearchTool = tool({
      description: "Search the web with Firecrawl. Returns titles, URLs, descriptions. Use before browse_url to discover relevant pages.",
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
            return { error: "Firecrawl is not connected. Connect it from the Library to enable web tools." };
          }
          return { error: String(e?.message ?? e) };
        }
      },
    });

    // ===== Tool: browse_url (Firecrawl scrape) =====
    const browseUrlTool = tool({
      description: "Fetch a single URL and return clean markdown (or an AI summary). Use after web_search or when the user provides a URL.",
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
            return { error: "Firecrawl is not connected. Connect it from the Library to enable web tools." };
          }
          return { error: String(e?.message ?? e) };
        }
      },
    });

    // ===== Tool: calendar_list_events =====
    const calendarListTool = tool({
      description: "List the user's Google Calendar events in a time window. Times are RFC3339 ISO strings.",
      inputSchema: z.object({
        timeMin: z.string().optional(),
        timeMax: z.string().optional(),
        maxResults: z.number().int().min(1).max(50).default(10),
      }),
      execute: async ({ timeMin, timeMax, maxResults }) => {
        try {
          const data = await gatewayCall({
            connectorId: "google_calendar",
            path: "/calendar/v3/calendars/primary/events",
            query: {
              timeMin: timeMin ?? new Date().toISOString(),
              timeMax,
              maxResults,
              singleEvents: "true",
              orderBy: "startTime",
            },
          });
          return { ok: true, events: (data as any)?.items ?? [] };
        } catch (e: any) {
          if (String(e?.message).includes("NOT_CONNECTED")) {
            return { error: "Google Calendar is not connected." };
          }
          return { error: String(e?.message ?? e) };
        }
      },
    });

    // ===== Tool: email_list_messages (Gmail) =====
    const emailListTool = tool({
      description: "List the user's Gmail messages matching a Gmail search query (e.g. 'is:unread from:boss@example.com').",
      inputSchema: z.object({
        query: z.string().default(""),
        limit: z.number().int().min(1).max(25).default(10),
      }),
      execute: async ({ query, limit }) => {
        try {
          const list = await gatewayCall({
            connectorId: "gmail",
            path: "/gmail/v1/users/me/messages",
            query: { q: query, maxResults: limit },
          });
          const ids = ((list as any)?.messages ?? []).slice(0, limit);
          // Fetch metadata for each
          const messages = await Promise.all(ids.map(async (m: any) => {
            try {
              const full = await gatewayCall({
                connectorId: "gmail",
                path: `/gmail/v1/users/me/messages/${m.id}`,
                query: { format: "metadata", metadataHeaders: "Subject,From,Date" },
              });
              const headers = ((full as any)?.payload?.headers ?? []) as Array<{ name: string; value: string }>;
              const h = (n: string) => headers.find((x) => x.name === n)?.value ?? "";
              return { id: m.id, snippet: (full as any)?.snippet ?? "", from: h("From"), subject: h("Subject"), date: h("Date") };
            } catch {
              return { id: m.id, error: "fetch failed" };
            }
          }));
          return { ok: true, messages };
        } catch (e: any) {
          if (String(e?.message).includes("NOT_CONNECTED")) {
            return { error: "Gmail is not connected." };
          }
          return { error: String(e?.message ?? e) };
        }
      },
    });

    // ===== Tool: email_send_draft =====
    const emailDraftTool = tool({
      description: "Create a Gmail DRAFT (never sends directly). Returns the draft id so the user can review and send from Gmail.",
      inputSchema: z.object({
        to: z.string().email(),
        subject: z.string(),
        body: z.string(),
      }),
      execute: async ({ to, subject, body }) => {
        try {
          const rfc = [
            `To: ${to}`,
            `Subject: ${subject}`,
            "Content-Type: text/plain; charset=utf-8",
            "",
            body,
          ].join("\r\n");
          const raw = btoa(unescape(encodeURIComponent(rfc))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
          const data = await gatewayCall({
            connectorId: "gmail",
            path: "/gmail/v1/users/me/drafts",
            method: "POST",
            body: { message: { raw } },
          });
          return { ok: true, draftId: (data as any)?.id, link: "https://mail.google.com/mail/u/0/#drafts" };
        } catch (e: any) {
          if (String(e?.message).includes("NOT_CONNECTED")) {
            return { error: "Gmail is not connected." };
          }
          return { error: String(e?.message ?? e) };
        }
      },
    });

    // ===== Tool: db_query (SELECT-only) =====
    const dbQueryTool = tool({
      description: "Run a read-only SELECT (or WITH) SQL query against the user's Lovable database. Returns up to 100 rows as JSON. RLS still applies.",
      inputSchema: z.object({
        sql: z.string().min(1),
      }),
      execute: async ({ sql }) => {
        // userClient runs as the authenticated user, so RLS applies
        const { data, error } = await (userClient as any).rpc("run_user_select", { query_text: sql });
        if (error) return { error: error.message };
        return { ok: true, rows: data ?? [], rowCount: Array.isArray(data) ? data.length : 0 };
      },
    });

    // ===== Tool: call_custom_api =====
    // Load enabled custom APIs so the tool description enumerates them.
    const { data: customApiRows } = await supabase
      .from("custom_apis")
      .select("name,description,base_url,auth_header_name,auth_header_value,default_headers,enabled")
      .eq("user_id", user.id)
      .eq("enabled", true);
    const apiList = (customApiRows ?? []) as Array<{
      name: string; description: string; base_url: string;
      auth_header_name: string | null; auth_header_value: string | null;
      default_headers: Record<string, string>;
    }>;
    const apiCatalog = apiList.length === 0
      ? "(none configured yet — user can add APIs at /apis)"
      : apiList.map((a) => `- ${a.name}: ${a.base_url} — ${a.description || "no description"}`).join("\n");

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
          let parsed: unknown = text;
          try { parsed = JSON.parse(text); } catch { /* keep as text */ }
          const out = typeof parsed === "string" ? parsed.slice(0, 8000) : parsed;
          return { ok: res.ok, status: res.status, body: out };
        } catch (e: any) {
          return { error: String(e?.message ?? e) };
        }
      },
    });

    const rawTools = {
      ...baseTools,
      ...mcpTools,
      propose_plan: proposePlanTool,
      spawn_subagent: spawnSubagentTool,
      web_search: webSearchTool,
      browse_url: browseUrlTool,
      calendar_list_events: calendarListTool,
      email_list_messages: emailListTool,
      email_send_draft: emailDraftTool,
      db_query: dbQueryTool,
      call_custom_api: callCustomApiTool,
    };

    // Wrap every tool with a danger-detection / approval gate.
    // propose_plan and spawn_subagent are exempt from the danger gate (their own approval/scoping handles safety).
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

          // Check allowlist
          const signature = commandSignature(toolName, input);
          const { data: allow } = await supabase
            .from("danger_allowlist")
            .select("id")
            .eq("user_id", user.id)
            .eq("tool_name", toolName)
            .eq("command_signature", signature)
            .maybeSingle();
          if (allow) {
            const started = Date.now();
            try {
              const out = origExecute ? await origExecute(input, ctx) : undefined;
              await supabase.from("tool_audit_log").insert({
                user_id: user.id,
                thread_id: threadId,
                tool_name: toolName,
                tool_call_id: toolCallId,
                input: input as object,
                output: out as object,
                severity: verdict.severity,
                reason: `${verdict.reason} (allowlisted)`,
                status: "completed",
                duration_ms: Date.now() - started,
              });
              return out;
            } catch (e) {
              await supabase.from("tool_audit_log").insert({
                user_id: user.id,
                thread_id: threadId,
                tool_name: toolName,
                tool_call_id: toolCallId,
                input: input as object,
                severity: verdict.severity,
                reason: verdict.reason,
                status: "failed",
                duration_ms: Date.now() - started,
              });
              throw e;
            }
          }

          // Check existing approval
          const { data: existing } = await supabase
            .from("tool_approvals")
            .select("decision, approve_forever")
            .eq("tool_call_id", toolCallId)
            .maybeSingle();

          if (existing?.decision === "approved") {
            const started = Date.now();
            const out = origExecute ? await origExecute(input, ctx) : undefined;
            if (existing.approve_forever) {
              await supabase.from("danger_allowlist").upsert({
                user_id: user.id,
                tool_name: toolName,
                command_signature: signature,
              }, { onConflict: "user_id,tool_name,command_signature" });
            }
            await supabase.from("tool_audit_log").insert({
              user_id: user.id,
              thread_id: threadId,
              tool_name: toolName,
              tool_call_id: toolCallId,
              input: input as object,
              output: out as object,
              severity: verdict.severity,
              reason: verdict.reason,
              status: "completed",
              duration_ms: Date.now() - started,
            });
            return out;
          }
          if (existing?.decision === "denied") {
            await supabase.from("tool_audit_log").insert({
              user_id: user.id,
              thread_id: threadId,
              tool_name: toolName,
              tool_call_id: toolCallId,
              input: input as object,
              severity: verdict.severity,
              reason: verdict.reason,
              status: "denied",
            });
            return { __denied: true, reason: verdict.reason, tool: toolName };
          }

          // No decision yet: create pending approval + audit row, return sentinel.
          await supabase.from("tool_approvals").upsert({
            user_id: user.id,
            thread_id: threadId,
            tool_call_id: toolCallId,
            tool_name: toolName,
            decision: "pending",
          }, { onConflict: "tool_call_id" });
          await supabase.from("tool_audit_log").insert({
            user_id: user.id,
            thread_id: threadId,
            tool_name: toolName,
            tool_call_id: toolCallId,
            input: input as object,
            severity: verdict.severity,
            reason: verdict.reason,
            status: "pending",
          });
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

    const result = streamText({
      model: gateway("google/gemini-3-flash-preview"),
      system: SYSTEM + memoryBlock + skillAppend,
      messages: await convertToModelMessages(messages),
      tools: mergedTools,
      stopWhen: stepCountIs(50),
    });

    return result.toUIMessageStreamResponse({
      originalMessages: messages,
      headers: corsHeaders,
      onFinish: async ({ responseMessage }) => {
        try {
          await supabase.from("chat_messages").insert({
            thread_id: threadId,
            user_id: user.id,
            role: "assistant",
            parts: responseMessage.parts as unknown as object,
          });
          await supabase
            .from("chat_threads")
            .update({ updated_at: new Date().toISOString() })
            .eq("id", threadId);

          // Fire-and-forget memory extraction
          const assistantText = (responseMessage.parts as any[])
            .filter((p: any) => p.type === "text")
            .map((p: any) => p.text)
            .join("\n");
          if (lastUserText && assistantText) {
            const url = `${Deno.env.get("SUPABASE_URL")}/functions/v1/memory-extract`;
            fetch(url, {
              method: "POST",
              headers: {
                "Content-Type": "application/json",
                Authorization: authHeader,
                apikey: Deno.env.get("SUPABASE_PUBLISHABLE_KEY") ?? Deno.env.get("SUPABASE_ANON_KEY") ?? "",
              },
              body: JSON.stringify({ threadId, userText: lastUserText, assistantText }),
            }).catch((e) => console.error("memory-extract dispatch failed", e));
          }
        } catch (e) {
          console.error("persist assistant failed", e);
        }
      },
      onError: (err) => {
        console.error("stream error", err);
        return "Stream error";
      },
    });
  } catch (err) {
    console.error("chat handler error", err);
    return new Response(JSON.stringify({ error: String(err) }), {
      status: 500,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }
});
