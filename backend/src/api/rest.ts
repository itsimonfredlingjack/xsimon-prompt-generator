/**
 * REST API replacing direct Supabase PostgREST queries.
 * Base path: /api/v1
 *
 * SQL safety: never interpolate client-provided column names, body keys,
 * filters, or order expressions. Every resource has explicit allowlists.
 */

import { authenticateRequest, unauthorizedResponse } from "../auth.ts";
import { corsHeaders, jsonResponse } from "../cors.ts";
import { decodeRow, getDb, newId, nowIso } from "../db.ts";
import { LOCAL_USER_ID } from "../paths.ts";

type TableConfig = {
  table: string;
  /** Columns that may appear in SELECT results (documentation + validation). */
  readable: readonly string[];
  /** Columns allowed in WHERE equality / IN filters. */
  filterable: readonly string[];
  /** Columns allowed in ORDER BY. */
  sortable: readonly string[];
  /** Columns clients may set on INSERT/PATCH (server still injects ownership). */
  writable: readonly string[];
  jsonCols?: readonly string[];
  boolCols?: readonly string[];
  userScoped?: boolean;
  userCol?: string;
  /** Fixed default order: { col, dir } from allowlist only. */
  orderDefault?: { col: string; dir: "ASC" | "DESC" };
};

const TABLES: Record<string, TableConfig> = {
  profiles: {
    table: "profiles",
    userScoped: true,
    userCol: "user_id",
    readable: ["id", "user_id", "full_name", "job_title", "avatar_url", "created_at", "updated_at"],
    filterable: ["id", "user_id"],
    sortable: ["created_at", "updated_at"],
    writable: ["full_name", "job_title", "avatar_url"],
  },
  chat_threads: {
    table: "chat_threads",
    userScoped: true,
    orderDefault: { col: "updated_at", dir: "DESC" },
    readable: ["id", "user_id", "title", "model", "created_at", "updated_at"],
    filterable: ["id", "user_id", "title", "model"],
    sortable: ["created_at", "updated_at", "title"],
    writable: ["title", "model", "created_at", "updated_at"],
  },
  chat_messages: {
    table: "chat_messages",
    userScoped: true,
    jsonCols: ["parts"],
    orderDefault: { col: "created_at", dir: "ASC" },
    readable: ["id", "thread_id", "user_id", "role", "parts", "created_at"],
    filterable: ["id", "thread_id", "user_id", "role"],
    sortable: ["created_at"],
    writable: ["thread_id", "role", "parts", "created_at"],
  },
  agent_memories: {
    table: "agent_memories",
    userScoped: true,
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: [
      "id",
      "user_id",
      "content",
      "category",
      "source_thread_id",
      "created_at",
      "updated_at",
    ],
    filterable: ["id", "user_id", "category", "source_thread_id"],
    sortable: ["created_at", "updated_at"],
    writable: ["content", "category", "source_thread_id", "created_at", "updated_at"],
  },
  skills: {
    table: "skills",
    userScoped: true,
    jsonCols: ["tags"],
    boolCols: ["enabled"],
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: [
      "id",
      "user_id",
      "name",
      "description",
      "system_prompt",
      "tags",
      "source",
      "enabled",
      "created_at",
      "updated_at",
    ],
    filterable: ["id", "user_id", "name", "source", "enabled"],
    sortable: ["created_at", "updated_at", "name"],
    writable: [
      "name",
      "description",
      "system_prompt",
      "tags",
      "source",
      "enabled",
      "created_at",
      "updated_at",
    ],
  },
  mcp_servers: {
    table: "mcp_servers",
    userScoped: true,
    jsonCols: ["tool_names"],
    boolCols: ["enabled"],
    orderDefault: { col: "name", dir: "ASC" },
    readable: [
      "id",
      "user_id",
      "name",
      "url",
      "bearer_token",
      "enabled",
      "status",
      "status_message",
      "tool_count",
      "tool_names",
      "last_checked_at",
      "created_at",
      "updated_at",
    ],
    filterable: ["id", "user_id", "name", "enabled", "status"],
    sortable: ["name", "created_at", "updated_at"],
    writable: [
      "name",
      "url",
      "bearer_token",
      "enabled",
      "status",
      "status_message",
      "tool_count",
      "tool_names",
      "last_checked_at",
      "created_at",
      "updated_at",
    ],
  },
  agent_plans: {
    table: "agent_plans",
    userScoped: true,
    jsonCols: ["steps"],
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: [
      "id",
      "user_id",
      "thread_id",
      "title",
      "steps",
      "estimated_tool_calls",
      "status",
      "decided_at",
      "created_at",
    ],
    filterable: ["id", "user_id", "thread_id", "status"],
    sortable: ["created_at"],
    writable: [
      "thread_id",
      "title",
      "steps",
      "estimated_tool_calls",
      "status",
      "decided_at",
      "created_at",
    ],
  },
  tool_approvals: {
    table: "tool_approvals",
    userScoped: true,
    boolCols: ["approve_forever"],
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: [
      "id",
      "user_id",
      "thread_id",
      "tool_call_id",
      "tool_name",
      "decision",
      "approve_forever",
      "decided_at",
      "decided_by",
      "created_at",
    ],
    filterable: ["id", "user_id", "thread_id", "tool_call_id", "decision"],
    sortable: ["created_at"],
    writable: [
      "thread_id",
      "tool_call_id",
      "tool_name",
      "decision",
      "approve_forever",
      "decided_at",
      "decided_by",
      "created_at",
    ],
  },
  tool_audit_log: {
    table: "tool_audit_log",
    userScoped: true,
    jsonCols: ["input", "output"],
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: [
      "id",
      "user_id",
      "thread_id",
      "tool_name",
      "tool_call_id",
      "input",
      "output",
      "severity",
      "reason",
      "status",
      "duration_ms",
      "message_id",
      "created_at",
      "updated_at",
    ],
    filterable: ["id", "user_id", "thread_id", "tool_name", "status", "severity"],
    sortable: ["created_at", "updated_at"],
    writable: [
      "thread_id",
      "tool_name",
      "tool_call_id",
      "input",
      "output",
      "severity",
      "reason",
      "status",
      "duration_ms",
      "message_id",
      "created_at",
      "updated_at",
    ],
  },
  danger_allowlist: {
    table: "danger_allowlist",
    userScoped: true,
    readable: ["id", "user_id", "tool_name", "command_signature", "created_at"],
    filterable: ["id", "user_id", "tool_name"],
    sortable: ["created_at"],
    writable: ["tool_name", "command_signature", "created_at"],
  },
  custom_apis: {
    table: "custom_apis",
    userScoped: true,
    jsonCols: ["default_headers"],
    boolCols: ["enabled"],
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: [
      "id",
      "user_id",
      "name",
      "description",
      "base_url",
      "auth_header_name",
      "auth_header_value",
      "default_headers",
      "enabled",
      "created_at",
      "updated_at",
    ],
    filterable: ["id", "user_id", "name", "enabled"],
    sortable: ["created_at", "updated_at", "name"],
    writable: [
      "name",
      "description",
      "base_url",
      "auth_header_name",
      "auth_header_value",
      "default_headers",
      "enabled",
      "created_at",
      "updated_at",
    ],
  },
  storage_watchers: {
    table: "storage_watchers",
    userScoped: true,
    jsonCols: ["event_types"],
    boolCols: ["enabled"],
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: [
      "id",
      "user_id",
      "bucket",
      "path_prefix",
      "event_types",
      "instructions",
      "enabled",
      "last_triggered_at",
      "created_at",
      "updated_at",
    ],
    filterable: ["id", "user_id", "bucket", "enabled"],
    sortable: ["created_at", "updated_at"],
    writable: [
      "bucket",
      "path_prefix",
      "event_types",
      "instructions",
      "enabled",
      "last_triggered_at",
      "created_at",
      "updated_at",
    ],
  },
  bugs: {
    table: "bugs",
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: [
      "id",
      "tracking_id",
      "title",
      "description",
      "status",
      "severity",
      "reporter_id",
      "assignee_id",
      "project_id",
      "environment",
      "expected_behavior",
      "actual_behavior",
      "steps_to_reproduce",
      "sla_deadline",
      "created_at",
      "updated_at",
    ],
    filterable: ["id", "tracking_id", "status", "severity", "reporter_id", "assignee_id", "project_id"],
    sortable: ["created_at", "updated_at", "severity", "status", "title"],
    writable: [
      "tracking_id",
      "title",
      "description",
      "status",
      "severity",
      "reporter_id",
      "assignee_id",
      "project_id",
      "environment",
      "expected_behavior",
      "actual_behavior",
      "steps_to_reproduce",
      "sla_deadline",
      "created_at",
      "updated_at",
    ],
  },
  comments: {
    table: "comments",
    orderDefault: { col: "created_at", dir: "ASC" },
    readable: ["id", "bug_id", "user_id", "content", "created_at", "updated_at"],
    filterable: ["id", "bug_id", "user_id"],
    sortable: ["created_at", "updated_at"],
    writable: ["bug_id", "user_id", "content", "created_at", "updated_at"],
  },
  activity_log: {
    table: "activity_log",
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: ["id", "bug_id", "user_id", "action", "old_value", "new_value", "created_at"],
    filterable: ["id", "bug_id", "user_id", "action"],
    sortable: ["created_at"],
    writable: ["bug_id", "user_id", "action", "old_value", "new_value", "created_at"],
  },
  attachments: {
    table: "attachments",
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: [
      "id",
      "bug_id",
      "user_id",
      "file_name",
      "file_path",
      "file_size",
      "mime_type",
      "created_at",
    ],
    filterable: ["id", "bug_id", "user_id"],
    sortable: ["created_at"],
    writable: ["bug_id", "user_id", "file_name", "file_path", "file_size", "mime_type", "created_at"],
  },
  company_settings: {
    table: "company_settings",
    userScoped: true,
    userCol: "user_id",
    readable: [
      "id",
      "user_id",
      "company_name",
      "company_website",
      "company_size",
      "industry",
      "phone",
      "address",
      "company_logo_url",
      "created_at",
      "updated_at",
    ],
    filterable: ["id", "user_id"],
    sortable: ["created_at", "updated_at"],
    writable: [
      "company_name",
      "company_website",
      "company_size",
      "industry",
      "phone",
      "address",
      "company_logo_url",
      "created_at",
      "updated_at",
    ],
  },
  notification_preferences: {
    table: "notification_preferences",
    userScoped: true,
    boolCols: [
      "email_on_new_bug",
      "email_on_assignment",
      "email_on_comment",
      "email_on_status_change",
      "email_on_sla_breach",
      "daily_digest",
    ],
    readable: [
      "id",
      "user_id",
      "email_on_new_bug",
      "email_on_assignment",
      "email_on_comment",
      "email_on_status_change",
      "email_on_sla_breach",
      "daily_digest",
      "created_at",
      "updated_at",
    ],
    filterable: ["id", "user_id"],
    sortable: ["created_at", "updated_at"],
    writable: [
      "email_on_new_bug",
      "email_on_assignment",
      "email_on_comment",
      "email_on_status_change",
      "email_on_sla_breach",
      "daily_digest",
      "created_at",
      "updated_at",
    ],
  },
  invitations: {
    table: "invitations",
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: ["id", "email", "role", "invited_by", "status", "expires_at", "created_at"],
    filterable: ["id", "email", "role", "status", "invited_by"],
    sortable: ["created_at", "expires_at"],
    writable: ["email", "role", "invited_by", "status", "expires_at", "created_at"],
  },
  projects: {
    table: "projects",
    orderDefault: { col: "created_at", dir: "DESC" },
    readable: ["id", "name", "description", "created_by", "created_at", "updated_at"],
    filterable: ["id", "name", "created_by"],
    sortable: ["created_at", "updated_at", "name"],
    writable: ["name", "description", "created_by", "created_at", "updated_at"],
  },
  prompts: {
    table: "prompts",
    userScoped: true,
    jsonCols: ["tags"],
    orderDefault: { col: "updated_at", dir: "DESC" },
    readable: [
      "id",
      "user_id",
      "title",
      "status",
      "current_version_id",
      "tags",
      "created_at",
      "updated_at",
    ],
    filterable: ["id", "user_id", "title", "status", "current_version_id"],
    sortable: ["created_at", "updated_at", "title", "status"],
    writable: ["title", "status", "current_version_id", "tags", "created_at", "updated_at"],
  },
  prompt_versions: {
    table: "prompt_versions",
    userScoped: true,
    jsonCols: ["sections", "metadata"],
    orderDefault: { col: "version_number", dir: "DESC" },
    readable: [
      "id",
      "prompt_id",
      "user_id",
      "version_number",
      "raw_input",
      "built_prompt",
      "sections",
      "metadata",
      "created_at",
    ],
    filterable: ["id", "prompt_id", "user_id", "version_number"],
    sortable: ["created_at", "version_number"],
    writable: [
      "prompt_id",
      "version_number",
      "raw_input",
      "built_prompt",
      "sections",
      "metadata",
      "created_at",
    ],
  },
  prompt_techniques: {
    table: "prompt_techniques",
    jsonCols: ["examples", "tags"],
    boolCols: ["enabled"],
    orderDefault: { col: "term", dir: "ASC" },
    readable: [
      "id",
      "slug",
      "domain",
      "term",
      "definition",
      "examples",
      "tags",
      "enabled",
      "created_at",
      "updated_at",
    ],
    filterable: ["id", "slug", "domain", "term", "enabled"],
    sortable: ["term", "domain", "created_at", "updated_at"],
    writable: [
      "slug",
      "domain",
      "term",
      "definition",
      "examples",
      "tags",
      "enabled",
      "created_at",
      "updated_at",
    ],
  },
};

