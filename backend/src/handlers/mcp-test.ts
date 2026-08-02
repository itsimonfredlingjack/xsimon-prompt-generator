import { z } from "npm:zod@4";
import { authenticateRequest, unauthorizedResponse } from "../auth.ts";
import { corsHeaders, jsonResponse } from "../cors.ts";
import { getDb, nowIso } from "../db.ts";
import { LOCAL_USER_ID } from "../paths.ts";
import { mcpListTools } from "../lib/mcp.ts";

export async function handleMcpTest(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });

  try {
    const auth = authenticateRequest(req);
    if (!auth.ok) return unauthorizedResponse(corsHeaders, auth.status, auth.error);

    const Schema = z.object({
      url: z.string().url(),
      bearer_token: z.string().optional().nullable(),
      id: z.string().uuid().optional(),
    });
    const body = Schema.safeParse(await req.json());
    if (!body.success) {
      return jsonResponse({ error: body.error.flatten() }, 400);
    }

    const url = new URL(body.data.url);
    const isLocal =
      url.protocol === "http:" &&
      (url.hostname === "127.0.0.1" || url.hostname === "localhost");
    if (url.protocol !== "https:" && !isLocal) {
      return jsonResponse({ ok: false, error: "URL must be https (or local http)" });
    }

    const db = getDb();
    try {
      const tools = await mcpListTools({
        id: body.data.id ?? "test",
        name: "test",
        url: body.data.url,
        bearer_token: body.data.bearer_token ?? null,
      });
      const tool_names = tools.map((t) => t.name);

      if (body.data.id) {
        db.prepare(
          `UPDATE mcp_servers SET status = ?, status_message = NULL, tool_count = ?, tool_names = ?,
           last_checked_at = ?, updated_at = ? WHERE id = ? AND user_id = ?`,
        ).run(
          "ready",
          tool_names.length,
          JSON.stringify(tool_names),
          nowIso(),
          nowIso(),
          body.data.id,
          LOCAL_USER_ID,
        );
      }

      return jsonResponse({ ok: true, tool_names, tool_count: tool_names.length });
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      if (body.data.id) {
        db.prepare(
          `UPDATE mcp_servers SET status = ?, status_message = ?, last_checked_at = ?, updated_at = ?
           WHERE id = ? AND user_id = ?`,
        ).run("error", msg.slice(0, 500), nowIso(), nowIso(), body.data.id, LOCAL_USER_ID);
      }
      return jsonResponse({ ok: false, error: msg });
    }
  } catch (err) {
    return jsonResponse({ error: String(err) }, 500);
  }
}
