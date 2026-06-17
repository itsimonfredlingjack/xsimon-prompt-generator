import { createClient } from "npm:@supabase/supabase-js@2.45.0";
import { z } from "npm:zod@4";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-storage-watch-secret",
};

// Accepts either a manual fire payload or a Supabase Storage webhook payload.
const ManualSchema = z.object({
  bucket: z.string().min(1),
  path: z.string().default(""),
  event: z.enum(["INSERT", "UPDATE", "DELETE"]).default("INSERT"),
  testMode: z.boolean().optional(),
});

Deno.serve({ port: Number(Deno.env.get("PORT") ?? 8000) }, async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });
  try {
    const watchSecret = Deno.env.get("STORAGE_WATCH_SECRET");
    if (watchSecret) {
      const provided = req.headers.get("X-Storage-Watch-Secret");
      if (provided !== watchSecret) {
        return new Response(JSON.stringify({ error: "Unauthorized" }), {
          status: 401,
          headers: { ...corsHeaders, "Content-Type": "application/json" },
        });
      }
    }

    const body = await req.json().catch(() => ({}));

    // Normalize Supabase Storage webhook shape if present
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
        return new Response(JSON.stringify({ error: parsed.error.flatten() }), {
          status: 400, headers: { ...corsHeaders, "Content-Type": "application/json" },
        });
      }
      bucket = parsed.data.bucket;
      path = parsed.data.path;
      event = parsed.data.event;
    }

    const admin = createClient(
      Deno.env.get("SUPABASE_URL")!,
      Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!,
    );

    // Find matching enabled watchers
    const { data: watchers } = await admin
      .from("storage_watchers")
      .select("id,user_id,bucket,path_prefix,event_types,instructions")
      .eq("enabled", true)
      .eq("bucket", bucket);

    const matched = (watchers ?? []).filter((w: any) =>
      (w.event_types as string[]).includes(event) &&
      (!w.path_prefix || path.startsWith(w.path_prefix))
    );

    let fired = 0;
    for (const w of matched) {
      // Create a new chat thread for this fire
      const title = `Watcher: ${event} ${bucket}/${path}`.slice(0, 60);
      const { data: thread, error: tErr } = await admin
        .from("chat_threads")
        .insert({ user_id: w.user_id, title })
        .select("id")
        .single();
      if (tErr || !thread) continue;

      const msgText = `[Storage watcher fired]\nbucket: ${bucket}\npath: ${path}\nevent: ${event}\n\nInstructions:\n${w.instructions}`;
      await admin.from("chat_messages").insert({
        thread_id: thread.id,
        user_id: w.user_id,
        role: "user",
        parts: [{ type: "text", text: msgText }] as unknown as object,
      });

      await admin.from("storage_watchers")
        .update({ last_triggered_at: new Date().toISOString() })
        .eq("id", w.id);
      fired += 1;
    }

    return new Response(JSON.stringify({ ok: true, fired, matched: matched.length }), {
      status: 200, headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  } catch (err) {
    console.error("storage-watch error", err);
    return new Response(JSON.stringify({ error: String(err) }), {
      status: 500, headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }
});
