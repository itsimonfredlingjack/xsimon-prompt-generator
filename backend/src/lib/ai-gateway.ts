/**
 * llama.cpp llama-server gateway.
 * Discovers model id + n_ctx from GET /v1/models, exposes a token budget for
 * pipeline passes, and offers strict json_schema generation via zod.
 * Streaming chat still uses the OpenAI-compatible AI SDK provider.
 */

import { createOpenAICompatible } from "npm:@ai-sdk/openai-compatible@2.0.50";
import { z } from "npm:zod@4";

export type LlamaModelMeta = {
  modelId: string;
  nCtx: number;
  nCtxTrain: number;
  nParams: number | null;
  sizeBytes: number | null;
};

export type ContextBudget = {
  /** Hard context window from the running server (data[0].meta.n_ctx). */
  nCtx: number;
  /** Approximate token count for budgeting (no extra tokenizer dependency). */
  estimateTokens: (text: string) => number;
  /**
   * Tokens left for prompt (system + user) after reserving output and a small
   * overhead for role/framing tokens.
   */
  availableForPrompt: (opts?: { reserveOutput?: number; overhead?: number }) => number;
};

export type LlamaRuntime = {
  baseURL: string;
  model: LlamaModelMeta;
  budget: ContextBudget;
  /** AI SDK provider for streaming / tool loops (handleChat). */
  provider: ReturnType<typeof createOpenAICompatible>;
  /** Language model bound to the discovered id. */
  chatModel: () => ReturnType<ReturnType<typeof createOpenAICompatible>>;
};

export class LlamaGatewayError extends Error {
  constructor(
    message: string,
    readonly causeDetail?: unknown,
  ) {
    super(message);
    this.name = "LlamaGatewayError";
  }
}

/** Rough token estimate: ~4 chars/token for English/code mix. Good enough for budgeting. */
export function estimateTokens(text: string): number {
  if (!text) return 0;
  return Math.max(1, Math.ceil(text.length / 4));
}

function makeBudget(nCtx: number): ContextBudget {
  return {
    nCtx,
    estimateTokens,
    availableForPrompt(opts = {}) {
      const reserveOutput = opts.reserveOutput ?? 1024;
      const overhead = opts.overhead ?? 64;
      return Math.max(0, nCtx - reserveOutput - overhead);
    },
  };
}

type ModelsResponse = {
  data?: Array<{
    id?: string;
    meta?: {
      n_ctx?: number;
      n_ctx_train?: number;
      n_params?: number;
      size?: number;
    };
  }>;
};

export function llamaBaseURL(): string {
  const base = Deno.env.get("LLAMA_SERVER_BASE_URL")?.trim();
  if (!base) {
    throw new LlamaGatewayError(
      "LLAMA_SERVER_BASE_URL is required (OpenAI-compatible root, e.g. http://127.0.0.1:8000/v1)",
    );
  }
  return base.replace(/\/$/, "");
}

/**
 * Fetch /v1/models and pick the active model.
 * Optional LLAMA_SERVER_MODEL overrides the id when it matches a listed model
 * (or is used as a last-resort pin if the list is empty — not expected in prod).
 */
export async function discoverLlamaModel(
  baseURL: string = llamaBaseURL(),
  fetchImpl: typeof fetch = fetch,
): Promise<LlamaModelMeta> {
  const url = `${baseURL.replace(/\/$/, "")}/models`;
  const res = await fetchImpl(url);
  if (!res.ok) {
    throw new LlamaGatewayError(
      `GET ${url} failed: ${res.status} ${res.statusText}`,
      await res.text().catch(() => undefined),
    );
  }
  const body = (await res.json()) as ModelsResponse;
  const models = body.data ?? [];
  if (models.length === 0) {
    throw new LlamaGatewayError(`GET ${url} returned no models`);
  }

  const override = Deno.env.get("LLAMA_SERVER_MODEL")?.trim();
  const picked =
    (override ? models.find((m) => m.id === override) : undefined) ?? models[0];

  const modelId = picked.id?.trim();
  if (!modelId) {
    throw new LlamaGatewayError("Model entry missing id");
  }

  const nCtx = Number(picked.meta?.n_ctx);
  if (!Number.isFinite(nCtx) || nCtx <= 0) {
    throw new LlamaGatewayError(
      `Model ${modelId} missing usable meta.n_ctx (got ${picked.meta?.n_ctx})`,
    );
  }

  return {
    modelId,
    nCtx,
    nCtxTrain: Number(picked.meta?.n_ctx_train) || nCtx,
    nParams: picked.meta?.n_params ?? null,
    sizeBytes: picked.meta?.size ?? null,
  };
}

