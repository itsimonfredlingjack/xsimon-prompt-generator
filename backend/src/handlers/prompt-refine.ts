/**
 * Prompt refine — runs pipeline passes with abort registration (same cancel path as chat).
 * Pass C (enrich) only when enrich=true or pass=enrich — suggestions never auto-applied.
 */

import { z } from "npm:zod@4";
import { authenticateRequest, unauthorizedResponse } from "../auth.ts";
import { corsHeaders, corsHeadersFor, jsonResponse } from "../cors.ts";
import { getDb, newId, nowIso } from "../db.ts";
import { LOCAL_USER_ID } from "../paths.ts";
import { ensureLlamaRuntime } from "../lib/ai-gateway.ts";
import {
  IntentSchema,
  SectionsSchema,
  runPromptPipeline,
  type SectionKey,
  rebuildSection,
} from "../lib/prompt-pipeline/index.ts";
import {
  registerGeneration,
  unregisterGeneration,
} from "../abort-registry.ts";

const BodySchema = z.object({
  promptId: z.string().uuid().optional(),
  rawInput: z.string().min(1),
  title: z.string().min(1).max(200).optional(),
  pass: z.enum(["intent", "compose", "enrich", "full"]).optional(),
  /** On-demand creative pass (Pass C). Default false. */
  enrich: z.boolean().optional(),
  intent: IntentSchema.optional(),
  sections: SectionsSchema.optional(),
  /** Rebuild a single compose section without touching the others. */
  onlySection: z
    .enum(["role", "context", "instructions", "examples", "output_format"])
    .optional(),
});

function persistVersion(
  promptId: string,
  rawInput: string,
  builtPrompt: string,
  sections: unknown,
  metadata: unknown,
) {
  const db = getDb();
  const ver = db
    .prepare(
      `SELECT COALESCE(MAX(version_number), 0) AS m FROM prompt_versions WHERE prompt_id = ?`,
    )
    .get(promptId) as { m: number };
  const versionNumber = Number(ver.m) + 1;
  const versionId = newId();
  const now = nowIso();
  db.prepare(
    `INSERT INTO prompt_versions
      (id, prompt_id, user_id, version_number, raw_input, built_prompt, sections, metadata, created_at)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
  ).run(
    versionId,
    promptId,
    LOCAL_USER_ID,
    versionNumber,
    rawInput,
    builtPrompt,
    JSON.stringify(sections ?? {}),
    JSON.stringify(metadata ?? {}),
    now,
  );
  db.prepare(
    `UPDATE prompts SET current_version_id = ?, updated_at = ? WHERE id = ?`,
  ).run(versionId, now, promptId);
  return versionId;
}

export async function handlePromptRefine(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") {
    return new Response(null, { headers: corsHeaders });
  }

  const generationIds: string[] = [];
  try {
    const auth = authenticateRequest(req);
    if (!auth.ok) return unauthorizedResponse(corsHeaders, auth.status, auth.error);

    const parsed = BodySchema.safeParse(await req.json());
    if (!parsed.success) {
      return jsonResponse({ error: parsed.error.flatten() }, 400);
    }
    const body = parsed.data;
    let promptId = body.promptId;
    const db = getDb();

    if (promptId) {
      const row = db
        .prepare(`SELECT id, user_id FROM prompts WHERE id = ?`)
        .get(promptId) as { id: string; user_id: string } | undefined;
      if (!row || row.user_id !== LOCAL_USER_ID) {
        return jsonResponse({ error: "Forbidden" }, 403);
      }
    } else {
      promptId = newId();
      const now = nowIso();
      db.prepare(
        `INSERT INTO prompts (id, user_id, title, status, created_at, updated_at)
         VALUES (?, ?, ?, 'draft', ?, ?)`,
      ).run(promptId, LOCAL_USER_ID, body.title ?? "Untitled prompt", now, now);
    }

    const generation = registerGeneration(promptId, req.signal);
    generationIds.push(generation.id);
    if (generation.controller.signal.aborted) {
      unregisterGeneration(generation.id);
      return new Response(null, {
        status: 499,
        headers: {
          ...corsHeadersFor(req),
          "X-Xsimon-Generation-Id": generation.id,
          "X-Xsimon-Prompt-Id": promptId,
        },
      });
    }

    const rt = await ensureLlamaRuntime();
    const pass = body.pass ?? "full";

    let result;
    if (body.onlySection && body.intent && body.sections) {
      const rebuilt = await rebuildSection(
        body.onlySection as SectionKey,
        body.intent,
        body.rawInput,
        body.sections,
        { runtime: rt, signal: generation.controller.signal },
      );
      result = {
        intent: body.intent,
        sections: rebuilt.sections,
        builtPrompt: rebuilt.builtPrompt,
        enrichment: null,
      };
    } else {
      result = await runPromptPipeline(body.rawInput, {
        runtime: rt,
        signal: generation.controller.signal,
        pass,
        enrich: body.enrich === true,
        intent: body.intent,
        sections: body.sections,
      });
    }

    unregisterGeneration(generation.id);

    const shouldPersist =
      result.builtPrompt.length > 0 &&
      (pass === "compose" || pass === "full" || !!body.onlySection);

    let versionId: string | null = null;
    if (shouldPersist) {
      versionId = persistVersion(
        promptId,
        body.rawInput,
        result.builtPrompt,
        result.sections,
        {
          intent: result.intent,
          enrichment: result.enrichment,
          pass,
        },
      );
    }

    return jsonResponse(
      {
        promptId,
        versionId,
        pass,
        intent: result.intent,
        sections: result.sections,
        builtPrompt: result.builtPrompt,
        // Suggestions only — client must accept one at a time (fas 5 UI).
        suggestions: result.enrichment?.suggestions ?? [],
        budget: {
          nCtx: rt.model.nCtx,
          availableForPrompt: rt.budget.availableForPrompt({ reserveOutput: 1024 }),
        },
      },
      200,
      {
        ...corsHeadersFor(req),
        "X-Xsimon-Generation-Id": generation.id,
        "X-Xsimon-Prompt-Id": promptId,
      },
    );
  } catch (e) {
    for (const id of generationIds) unregisterGeneration(id);
    if (e instanceof Error && /abort/i.test(e.message)) {
      return new Response(null, { status: 499, headers: corsHeaders });
    }
    console.error("prompt-refine", e);
    return jsonResponse({ error: String(e) }, 500);
  }
}
