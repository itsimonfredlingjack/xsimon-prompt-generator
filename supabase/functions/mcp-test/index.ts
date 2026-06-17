import { createClient } from "npm:@supabase/supabase-js@2.45.0";
import { z } from "npm:zod@4";
import { mcpListTools } from "../_shared/mcp.ts";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
};

Deno.serve({ port: Number(Deno.env.get("PORT") ?? 8000) }, async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });

  try {
    const authHeader = req.headers.get("Authorization");
    if (!authHeader) {
      return new Response(JSON.stringify({ error: "Unauthorized" }), { status: 401, headers: { ...corsHeaders, "Content-Type": "application/json" } });
    }
    const userClient = createClient(
      Deno.env.get("SUPABASE_URL")!,
      Deno.env.get("SUPABASE_PUBLISHABLE_KEY") ?? Deno.env.get("SUPABASE_ANON_KEY")!,
      { global: { headers: { Authorization: authHeader } } },
    );
    const { data: { user } } = await userClient.auth.getUser();
    if (!user) {
      return new Response(JSON.stringify({ error: "Unauthorized" }), { status: 401, headers: { ...corsHeaders, "Content-Type": "application/json" } });
    }

    const Schema = z.object({
      url: z.string().url(),
      bearer_token: z.string().optional().nullable(),
      id: z.string().uuid().optional(),
    });
    const body = Schema.safeParse(await req.json());
    if (!body.success) {
      return new Response(JSON.stringify({ error: body.error.flatten() }), { status: 400, headers: { ...corsHeaders, "Content-Type": "application/json" } });
    }
    if (!body.data.url.startsWith("https://")) {
      return new Response(JSON.stringify({ ok: false, error: "URL must be https" }), { status: 200, headers: { ...corsHeaders, "Content-Type": "application/json" } });
    }

    try {
      const tools = await mcpListTools({
        id: body.data.id ?? "test",
        name: "test",
        url: body.data.url,
        bearer_token: body.data.bearer_token ?? null,
      });
      const tool_names = tools.map((t) => t.name);

      if (body.data.id) {
        const admin = createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!);
        await admin.from("mcp_servers").update({
          status: "ready",
          status_message: null,
          tool_count: tool_names.length,
          tool_names,
          last_checked_at: new Date().toISOString(),
        }).eq("id", body.data.id).eq("user_id", user.id);
      }

      return new Response(JSON.stringify({ ok: true, tool_names, tool_count: tool_names.length }), {
        headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      if (body.data.id) {
        const admin = createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!);
        await admin.from("mcp_servers").update({
          status: "error",
          status_message: msg.slice(0, 500),
          last_checked_at: new Date().toISOString(),
        }).eq("id", body.data.id).eq("user_id", user.id);
      }
      return new Response(JSON.stringify({ ok: false, error: msg }), { status: 200, headers: { ...corsHeaders, "Content-Type": "application/json" } });
    }
  } catch (err) {
    return new Response(JSON.stringify({ error: String(err) }), { status: 500, headers: { ...corsHeaders, "Content-Type": "application/json" } });
  }
});
