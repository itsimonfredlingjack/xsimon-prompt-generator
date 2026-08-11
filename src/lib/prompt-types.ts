export type SectionKey =
  | "role"
  | "context"
  | "instructions"
  | "examples"
  | "output_format";

export type PromptSections = Record<SectionKey, string>;

export type PromptIntent = {
  core_task: string;
  target_model: string;
  desired_format: string;
  hard_requirements: string[];
  missing_fields: string[];
};

export type EnrichmentSuggestion = {
  id: string;
  kind: "terminology" | "missing_concept" | "style_code" | "style_visual";
  proposal: string;
  rationale: string;
  applies_to_section: SectionKey | null;
  catalog_term: string | null;
};

export type PromptRecord = {
  id: string;
  title: string;
  status: string;
  current_version_id: string | null;
  tags: string[];
  created_at: string;
  updated_at: string;
};

export type PromptVersion = {
  id: string;
  prompt_id: string;
  version_number: number;
  raw_input: string;
  built_prompt: string;
  sections: PromptSections | Record<string, unknown>;
  metadata: Record<string, unknown>;
  created_at: string;
};

export type RefineResult = {
  promptId: string;
  versionId: string | null;
  pass: string;
  intent: PromptIntent;
  sections: PromptSections;
  builtPrompt: string;
  suggestions: EnrichmentSuggestion[];
  budget: { nCtx: number; availableForPrompt: number };
};

export type BackendStatus = {
  ok: boolean;
  userId?: string;
  lm?: {
    baseUrlConfigured: boolean;
    model: string | null;
    nCtx: number | null;
    discovered: boolean;
  };
  mcp?: { toolbeltConfigured: boolean; toolbeltName: string };
};

export const SECTION_KEYS: SectionKey[] = [
  "role",
  "context",
  "instructions",
  "examples",
  "output_format",
];

export const SECTION_LABELS: Record<SectionKey, string> = {
  role: "Role",
  context: "Context",
  instructions: "Instructions",
  examples: "Examples",
  output_format: "Output format",
};

export function emptySections(): PromptSections {
  return {
    role: "",
    context: "",
    instructions: "",
    examples: "",
    output_format: "",
  };
}

/** Match backend estimateTokens (~4 chars/token). */
export function estimateTokens(text: string): number {
  if (!text) return 0;
  return Math.max(1, Math.ceil(text.length / 4));
}

/**
 * Portable prompt text for clipboard / file export.
 * Omits empty sections and the "(empty)" placeholders used in stored built_prompt.
 */
export function toCleanPromptText(
  sections: PromptSections | Record<string, unknown> | null | undefined,
  builtPrompt?: string | null,
): string {
  if (sections && typeof sections === "object") {
    const parts: string[] = [];
    for (const key of SECTION_KEYS) {
      const raw = sections[key];
      const body = typeof raw === "string" ? raw.trim() : "";
      if (!body || body === "(empty)") continue;
      parts.push(`## ${SECTION_LABELS[key]}\n${body}`);
    }
    if (parts.length) return parts.join("\n\n");
  }
  if (builtPrompt?.trim()) {
    return builtPrompt
      .split(/\n{2,}/)
      .filter((block) => {
        const lines = block.trim().split("\n");
        const body = lines.slice(1).join("\n").trim();
        return body.length > 0 && body !== "(empty)";
      })
      .join("\n\n")
      .trim();
  }
  return "";
}

export function slugifyFilename(title: string): string {
  const base = title
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64);
  return base || "prompt";
}
