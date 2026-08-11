export {
  IntentSchema,
  SectionsSchema,
  EnrichmentSchema,
  assembleBuiltPrompt,
  SECTION_ORDER,
  SECTION_TITLES,
  type Intent,
  type Sections,
  type SectionKey,
  type Enrichment,
  type EnrichmentSuggestion,
} from "./schemas.ts";
export { runPassAIntent } from "./pass-a-intent.ts";
export { runPassBCompose, rebuildSection } from "./pass-b-compose.ts";
export { runPassCEnrich } from "./pass-c-enrich.ts";

import type { LlamaRuntime } from "../ai-gateway.ts";
import { runPassAIntent } from "./pass-a-intent.ts";
import { runPassBCompose } from "./pass-b-compose.ts";
import { runPassCEnrich } from "./pass-c-enrich.ts";
import type { Enrichment, Intent, Sections } from "./schemas.ts";

export type PipelineResult = {
  intent: Intent;
  sections: Sections;
  builtPrompt: string;
  enrichment: Enrichment | null;
};

/**
 * Run passes A→B, optionally C when `enrich` is true (on-demand creative pass).
 */
export async function runPromptPipeline(
  rawInput: string,
  opts: {
    runtime?: LlamaRuntime;
    signal?: AbortSignal;
    enrich?: boolean;
    intent?: Intent;
    sections?: Sections;
    /** Re-run only: 'intent' | 'compose' | 'enrich' | 'full' */
    pass?: "intent" | "compose" | "enrich" | "full";
  } = {},
): Promise<PipelineResult> {
  const pass = opts.pass ?? "full";
  const signal = opts.signal;
  const runtime = opts.runtime;

  let intent = opts.intent;
  let sections = opts.sections;
  let builtPrompt = "";

  if (pass === "intent" || pass === "full" || (pass === "compose" && !intent)) {
    intent = await runPassAIntent(rawInput, { runtime, signal });
    if (pass === "intent") {
      return {
        intent,
        sections: sections ?? {
          role: "",
          context: "",
          instructions: "",
          examples: "",
          output_format: "",
        },
        builtPrompt: "",
        enrichment: null,
      };
    }
  }
  if (!intent) throw new Error("intent required for compose/enrich");

  if (pass === "compose" || pass === "full" || (pass === "enrich" && !sections)) {
    const composed = await runPassBCompose(intent, rawInput, {
      runtime,
      signal,
      existing: sections,
    });
    sections = composed.sections;
    builtPrompt = composed.builtPrompt;
    if (pass === "compose") {
      return { intent, sections, builtPrompt, enrichment: null };
    }
  }
  if (!sections) throw new Error("sections required for enrich");
  if (!builtPrompt) {
    const { assembleBuiltPrompt } = await import("./schemas.ts");
    builtPrompt = assembleBuiltPrompt(sections);
  }

  let enrichment: Enrichment | null = null;
  if (pass === "enrich" || (pass === "full" && opts.enrich)) {
    enrichment = await runPassCEnrich(sections, { runtime, signal });
  }

  return { intent, sections, builtPrompt, enrichment };
}
