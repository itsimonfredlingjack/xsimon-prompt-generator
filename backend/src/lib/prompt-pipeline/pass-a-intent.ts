import {
  ensureLlamaRuntime,
  generateStrictJson,
  type LlamaRuntime,
} from "../ai-gateway.ts";
import { IntentSchema, type Intent } from "./schemas.ts";

const SYSTEM = `Extract intent from raw notes for a prompt-builder.
Return only fields in the schema. temperature-equivalent: be literal, no flourish.
target_model: guess the intended LLM/user if implied, else "unspecified".
desired_format: markdown|json|code|prose|other as implied.
missing_fields: what a sharp prompt still needs (empty array if complete).`;

export async function runPassAIntent(
  rawInput: string,
  opts: { runtime?: LlamaRuntime; signal?: AbortSignal } = {},
): Promise<Intent> {
  const rt = opts.runtime ?? (await ensureLlamaRuntime());
  const budget = rt.budget;
  const reserveOutput = 768;
  const systemTokens = budget.estimateTokens(SYSTEM);
  const maxRaw = budget.availableForPrompt({ reserveOutput, overhead: systemTokens + 32 });
  let raw = rawInput.trim();
  while (budget.estimateTokens(raw) > maxRaw && raw.length > 200) {
    raw = raw.slice(0, Math.floor(raw.length * 0.85));
  }

  return await generateStrictJson({
    schema: IntentSchema,
    schemaName: "intent",
    temperature: 0,
    maxTokens: reserveOutput,
    signal: opts.signal,
    runtime: rt,
    messages: [
      { role: "system", content: SYSTEM },
      { role: "user", content: raw },
    ],
  });
}
