import {
  ensureLlamaRuntime,
  generateStrictJson,
  type LlamaRuntime,
} from "../ai-gateway.ts";
import {
  SECTION_ORDER,
  SECTION_TITLES,
  SectionBodySchema,
  SectionsSchema,
  assembleBuiltPrompt,
  type Intent,
  type SectionKey,
  type Sections,
} from "./schemas.ts";
import { z } from "npm:zod@4";

const SYSTEM_PREFIX =
  `Formulate ONE prompt section. Terse, concrete, no preamble outside the body field.
Use only facts from intent + raw notes. Do not invent requirements.`;

function sectionUserPayload(
  key: SectionKey,
  intent: Intent,
  rawInput: string,
): string {
  return [
    `Section: ${SECTION_TITLES[key]} (${key})`,
    `core_task: ${intent.core_task}`,
    `target_model: ${intent.target_model}`,
    `desired_format: ${intent.desired_format}`,
    `hard_requirements: ${JSON.stringify(intent.hard_requirements)}`,
    `missing_fields: ${JSON.stringify(intent.missing_fields)}`,
    `--- raw notes (subset) ---`,
    rawInput,
  ].join("\n");
}

/**
 * Pass B — compose each section isolately (model formulates; structure is fixed).
 * Re-run a single section with `onlySection` without overwriting the others.
 */
export async function runPassBCompose(
  intent: Intent,
  rawInput: string,
  opts: {
    runtime?: LlamaRuntime;
    signal?: AbortSignal;
    /** Prior sections when rebuilding one section. */
    existing?: Partial<Sections>;
    onlySection?: SectionKey;
  } = {},
): Promise<{ sections: Sections; builtPrompt: string }> {
  const rt = opts.runtime ?? (await ensureLlamaRuntime());
  const keys = opts.onlySection ? [opts.onlySection] : SECTION_ORDER;
  const sections: Sections = {
    role: opts.existing?.role ?? "",
    context: opts.existing?.context ?? "",
    instructions: opts.existing?.instructions ?? "",
    examples: opts.existing?.examples ?? "",
    output_format: opts.existing?.output_format ?? "",
  };

  const budget = rt.budget;
  const reserveOutput = 512;

  for (const key of keys) {
    if (opts.signal?.aborted) {
      throw new Error("compose aborted");
    }
    const system = `${SYSTEM_PREFIX}\nReturn key="${key}" and title="${SECTION_TITLES[key]}".`;
    const systemTokens = budget.estimateTokens(system);
    const maxRaw = Math.min(
      6000,
      budget.availableForPrompt({ reserveOutput, overhead: systemTokens + 200 }),
    );
    let raw = rawInput.trim();
    while (budget.estimateTokens(raw) > maxRaw && raw.length > 200) {
      raw = raw.slice(0, Math.floor(raw.length * 0.85));
    }

    const out = await generateStrictJson({
      schema: SectionBodySchema,
      schemaName: `section_${key}`,
      temperature: 0.2,
      maxTokens: reserveOutput,
      signal: opts.signal,
      runtime: rt,
      messages: [
        { role: "system", content: system },
        { role: "user", content: sectionUserPayload(key, intent, raw) },
      ],
    });
    // Enforce key match; body is what we store.
    sections[key] = out.body.trim();
  }

  const parsed = SectionsSchema.parse(sections);
  return { sections: parsed, builtPrompt: assembleBuiltPrompt(parsed) };
}

/** Rebuild one section; returns full sections map with that key replaced. */
export async function rebuildSection(
  key: SectionKey,
  intent: Intent,
  rawInput: string,
  existing: Sections,
  opts: { runtime?: LlamaRuntime; signal?: AbortSignal } = {},
): Promise<{ sections: Sections; builtPrompt: string }> {
  return await runPassBCompose(intent, rawInput, {
    ...opts,
    existing,
    onlySection: key,
  });
}

/** Schema export for tests that only need empty sections. */
export const EmptySections = SectionsSchema.parse({
  role: "",
  context: "",
  instructions: "",
  examples: "",
  output_format: "",
});

// silence unused if tree-shaken oddly
void z;
