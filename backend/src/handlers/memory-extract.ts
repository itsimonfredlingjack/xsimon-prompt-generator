import { generateText } from "npm:ai@6";
import { z } from "npm:zod@4";
import { authenticateRequest, unauthorizedResponse } from "../auth.ts";
import { corsHeaders, jsonResponse } from "../cors.ts";
import { getDb, newId, nowIso } from "../db.ts";
import { LOCAL_USER_ID } from "../paths.ts";
import { createLmStudioProvider } from "../lib/ai-gateway.ts";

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

export async function handleMemoryExtract(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });
  try {
    const auth = authenticateRequest(req);
    if (!auth.ok) return unauthorizedResponse(corsHeaders, auth.status, auth.error);

    const parsed = BodySchema.safeParse(await req.json());
    if (!parsed.success) {
      return jsonResponse({ error: parsed.error.flatten() }, 400);
    }
    const { threadId, userText, assistantText } = parsed.data;

    const lmStudioBase = Deno.env.get("LM_STUDIO_BASE_URL");
    if (!lmStudioBase) {
      return jsonResponse({ error: "LM_STUDIO_BASE_URL is required" }, 500);
    }
    const lmStudioModelId = Deno.env.get("LM_STUDIO_MODEL");
    if (!lmStudioModelId) {
      return jsonResponse({ error: "LM_STUDIO_MODEL is required" }, 500);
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
      return jsonResponse({ ok: true, added: 0 });
    }

    const db = getDb();
    const existing = db
      .prepare(`SELECT content FROM agent_memories WHERE user_id = ?`)
      .all(LOCAL_USER_ID) as Array<{ content: string }>;
    const existingLower = new Set(existing.map((r) => String(r.content).toLowerCase().trim()));

    const validCategories = new Set(["preference", "fact", "project", "recurring"]);
    const rows = extracted
      .filter((m) => m && typeof m.content === "string" && m.content.trim().length > 3)
      .filter((m) => !existingLower.has(m.content.toLowerCase().trim()))
      .slice(0, 5);

    const now = nowIso();
    for (const m of rows) {
      db.prepare(
        `INSERT INTO agent_memories (id, user_id, content, category, source_thread_id, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?)`,
      ).run(
        newId(),
        LOCAL_USER_ID,
        m.content.trim().slice(0, 500),
        validCategories.has(m.category) ? m.category : "fact",
        threadId,
        now,
        now,
      );
    }

    return jsonResponse({ ok: true, added: rows.length });
  } catch (err) {
    console.error("memory-extract error", err);
    return jsonResponse({ error: String(err) }, 500);
  }
}
