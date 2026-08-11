import {
  ensureLlamaRuntime,
  generateStrictJson,
  type LlamaRuntime,
} from "../ai-gateway.ts";
import { getDb } from "../../db.ts";
import {
  EnrichmentSchema,
  type Enrichment,
  type EnrichmentSuggestion,
  type Sections,
} from "./schemas.ts";

export type CatalogTechnique = {
  slug: string;
  domain: string;
  term: string;
  definition: string;
};

function loadCatalog(limit: number): CatalogTechnique[] {
  const db = getDb();
  const rows = db
    .prepare(
      `SELECT slug, domain, term, definition FROM prompt_techniques
       WHERE enabled = 1
       ORDER BY domain ASC, term ASC
       LIMIT ?`,
    )
    .all(limit) as CatalogTechnique[];
  return rows;
}

const SYSTEM = `You propose OPTIONAL enrichments for an existing prompt.
Each suggestion must be something the user can accept or reject one at a time.
Never rewrite the whole prompt. Prefer precise terminology (code + visual design).
Use catalog terms when they fit; set catalog_term to the term or null.
ids: short stable slugs like "term-idempotent".
kinds: terminology | missing_concept | style_code | style_visual.
Max 8 suggestions. Empty list if nothing useful.`;

/**
 * Pass C — creative enrichment. Returns proposals only; never mutates the prompt.
 */
export async function runPassCEnrich(
  sections: Sections,
  opts: {
    runtime?: LlamaRuntime;
    signal?: AbortSignal;
    catalog?: CatalogTechnique[];
  } = {},
): Promise<Enrichment> {
  const rt = opts.runtime ?? (await ensureLlamaRuntime());
  const budget = rt.budget;
  const catalog = opts.catalog ?? loadCatalog(40);
  const reserveOutput = 1024;

  const catalogBlock = catalog
    .map((t) => `- [${t.domain}] ${t.term}: ${t.definition}`)
    .join("\n");

  const promptBody = [
    "## Current sections",
    `Role:\n${sections.role}`,
    `Context:\n${sections.context}`,
    `Instructions:\n${sections.instructions}`,
    `Examples:\n${sections.examples}`,
    `Output format:\n${sections.output_format}`,
    "## Terminology catalog (prefer these when relevant)",
    catalogBlock || "(empty)",
  ].join("\n\n");

  const systemTokens = budget.estimateTokens(SYSTEM);
  let user = promptBody;
  const maxUser = budget.availableForPrompt({
    reserveOutput,
    overhead: systemTokens + 64,
  });
  while (budget.estimateTokens(user) > maxUser && user.length > 400) {
    user = user.slice(0, Math.floor(user.length * 0.85));
  }

  const result = await generateStrictJson({
    schema: EnrichmentSchema,
    schemaName: "enrichment",
    temperature: 0.4,
    maxTokens: reserveOutput,
    signal: opts.signal,
    runtime: rt,
    messages: [
      { role: "system", content: SYSTEM },
      { role: "user", content: user },
    ],
  });

  // Ensure unique ids for UI accept/reject.
  const seen = new Set<string>();
  const suggestions: EnrichmentSuggestion[] = [];
  for (const s of result.suggestions.slice(0, 8)) {
    let id = s.id.trim() || `sugg-${suggestions.length + 1}`;
    if (seen.has(id)) id = `${id}-${suggestions.length + 1}`;
    seen.add(id);
    suggestions.push({ ...s, id });
  }
  return { suggestions };
}
