import { z } from "npm:zod@4";
import { authenticateRequest, unauthorizedResponse } from "../auth.ts";
import { corsHeaders, jsonResponse } from "../cors.ts";
import { getDb, nowIso } from "../db.ts";
import { LOCAL_USER_ID } from "../paths.ts";

const BodySchema = z.object({
  planId: z.string().uuid(),
  decision: z.enum(["approve", "reject"]),
});

export async function handlePlanDecision(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });
  try {
    const auth = authenticateRequest(req);
    if (!auth.ok) return unauthorizedResponse(corsHeaders, auth.status, auth.error);

    const parsed = BodySchema.safeParse(await req.json());
    if (!parsed.success) {
      return jsonResponse({ error: parsed.error.flatten() }, 400);
    }
    const { planId, decision } = parsed.data;
    const db = getDb();

    const plan = db
      .prepare(`SELECT id, user_id, status FROM agent_plans WHERE id = ?`)
      .get(planId) as { id: string; user_id: string; status: string } | undefined;

    if (!plan || plan.user_id !== LOCAL_USER_ID) {
      return jsonResponse({ error: "Not found" }, 404);
    }
    if (plan.status !== "pending") {
      return jsonResponse({ error: "Already decided", status: plan.status }, 409);
    }

    const newStatus = decision === "approve" ? "approved" : "rejected";
    db.prepare(`UPDATE agent_plans SET status = ?, decided_at = ? WHERE id = ?`).run(
      newStatus,
      nowIso(),
      planId,
    );

    return jsonResponse({ ok: true, status: newStatus });
  } catch (err) {
    console.error("plan-decision error", err);
    return jsonResponse({ error: String(err) }, 500);
  }
}