function encodeValue(key: string, value: unknown, cfg: TableConfig): unknown {
  if (cfg.jsonCols?.includes(key) && value != null && typeof value !== "string") {
    return JSON.stringify(value);
  }
  if (cfg.boolCols?.includes(key) && typeof value === "boolean") {
    return value ? 1 : 0;
  }
  return value;
}

function isAllowed(col: string, list: readonly string[]): boolean {
  return list.includes(col);
}

/** Parse order: "col.asc" | "col.desc" | "col ASC" — column must be allowlisted. */
function parseOrder(
  raw: string | null,
  cfg: TableConfig,
): { ok: true; col: string; dir: "ASC" | "DESC" } | { ok: false; error: string } | { ok: true; col: null } {
  if (!raw) {
    if (cfg.orderDefault) return { ok: true, col: cfg.orderDefault.col, dir: cfg.orderDefault.dir };
    return { ok: true, col: null };
  }
  const normalized = raw.trim().replace(/\s+/g, " ");
  // Strict grammar only — rejects commas, semicolons, subqueries, multi-column orders.
  const m = normalized.match(
    /^([a-zA-Z_][a-zA-Z0-9_]*)(?:\.(asc|desc)| (asc|desc))?$/i,
  );
  if (!m) {
    return { ok: false, error: `Invalid order expression: ${raw}` };
  }
  const col = m[1];
  const dirRaw = (m[2] || m[3] || "asc").toLowerCase();
  const dir: "ASC" | "DESC" = dirRaw === "desc" ? "DESC" : "ASC";
  if (!isAllowed(col, cfg.sortable)) {
    return { ok: false, error: `Order column not allowed: ${col}` };
  }
  return { ok: true, col, dir };
}

