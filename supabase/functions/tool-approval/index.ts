import { createClient } from "npm:@supabase/supabase-js@2.45.0";
import { z } from "npm:zod@4";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
};

const BodySchema = z.object({
  toolCallId: z.string().min(1),
  decision: z.enum(["approve", "deny"]),
  forever: z.boolean().optional().default(false),
});

Deno.serve({ port: Number(Deno.env.get("PORT") ?? 8000) }, async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });
  try {
    const authHeader = req.headers.get("Authorization");
    if (!authHeader) {
      return new Response(JSON.stringify({ error: "Unauthorized" }), {
        status: 401, headers: { ...corsHeaders, "Content-Type": "application/json" },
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
        status: 401, headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }

    const parsed = BodySchema.safeParse(await req.json());
    if (!parsed.success) {
      return new Response(JSON.stringify({ error: parsed.error.flatten() }), {
        status: 400, headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }
    const { toolCallId, decision, forever } = parsed.data;

    // Verify ownership through tool_approvals row
    const { data: approval } = await supabase
      .from("tool_approvals")
      .select("id, user_id, thread_id, tool_name, decision")
      .eq("tool_call_id", toolCallId)
      .maybeSingle();
    if (!approval || approval.user_id !== user.id) {
      return new Response(JSON.stringify({ error: "Not found" }), {
        status: 404, headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }
    if (approval.decision !== "pending") {
      return new Response(JSON.stringify({ error: "Already decided", decision: approval.decision }), {
        status: 409, headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }

    const newDecision = decision === "approve" ? "approved" : "denied";
    await supabase.from("tool_approvals").update({
      decision: newDecision,
      approve_forever: forever && decision === "approve",
      decided_at: new Date().toISOString(),
      decided_by: user.id,
    }).eq("tool_call_id", toolCallId);

    // Update most recent matching audit row
    await supabase.from("tool_audit_log").update({
      status: newDecision,
    }).eq("tool_call_id", toolCallId).eq("status", "pending");

    return new Response(JSON.stringify({ ok: true, decision: newDecision }), {
      status: 200, headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  } catch (err) {
    console.error("tool-approval error", err);
    return new Response(JSON.stringify({ error: String(err) }), {
      status: 500, headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }
});
