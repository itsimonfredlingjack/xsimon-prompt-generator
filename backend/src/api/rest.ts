/**
 * REST API replacing direct Supabase PostgREST queries.
 * Base path: /api/v1
 */

import { authenticateRequest, unauthorizedResponse } from "../auth.ts";
import { corsHeaders, jsonResponse } from "../cors.ts";
import { decodeRow, getDb, newId, nowIso } from "../db.ts";
import { LOCAL_USER_ID } from "../paths.ts";

type TableConfig = {
  table: string;
  jsonCols?: string[];
  boolCols?: string[];
  userScoped?: boolean;
  userCol?: string;
  orderDefault?: string;
};

const TABLES: Record<string, TableConfig> = {
  profiles: { table: "profiles", userScoped: true, userCol: "user_id", boolCols: [] },
  chat_threads: { table: "chat_threads", userScoped: true, orderDefault: "updated_at DESC" },
  chat_messages: {
    table: "chat_messages",
    userScoped: true,
    jsonCols: ["parts"],
    orderDefault: "created_at ASC",
  },
  agent_memories: { table: "agent_memories", userScoped: true, orderDefault: "created_at DESC" },
  skills: {
    table: "skills",
    userScoped: true,
    jsonCols: ["tags"],
    boolCols: ["enabled"],
    orderDefault: "created_at DESC",
  },
  mcp_servers: {
    table: "mcp_servers",
    userScoped: true,
    jsonCols: ["tool_names"],
    boolCols: ["enabled"],
    orderDefault: "name ASC",
  },
  agent_plans: {
    table: "agent_plans",
    userScoped: true,
    jsonCols: ["steps"],
    orderDefault: "created_at DESC",
  },
  tool_approvals: {
    table: "tool_approvals",
    userScoped: true,
    boolCols: ["approve_forever"],
    orderDefault: "created_at DESC",
  },
  tool_audit_log: {
    table: "tool_audit_log",
    userScoped: true,
    jsonCols: ["input", "output"],
    orderDefault: "created_at DESC",
  },
  danger_allowlist: { table: "danger_allowlist", userScoped: true },
  custom_apis: {
    table: "custom_apis",
    userScoped: true,
    jsonCols: ["default_headers"],
    boolCols: ["enabled"],
    orderDefault: "created_at DESC",
  },
  storage_watchers: {
    table: "storage_watchers",
    userScoped: true,
    jsonCols: ["event_types"],
    boolCols: ["enabled"],
    orderDefault: "created_at DESC",
  },
  bugs: { table: "bugs", orderDefault: "created_at DESC" },
  comments: { table: "comments", orderDefault: "created_at ASC" },
  activity_log: { table: "activity_log", orderDefault: "created_at DESC" },
  attachments: { table: "attachments", orderDefault: "created_at DESC" },
  company_settings: { table: "company_settings", userScoped: true, userCol: "user_id" },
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
  },
  invitations: { table: "invitations", orderDefault: "created_at DESC" },
  projects: { table: "projects", orderDefault: "created_at DESC" },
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