function parseQuery(url: URL, cfg: TableConfig): {
  ok: true;
  eq: Record<string, string>;
  inVals: Record<string, string[]>;
  order: { col: string; dir: "ASC" | "DESC" } | null;
  limit: number | null;
  single: boolean;
  maybeSingle: boolean;
} | { ok: false; error: string } {
  const eq: Record<string, string> = {};
  const inVals: Record<string, string[]> = {};
  let orderRaw: string | null = null;
  let limit: number | null = null;
  let single = false;
  let maybeSingle = false;

  for (const [k, v] of url.searchParams.entries()) {
    if (k === "order") {
      orderRaw = v;
      continue;
    }
    if (k === "limit") {
      const n = Number(v);
      if (!Number.isFinite(n) || n < 0 || n > 10_000 || !Number.isInteger(n)) {
        return { ok: false, error: "Invalid limit" };
      }
      limit = n;
      continue;
    }
    if (k === "single") {
      single = v === "1" || v === "true";
      continue;
    }
    if (k === "maybeSingle") {
      maybeSingle = v === "1" || v === "true";
      continue;
    }
    if (k.endsWith(".in")) {
      const col = k.slice(0, -3);
      if (!/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(col) || !isAllowed(col, cfg.filterable)) {
        return { ok: false, error: `Filter column not allowed: ${col}` };
      }
      inVals[col] = v.split(",").filter(Boolean);
      continue;
    }
    if (k.endsWith(".eq") || !k.includes(".")) {
      const col = k.endsWith(".eq") ? k.slice(0, -3) : k;
      if (!/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(col) || !isAllowed(col, cfg.filterable)) {
        return { ok: false, error: `Filter column not allowed: ${col}` };
      }
      eq[col] = v;
      continue;
    }
    return { ok: false, error: `Unknown query parameter: ${k}` };
  }

  const orderParsed = parseOrder(orderRaw, cfg);
  if (!orderParsed.ok) return { ok: false, error: orderParsed.error };
  const order =
    orderParsed.col === null ? null : { col: orderParsed.col, dir: orderParsed.dir };

  return { ok: true, eq, inVals, order, limit, single, maybeSingle };
}

