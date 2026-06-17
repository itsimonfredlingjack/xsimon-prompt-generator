import { createClient } from "npm:@supabase/supabase-js@2.45.0";
import { generateText } from "npm:ai@5";
import { z } from "npm:zod@4";
import { createLmStudioProvider } from "../_shared/ai-gateway.ts";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
};

const BodySchema = z.object({
  threadId: z.string().uuid(),
  userText: z.string().min(1),
  assistantText: z.string().min(1),
});

const EXTRACT_PROMPT = `You extract durable facts the assistant should remember about the user across future sessions.

Only extract:
- Stated preferences ("I prefer terse responses", "always use TypeScript")
- Recurring tasks or routines
- Ongoing project context (project names, stack choices, goals)
- Stable personal facts (role, timezone) the user explicitly mentioned

Do NOT extract:
- Transient one-off questions
- Information already obvious from the conversation
- Anything speculative

Reply ONLY with a JSON array of objects: [{"content": "...", "category": "preference|fact|project|recurring"}]
If nothing durable, reply [].`;

Deno.serve({ port: Number(Deno.env.get("PORT") ?? 8000) }, async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });
  try {
    const authHeader = req.headers.get("Authorization");
    if (!authHeader) {
      return new Response(JSON.stringify({ error: "Unauthorized" }), {
        status: 401, headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }
    const userClient = createClient(
      Deno.env.get("SUPABASE_URL")!,
      Deno.env.get("SUPABASE_PUBLISHABLE_KEY") ?? Deno.env.get("SUPABASE_ANON_KEY")!,
      { global: { headers: { Authorization: authHeader } } },
    );
    const { data: { user } } = await userClient.auth.getUser();
    if (!user) {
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
    const { threadId, userText, assistantText } = parsed.data;

    const lmStudioBase = Deno.env.get("LM_STUDIO_BASE_URL");
    if (!lmStudioBase) {
      return new Response(JSON.stringify({ error: "LM_STUDIO_BASE_URL is required" }), {
        status: 500, headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }
    const lmStudioModelId = Deno.env.get("LM_STUDIO_MODEL");
    if (!lmStudioModelId) {
      return new Response(JSON.stringify({ error: "LM_STUDIO_MODEL is required" }), {
        status: 500, headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }
    const lmStudio = createLmStudioProvider(lmStudioBase);

    const { text } = await generateText({
      model: lmStudio(lmStudioModelId),
      system: EXTRACT_PROMPT,
      prompt: `USER:\n${userText.slice(0, 2000)}\n\nASSISTANT:\n${assistantText.slice(0, 2000)}`,
    });

    let extracted: Array<{ content: string; category: string }> = [];
    try {
      const cleaned = text.trim().replace(/^```json\s*/i, "").replace(/```$/, "").trim();
      const j = JSON.parse(cleaned);
      if (Array.isArray(j)) extracted = j;
    } catch {
      extracted = [];
    }

    if (extracted.length === 0) {
      return new Response(JSON.stringify({ ok: true, added: 0 }), {
        status: 200, headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }

    const admin = createClient(
      Deno.env.get("SUPABASE_URL")!,
      Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!,
    );

    const { data: existing } = await admin
      .from("agent_memories")
      .select("content")
      .eq("user_id", user.id);
    const existingLower = new Set((existing ?? []).map((r: { content: string }) => String(r.content).toLowerCase().trim()));

    const validCategories = new Set(["preference", "fact", "project", "recurring"]);
    const rows = extracted
      .filter((m) => m && typeof m.content === "string" && m.content.trim().length > 3)
      .filter((m) => !existingLower.has(m.content.toLowerCase().trim()))
      .slice(0, 5)
      .map((m) => ({
        user_id: user.id,
        content: m.content.trim().slice(0, 500),
        category: validCategories.has(m.category) ? m.category : "fact",
        source_thread_id: threadId,
      }));

    if (rows.length > 0) {
      await admin.from("agent_memories").insert(rows);
    }

    return new Response(JSON.stringify({ ok: true, added: rows.length }), {
      status: 200, headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  } catch (err) {
    console.error("memory-extract error", err);
    return new Response(JSON.stringify({ error: String(err) }), {
      status: 500, headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }
});