function parseQuery(url: URL) {
  const eq: Record<string, string> = {};
  const inVals: Record<string, string[]> = {};
  let order: string | null = null;
  let limit: number | null = null;
  let single = false;
  let maybeSingle = false;

  for (const [k, v] of url.searchParams.entries()) {
    if (k === "order") order = v;
    else if (k === "limit") limit = Number(v);
    else if (k === "single") single = v === "1" || v === "true";
    else if (k === "maybeSingle") maybeSingle = v === "1" || v === "true";
    else if (k.endsWith(".in")) {
      const col = k.slice(0, -3);
      inVals[col] = v.split(",").filter(Boolean);
    } else if (k.endsWith(".eq") || !k.includes(".")) {
      const col = k.endsWith(".eq") ? k.slice(0, -3) : k;
      eq[col] = v;
    }
  }
  return { eq, inVals, order, limit, single, maybeSingle };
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
    const body = await req.json().catch(() => ({}));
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
        body.full_name ?? "Local User",
        body.job_title ?? null,
        body.avatar_url ?? null,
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
        body.full_name ?? cur.full_name,
        body.job_title !== undefined ? body.job_title : cur.job_title,
        body.avatar_url !== undefined ? body.avatar_url : cur.avatar_url,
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

  const id = parts[1];
  const q = parseQuery(url);

  if (req.method === "GET") {
    const where: string[] = [];
    const params: unknown[] = [];
    if (cfg.userScoped) {
      where.push(`${cfg.userCol ?? "user_id"} = ?`);
      params.push(LOCAL_USER_ID);
    }
    if (id) {
      where.push("id = ?");
      params.push(id);
    }
    for (const [col, val] of Object.entries(q.eq)) {
      where.push(`${col} = ?`);
      params.push(val);
    }
    for (const [col, vals] of Object.entries(q.inVals)) {
      if (!vals.length) continue;
      where.push(`${col} IN (${vals.map(() => "?").join(",")})`);
      params.push(...vals);
    }

    let sql = `SELECT * FROM ${cfg.table}`;
    if (where.length) sql += ` WHERE ${where.join(" AND ")}`;
    const order = q.order ?? cfg.orderDefault;
    if (order) {
      // order format: col.asc | col.desc | "col ASC"
      const o = order.includes(" ")
        ? order
        : order.replace(".", " ").replace(/asc/i, "ASC").replace(/desc/i, "DESC");
      sql += ` ORDER BY ${o}`;
    }
    if (q.limit) {
      sql += ` LIMIT ?`;
      params.push(q.limit);
    }

    // deno-lint-ignore no-explicit-any
    const rows = db.prepare(sql).all(...(params as any[])) as Record<string, unknown>[];
    const decoded = rows.map((r) => decodeRow(r, cfg.jsonCols, cfg.boolCols));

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
    const rowId = (body.id as string) || newId();
    const now = nowIso();
    const data: Record<string, unknown> = { ...body, id: rowId };
    if (cfg.userScoped) {
      data[cfg.userCol ?? "user_id"] = LOCAL_USER_ID;
    }
    if (tableName === "chat_threads") {
      data.created_at = data.created_at ?? now;
      data.updated_at = data.updated_at ?? now;
      data.title = data.title ?? "New chat";
      data.model = data.model ?? "local";
    }
    if (tableName === "bugs" && !data.tracking_id) {
      data.tracking_id = `BUG-${Date.now().toString(36).toUpperCase()}`;
    }
    if (tableName === "invitations" && !data.expires_at) {
      data.expires_at = new Date(Date.now() + 7 * 864e5).toISOString();
    }

    const cols = Object.keys(data);
    const placeholders = cols.map(() => "?").join(",");
    const values = cols.map((c) => encodeValue(c, data[c], cfg));
    try {
      db.prepare(
        `INSERT INTO ${cfg.table} (${cols.join(",")}) VALUES (${placeholders})`,
      ).run(...(values as any[]));
    } catch (e) {
      return jsonResponse({ error: String(e) }, 400);
    }
    const row = db.prepare(`SELECT * FROM ${cfg.table} WHERE id = ?`).get(rowId) as Record<
      string,
      unknown
    >;
    return jsonResponse(decodeRow(row, cfg.jsonCols, cfg.boolCols), 201);
  }

  if (req.method === "PATCH" || req.method === "PUT") {
    if (!id) return jsonResponse({ error: "id required" }, 400);
    const body = (await req.json().catch(() => ({}))) as Record<string, unknown>;
    delete body.id;
    const keys = Object.keys(body);
    if (!keys.length) return jsonResponse({ error: "empty body" }, 400);

    // touch updated_at when present
    if (!("updated_at" in body)) {
      const cols = db.prepare(`PRAGMA table_info(${cfg.table})`).all() as Array<{ name: string }>;
      const hasUpdated = cols.some((c) => c.name === "updated_at");
      if (hasUpdated) body.updated_at = nowIso();
    }

    const sets = Object.keys(body).map((k) => `${k} = ?`);
    const vals = Object.keys(body).map((k) => encodeValue(k, body[k], cfg));
    vals.push(id);
    const bind: any[] = vals;
    if (cfg.userScoped) {
      bind.push(LOCAL_USER_ID);
      db.prepare(
        `UPDATE ${cfg.table} SET ${sets.join(", ")} WHERE id = ? AND ${cfg.userCol ?? "user_id"} = ?`,
      ).run(...bind);
    } else {
      db.prepare(`UPDATE ${cfg.table} SET ${sets.join(", ")} WHERE id = ?`).run(...bind);
    }
    const row = db.prepare(`SELECT * FROM ${cfg.table} WHERE id = ?`).get(id) as
      | Record<string, unknown>
      | undefined;
    if (!row) return jsonResponse({ error: "Not found" }, 404);
    return jsonResponse(decodeRow(row, cfg.jsonCols, cfg.boolCols));
  }

  if (req.method === "DELETE") {
    if (!id) return jsonResponse({ error: "id required" }, 400);
    if (cfg.userScoped) {
      db.prepare(
        `DELETE FROM ${cfg.table} WHERE id = ? AND ${cfg.userCol ?? "user_id"} = ?`,
      ).run(id, LOCAL_USER_ID);
    } else {
      db.prepare(`DELETE FROM ${cfg.table} WHERE id = ?`).run(id);
    }
    return jsonResponse({ ok: true });
  }

  return jsonResponse({ error: "Method not allowed" }, 405);
}