export function createLlamaCppProvider(baseURL: string = llamaBaseURL()) {
  return createOpenAICompatible({
    name: "llama-cpp",
    baseURL: baseURL.replace(/\/$/, ""),
    supportsStructuredOutputs: true,
  });
}

let runtime: LlamaRuntime | null = null;

export function getLlamaRuntime(): LlamaRuntime | null {
  return runtime;
}

export async function initLlamaRuntime(
  fetchImpl: typeof fetch = fetch,
): Promise<LlamaRuntime> {
  const baseURL = llamaBaseURL();
  const model = await discoverLlamaModel(baseURL, fetchImpl);
  const provider = createLlamaCppProvider(baseURL);
  const next: LlamaRuntime = {
    baseURL,
    model,
    budget: makeBudget(model.nCtx),
    provider,
    chatModel: () => provider(model.modelId),
  };
  runtime = next;
  return next;
}

/** Lazy init for handlers if startup discovery failed or tests skip init. */
export async function ensureLlamaRuntime(
  fetchImpl: typeof fetch = fetch,
): Promise<LlamaRuntime> {
  if (runtime) return runtime;
  return await initLlamaRuntime(fetchImpl);
}

/** Test helper — clear cached runtime. */
export function resetLlamaRuntime(): void {
  runtime = null;
}

export type StrictJsonMessage = {
  role: "system" | "user" | "assistant";
  content: string;
};

export type GenerateStrictJsonOptions<T extends z.ZodType> = {
  schema: T;
  messages: StrictJsonMessage[];
  /** JSON Schema name sent to llama-server (default: "response"). */
  schemaName?: string;
  maxTokens?: number;
  temperature?: number;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
  /** Override runtime (tests). */
  runtime?: LlamaRuntime;
};

function zodToPlainJsonSchema(schema: z.ZodType): Record<string, unknown> {
  const raw = z.toJSONSchema(schema) as Record<string, unknown>;
  // llama-server wants a plain draft schema object; drop $schema if present.
  const { $schema: _drop, ...rest } = raw;
  return rest;
}

async function chatCompletionsJson(
  rt: LlamaRuntime,
  body: Record<string, unknown>,
  fetchImpl: typeof fetch,
  signal?: AbortSignal,
): Promise<string> {
  const url = `${rt.baseURL}/chat/completions`;
  const res = await fetchImpl(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok) {
    throw new LlamaGatewayError(
      `POST ${url} failed: ${res.status} ${res.statusText}`,
      await res.text().catch(() => undefined),
    );
  }
  const json = (await res.json()) as {
    choices?: Array<{ message?: { content?: string | null } }>;
  };
  const content = json.choices?.[0]?.message?.content;
  if (typeof content !== "string" || !content.trim()) {
    throw new LlamaGatewayError("Empty model content in chat.completions response", json);
  }
  return content;
}

/**
 * Call llama-server with response_format json_schema (strict).
 * Validates with zod; one retry on validation / JSON parse failure; then throws.
 */
export async function generateStrictJson<T extends z.ZodType>(
  opts: GenerateStrictJsonOptions<T>,
): Promise<z.infer<T>> {
  const rt = opts.runtime ?? (await ensureLlamaRuntime(opts.fetchImpl ?? fetch));
  const fetchImpl = opts.fetchImpl ?? fetch;
  const jsonSchema = zodToPlainJsonSchema(opts.schema);
  const maxTokens = opts.maxTokens ?? 1024;
  const temperature = opts.temperature ?? 0.2;

  const requestBody = {
    model: rt.model.modelId,
    messages: opts.messages,
    temperature,
    max_tokens: maxTokens,
    response_format: {
      type: "json_schema",
      json_schema: {
        name: opts.schemaName ?? "response",
        strict: true,
        schema: jsonSchema,
      },
    },
  };

  let lastError: unknown;
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const content = await chatCompletionsJson(
        rt,
        attempt === 0
          ? requestBody
          : {
              ...requestBody,
              messages: [
                ...opts.messages,
                {
                  role: "user",
                  content:
                    "Your previous reply failed schema validation. Reply again with JSON that matches the schema exactly. No markdown fences.",
                },
              ],
            },
        fetchImpl,
        opts.signal,
      );
      const parsedJson = JSON.parse(content) as unknown;
      return opts.schema.parse(parsedJson) as z.infer<T>;
    } catch (err) {
      lastError = err;
    }
  }

  throw new LlamaGatewayError(
    "Strict JSON generation failed after one retry",
    lastError,
  );
}
