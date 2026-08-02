import { z } from "npm:zod@4";
import { corsHeaders, jsonResponse } from "../cors.ts";
import { getDb, newId, nowIso } from "../db.ts";
import { LOCAL_USER_ID } from "../paths.ts";

const ManualSchema = z.object({
  bucket: z.string().min(1),
  path: z.string().default(""),
  event: z.enum(["INSERT", "UPDATE", "DELETE"]).default("INSERT"),
  testMode: z.boolean().optional(),
});

export async function handleStorageWatch(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });
  try {
    const watchSecret = Deno.env.get("STORAGE_WATCH_SECRET");
    if (watchSecret) {
      const provided = req.headers.get("X-Storage-Watch-Secret");
      if (provided !== watchSecret) {
        return jsonResponse({ error: "Unauthorized" }, 401);
      }
    }

    const body = await req.json().catch(() => ({}));
    let bucket: string;
    let path: string;
    let event: string;
    if (typeof body?.record === "object" && body?.table === "objects") {
      bucket = String(body.record.bucket_id ?? "");
      path = String(body.record.name ?? "");
      event = (body.type ?? "INSERT").toUpperCase();
    } else {
      const parsed = ManualSchema.safeParse(body);
      if (!parsed.success) {
        return jsonResponse({ error: parsed.error.flatten() }, 400);
      }
      bucket = parsed.data.bucket;
      path = parsed.data.path;
      event = parsed.data.event;
    }

    const db = getDb();
    const watchers = db
      .prepare(
        `SELECT id,user_id,bucket,path_prefix,event_types,instructions FROM storage_watchers
         WHERE enabled = 1 AND bucket = ?`,
      )
      .all(bucket) as Array<{
      id: string;
      user_id: string;
      bucket: string;
      path_prefix: string;
      event_types: string;
      instructions: string;
    }>;

    const matched = watchers.filter((w) => {
      let types: string[] = [];
      try {
        types = JSON.parse(w.event_types);
      } catch {
        types = ["INSERT"];
      }
      return types.includes(event) && (!w.path_prefix || path.startsWith(w.path_prefix));
    });

    let fired = 0;
    for (const w of matched) {
      const title = `Watcher: ${event} ${bucket}/${path}`.slice(0, 60);
      const threadId = newId();
      const now = nowIso();
      db.prepare(
        `INSERT INTO chat_threads (id, user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)`,
      ).run(threadId, w.user_id || LOCAL_USER_ID, title, now, now);

      const msgText =
        `[Storage watcher fired]\nbucket: ${bucket}\npath: ${path}\nevent: ${event}\n\nInstructions:\n${w.instructions}`;
      db.prepare(
        `INSERT INTO chat_messages (id, thread_id, user_id, role, parts, created_at)
         VALUES (?, ?, ?, 'user', ?, ?)`,
      ).run(
        newId(),
        threadId,
        w.user_id || LOCAL_USER_ID,
        JSON.stringify([{ type: "text", text: msgText }]),
        now,
      );

      db.prepare(
        `UPDATE storage_watchers SET last_triggered_at = ?, updated_at = ? WHERE id = ?`,
      ).run(now, now, w.id);
      fired += 1;
    }

    return jsonResponse({ ok: true, fired, matched: matched.length });
  } catch (err) {
    console.error("storage-watch error", err);
    return jsonResponse({ error: String(err) }, 500);
  }
}