function pickWritable(
  body: Record<string, unknown>,
  cfg: TableConfig,
): { ok: true; data: Record<string, unknown> } | { ok: false; error: string } {
  const unknown = Object.keys(body).filter(
    (k) => k !== "id" && !isAllowed(k, cfg.writable),
  );
  // id is handled separately; user_id/ownership is server-set
  if (unknown.length) {
    return { ok: false, error: `Unknown or non-writable fields: ${unknown.join(", ")}` };
  }
  const data: Record<string, unknown> = {};
  for (const k of Object.keys(body)) {
    if (k === "id") continue;
    if (isAllowed(k, cfg.writable)) data[k] = body[k];
  }
  return { ok: true, data };
}

export async function handleApi(req: Request, path: string): Promise<Response> {
  if (req.method === "OPTIONS") {
    return new Response(null, { headers: corsHeaders });
  }

  const auth = authenticateRequest(req);
  if (!auth.ok) return unauthorizedResponse(corsHeaders, auth.status, auth.error);

  const db = getDb();
  const url = new URL(req.url);

  // Health / me
  if (path === "/api/v1/health" && req.method === "GET") {
    return jsonResponse({ ok: true, userId: auth.userId });
  }

  if (path === "/api/v1/me" && req.method === "GET") {
    const profile = db.prepare("SELECT * FROM profiles WHERE user_id = ?").get(LOCAL_USER_ID) as
      | Record<string, unknown>
      | undefined;
    return jsonResponse({
      user: {
        id: LOCAL_USER_ID,
        email: "local@xsimon",
        full_name: profile?.full_name ?? "Local User",
      },
      profile: profile ?? null,
    });
  }

  if (path === "/api/v1/me/profile" && (req.method === "PUT" || req.method === "PATCH")) {
    const body = (await req.json().catch(() => ({}))) as Record<string, unknown>;
    const allowed = ["full_name", "job_title", "avatar_url"] as const;
    const unknown = Object.keys(body).filter((k) => !allowed.includes(k as typeof allowed[number]));
    if (unknown.length) {
      return jsonResponse({ error: `Unknown or non-writable fields: ${unknown.join(", ")}` }, 400);
    }
    const now = nowIso();
    const existing = db.prepare("SELECT id FROM profiles WHERE user_id = ?").get(LOCAL_USER_ID) as
      | { id: string }
      | undefined;
    if (!existing) {
      const id = newId();
      db.prepare(
        `INSERT INTO profiles (id, user_id, full_name, job_title, avatar_url, updated_at)
         VALUES (?, ?, ?, ?, ?, ?)`,
      ).run(
        id,
        LOCAL_USER_ID,
        (body.full_name as string | undefined) ?? "Local User",
        (body.job_title as string | null | undefined) ?? null,
        (body.avatar_url as string | null | undefined) ?? null,
        now,
      );
    } else {
      const cur = db.prepare("SELECT * FROM profiles WHERE user_id = ?").get(LOCAL_USER_ID) as Record<
        string,
        unknown
      >;
      db.prepare(
        `UPDATE profiles SET full_name = ?, job_title = ?, avatar_url = ?, updated_at = ? WHERE user_id = ?`,
      ).run(
        (body.full_name !== undefined ? body.full_name : cur.full_name) as string | null,
        (body.job_title !== undefined ? body.job_title : cur.job_title) as string | null,
        (body.avatar_url !== undefined ? body.avatar_url : cur.avatar_url) as string | null,
        now,
        LOCAL_USER_ID,
      );
    }
    const profile = db.prepare("SELECT * FROM profiles WHERE user_id = ?").get(LOCAL_USER_ID);
    return jsonResponse(profile);
  }

  // Generic table routes: /api/v1/:table[/:id]
  const parts = path.replace(/^\/api\/v1\//, "").split("/").filter(Boolean);
  if (parts.length === 0) {
    return jsonResponse({ error: "Not found" }, 404);
  }

  const tableName = parts[0];
  const cfg = TABLES[tableName];
  if (!cfg) {
    return jsonResponse({ error: `Unknown resource: ${tableName}` }, 404);
  }

  // Table identifier is always from the static TABLES map — never from raw path segments beyond lookup.
  const tableSql = cfg.table;
  const userColSql = cfg.userCol ?? "user_id";
  if (!/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(tableSql) || !/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(userColSql)) {
    return jsonResponse({ error: "Internal resource misconfiguration" }, 500);
  }

  const id = parts[1];
  const q = parseQuery(url, cfg);
  if (!q.ok) {
    return jsonResponse({ error: q.error }, 400);
  }

  if (req.method === "GET") {
    const where: string[] = [];
    const params: unknown[] = [];
    if (cfg.userScoped) {
      where.push(`${userColSql} = ?`);
      params.push(LOCAL_USER_ID);
    }
    if (id) {
      where.push("id = ?");
      params.push(id);
    }
    for (const [col, val] of Object.entries(q.eq)) {
      // col already allowlisted
      where.push(`${col} = ?`);
      params.push(val);
    }
    for (const [col, vals] of Object.entries(q.inVals)) {
      if (!vals.length) continue;
      where.push(`${col} IN (${vals.map(() => "?").join(",")})`);
      params.push(...vals);
    }

    let sql = `SELECT * FROM ${tableSql}`;
    if (where.length) sql += ` WHERE ${where.join(" AND ")}`;
    if (q.order) {
      sql += ` ORDER BY ${q.order.col} ${q.order.dir}`;
    }
    if (q.limit != null) {
      sql += ` LIMIT ?`;
      params.push(q.limit);
    }

    // deno-lint-ignore no-explicit-any
    const rows = db.prepare(sql).all(...(params as any[])) as Record<string, unknown>[];
    const decoded = rows.map((r) =>
      decodeRow(r, cfg.jsonCols as string[] | undefined, cfg.boolCols as string[] | undefined)
    );

    if (id || q.single || q.maybeSingle) {
      if (!decoded.length) {
        if (q.maybeSingle) return jsonResponse(null);
        return jsonResponse({ error: "Not found" }, 404);
      }
      return jsonResponse(decoded[0]);
    }
    return jsonResponse(decoded);
  }

  if (req.method === "POST") {
    const body = (await req.json().catch(() => ({}))) as Record<string, unknown>;
    if (body == null || typeof body !== "object" || Array.isArray(body)) {
      return jsonResponse({ error: "Body must be a JSON object" }, 400);
    }
    const picked = pickWritable(body, cfg);
    if (!picked.ok) return jsonResponse({ error: picked.error }, 400);

    const rowId = typeof body.id === "string" && body.id ? body.id : newId();
    const now = nowIso();
    const data: Record<string, unknown> = { ...picked.data, id: rowId };
    if (cfg.userScoped) {
      data[userColSql] = LOCAL_USER_ID;
    }
    if (tableName === "chat_threads") {
      data.created_at = data.created_at ?? now;
      data.updated_at = data.updated_at ?? now;
      data.title = data.title ?? "New chat";
      data.model = data.model ?? "local";
    }
    if (tableName === "prompts") {
      data.created_at = data.created_at ?? now;
      data.updated_at = data.updated_at ?? now;
      data.title = data.title ?? "Untitled prompt";
      data.status = data.status ?? "draft";
      if (data.tags == null) data.tags = [];
    }
    if (tableName === "prompt_versions") {
      data.created_at = data.created_at ?? now;
      if (data.raw_input == null) data.raw_input = "";
      if (data.built_prompt == null) data.built_prompt = "";
      if (data.sections == null) data.sections = {};
      if (data.metadata == null) data.metadata = {};
    }
    if (tableName === "bugs" && !data.tracking_id) {
      data.tracking_id = `BUG-${Date.now().toString(36).toUpperCase()}`;
    }
    if (tableName === "invitations" && !data.expires_at) {
      data.expires_at = new Date(Date.now() + 7 * 864e5).toISOString();
    }
    // Ensure timestamps when column exists and writable
    if (cfg.writable.includes("created_at") && data.created_at == null) data.created_at = now;
    if (cfg.writable.includes("updated_at") && data.updated_at == null) data.updated_at = now;

    // INSERT column list only from allowlisted identifiers + id / ownership.
    const finalCols = [
      ...new Set([
        "id",
        ...(cfg.userScoped ? [userColSql] : []),
        ...Object.keys(data).filter(
          (k) =>
            k === "id" ||
            (cfg.userScoped && k === userColSql) ||
            isAllowed(k, cfg.writable),
        ),
      ]),
    ];

    const placeholders = finalCols.map(() => "?").join(",");
    const values = finalCols.map((c) => encodeValue(c, data[c], cfg));
    try {
      db.prepare(
        `INSERT INTO ${tableSql} (${finalCols.join(",")}) VALUES (${placeholders})`,
      ).run(...(values as any[]));
    } catch (e) {
      return jsonResponse({ error: String(e) }, 400);
    }
    const row = db.prepare(`SELECT * FROM ${tableSql} WHERE id = ?`).get(rowId) as Record<
      string,
      unknown
    >;
    return jsonResponse(
      decodeRow(row, cfg.jsonCols as string[] | undefined, cfg.boolCols as string[] | undefined),
      201,
    );
  }

  if (req.method === "PATCH" || req.method === "PUT") {
    if (!id) return jsonResponse({ error: "id required" }, 400);
    const body = (await req.json().catch(() => ({}))) as Record<string, unknown>;
    if (body == null || typeof body !== "object" || Array.isArray(body)) {
      return jsonResponse({ error: "Body must be a JSON object" }, 400);
    }
    delete body.id;
    const picked = pickWritable(body, cfg);
    if (!picked.ok) return jsonResponse({ error: picked.error }, 400);
    // Reject empty client body before auto-touching updated_at.
    if (!Object.keys(picked.data).length) {
      return jsonResponse({ error: "empty body" }, 400);
    }

    const data = { ...picked.data };
    if (cfg.writable.includes("updated_at") && !("updated_at" in data)) {
      data.updated_at = nowIso();
    }
    const setKeys = Object.keys(data);
    if (!setKeys.length) return jsonResponse({ error: "empty body" }, 400);

    // Column names only from allowlist
    const sets = setKeys.map((k) => `${k} = ?`);
    const vals = setKeys.map((k) => encodeValue(k, data[k], cfg));
    vals.push(id);
    const bind: any[] = vals;
    if (cfg.userScoped) {
      bind.push(LOCAL_USER_ID);
      db.prepare(
        `UPDATE ${tableSql} SET ${sets.join(", ")} WHERE id = ? AND ${userColSql} = ?`,
      ).run(...bind);
    } else {
      db.prepare(`UPDATE ${tableSql} SET ${sets.join(", ")} WHERE id = ?`).run(...bind);
    }
    const row = db.prepare(`SELECT * FROM ${tableSql} WHERE id = ?`).get(id) as
      | Record<string, unknown>
      | undefined;
    if (!row) return jsonResponse({ error: "Not found" }, 404);
    return jsonResponse(
      decodeRow(row, cfg.jsonCols as string[] | undefined, cfg.boolCols as string[] | undefined),
    );
  }

  if (req.method === "DELETE") {
    if (!id) return jsonResponse({ error: "id required" }, 400);
    if (cfg.userScoped) {
      db.prepare(
        `DELETE FROM ${tableSql} WHERE id = ? AND ${userColSql} = ?`,
      ).run(id, LOCAL_USER_ID);
    } else {
      db.prepare(`DELETE FROM ${tableSql} WHERE id = ?`).run(id);
    }
    return jsonResponse({ ok: true });
  }

  return jsonResponse({ error: "Method not allowed" }, 405);
}

/** Test export: allowlist lookup */
export function getTableConfig(name: string): TableConfig | undefined {
  return TABLES[name];
}
