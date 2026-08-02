import { z } from "npm:zod@4";
import { authenticateRequest, unauthorizedResponse } from "../auth.ts";
import { corsHeaders, jsonResponse } from "../cors.ts";
import { getDb, nowIso } from "../db.ts";
import { LOCAL_USER_ID } from "../paths.ts";

const BodySchema = z.object({
  toolCallId: z.string().min(1),
  decision: z.enum(["approve", "deny"]),
  forever: z.boolean().optional().default(false),
});

export async function handleToolApproval(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });
  try {
    const auth = authenticateRequest(req);
    if (!auth.ok) return unauthorizedResponse(corsHeaders, auth.status, auth.error);

    const parsed = BodySchema.safeParse(await req.json());
    if (!parsed.success) {
      return jsonResponse({ error: parsed.error.flatten() }, 400);
    }
    const { toolCallId, decision, forever } = parsed.data;
    const db = getDb();

    const approval = db
      .prepare(
        `SELECT id, user_id, thread_id, tool_name, decision FROM tool_approvals WHERE tool_call_id = ?`,
      )
      .get(toolCallId) as
      | { id: string; user_id: string; thread_id: string; tool_name: string; decision: string }
      | undefined;

    if (!approval || approval.user_id !== LOCAL_USER_ID) {
      return jsonResponse({ error: "Not found" }, 404);
    }
    if (approval.decision !== "pending") {
      return jsonResponse({ error: "Already decided", decision: approval.decision }, 409);
    }

    const newDecision = decision === "approve" ? "approved" : "denied";
    db.prepare(
      `UPDATE tool_approvals SET decision = ?, approve_forever = ?, decided_at = ?, decided_by = ?
       WHERE tool_call_id = ?`,
    ).run(
      newDecision,
      forever && decision === "approve" ? 1 : 0,
      nowIso(),
      LOCAL_USER_ID,
      toolCallId,
    );

    db.prepare(
      `UPDATE tool_audit_log SET status = ?, updated_at = ? WHERE tool_call_id = ? AND status = 'pending'`,
    ).run(newDecision, nowIso(), toolCallId);

    return jsonResponse({ ok: true, decision: newDecision });
  } catch (err) {
    console.error("tool-approval error", err);
    return jsonResponse({ error: String(err) }, 500);
  }
}
