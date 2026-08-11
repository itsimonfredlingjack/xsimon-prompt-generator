import { z } from "npm:zod@4";

/** Pass A — intent extraction (strict JSON). */
export const IntentSchema = z.object({
  core_task: z.string(),
  target_model: z.string(),
  desired_format: z.string(),
  hard_requirements: z.array(z.string()),
  missing_fields: z.array(z.string()),
});
export type Intent = z.infer<typeof IntentSchema>;

export const SectionKeySchema = z.enum([
  "role",
  "context",
  "instructions",
  "examples",
  "output_format",
]);
export type SectionKey = z.infer<typeof SectionKeySchema>;

/** One composed section body. */
export const SectionBodySchema = z.object({
  key: SectionKeySchema,
  title: z.string(),
  body: z.string(),
});
export type SectionBody = z.infer<typeof SectionBodySchema>;

export const SectionsSchema = z.object({
  role: z.string(),
  context: z.string(),
  instructions: z.string(),
  examples: z.string(),
  output_format: z.string(),
});
export type Sections = z.infer<typeof SectionsSchema>;

/** Pass C — creative suggestions (never silent rewrite). */
export const EnrichmentSuggestionSchema = z.object({
  id: z.string(),
  kind: z.enum([
    "terminology",
    "missing_concept",
    "style_code",
    "style_visual",
  ]),
  proposal: z.string(),
  rationale: z.string(),
  applies_to_section: SectionKeySchema.nullable(),
  catalog_term: z.string().nullable(),
});
export type EnrichmentSuggestion = z.infer<typeof EnrichmentSuggestionSchema>;

export const EnrichmentSchema = z.object({
  suggestions: z.array(EnrichmentSuggestionSchema),
});
export type Enrichment = z.infer<typeof EnrichmentSchema>;

export const SECTION_ORDER: SectionKey[] = [
  "role",
  "context",
  "instructions",
  "examples",
  "output_format",
];

export const SECTION_TITLES: Record<SectionKey, string> = {
  role: "Role",
  context: "Context",
  instructions: "Instructions",
  examples: "Examples",
  output_format: "Output format",
};

/** Deterministic markdown assembly from sections (no model). */
export function assembleBuiltPrompt(sections: Sections): string {
  return SECTION_ORDER.map((key) => {
    const title = SECTION_TITLES[key];
    const body = sections[key].trim();
    return `## ${title}\n${body || "(empty)"}`;
  }).join("\n\n");
}
