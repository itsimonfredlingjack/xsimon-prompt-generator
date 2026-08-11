import { assertEquals, assertRejects, assertStringIncludes } from "jsr:@std/assert@1";
import { z } from "npm:zod@4";
import {
  discoverLlamaModel,
  estimateTokens,
  generateStrictJson,
  initLlamaRuntime,
  resetLlamaRuntime,
  type LlamaRuntime,
} from "../src/lib/ai-gateway.ts";

const SAMPLE_MODEL_ID =
  "/root/.cache/huggingface/hub/models--unsloth--gemma-4-12b-it-GGUF/snapshots/abc/gemma.gguf";

function modelsPayload(nCtx = 8192) {
  return {
    data: [
      {
        id: SAMPLE_MODEL_ID,
        meta: {
          n_ctx: nCtx,
          n_ctx_train: 262144,
          n_params: 11907350576,
          size: 7350597824,
        },
      },
    ],
  };
}

Deno.test("estimateTokens is approximate and non-zero for text", () => {
  assertEquals(estimateTokens(""), 0);
  assertEquals(estimateTokens("abcd"), 1);
  assertEquals(estimateTokens("a".repeat(40)), 10);
});

Deno.test("discoverLlamaModel reads id and n_ctx from /v1/models", async () => {
  Deno.env.set("LLAMA_SERVER_BASE_URL", "http://127.0.0.1:8000/v1");
  Deno.env.delete("LLAMA_SERVER_MODEL");

  const fetchImpl: typeof fetch = async (input) => {
    const url = String(input);
    assertStringIncludes(url, "/models");
    return new Response(JSON.stringify(modelsPayload(8192)), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };

  const meta = await discoverLlamaModel("http://127.0.0.1:8000/v1", fetchImpl);
  assertEquals(meta.modelId, SAMPLE_MODEL_ID);
  assertEquals(meta.nCtx, 8192);
});

Deno.test("initLlamaRuntime exposes context budget for pipeline passes", async () => {
  resetLlamaRuntime();
  Deno.env.set("LLAMA_SERVER_BASE_URL", "http://127.0.0.1:8000/v1");
  Deno.env.delete("LLAMA_SERVER_MODEL");

  const fetchImpl: typeof fetch = async () =>
    new Response(JSON.stringify(modelsPayload(8192)), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });

  const rt = await initLlamaRuntime(fetchImpl);
  assertEquals(rt.model.nCtx, 8192);
  assertEquals(rt.budget.nCtx, 8192);
  assertEquals(rt.budget.availableForPrompt({ reserveOutput: 1024, overhead: 64 }), 8192 - 1024 - 64);
  assertEquals(rt.budget.estimateTokens("hello world!!"), estimateTokens("hello world!!"));
  resetLlamaRuntime();
});

Deno.test("generateStrictJson validates, retries once, then fails clearly", async () => {
  resetLlamaRuntime();
  Deno.env.set("LLAMA_SERVER_BASE_URL", "http://127.0.0.1:8000/v1");

  const schema = z.object({
    role: z.string(),
    steps: z.array(z.string()),
  });

  let completionsCalls = 0;
  const fetchImpl: typeof fetch = async (input, init) => {
    const url = String(input);
    if (url.endsWith("/models")) {
      return new Response(JSON.stringify(modelsPayload()), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (url.endsWith("/chat/completions")) {
      completionsCalls += 1;
      const body = JSON.parse(String(init?.body ?? "{}")) as {
        response_format?: { type?: string; json_schema?: { strict?: boolean } };
      };
      assertEquals(body.response_format?.type, "json_schema");
      assertEquals(body.response_format?.json_schema?.strict, true);

      // First reply invalid; second still invalid → surface error after retry.
      const content =
        completionsCalls === 1
          ? JSON.stringify({ role: 1, steps: "nope" })
          : JSON.stringify({ role: true, steps: [] });

      return new Response(
        JSON.stringify({
          choices: [{ message: { content } }],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    throw new Error(`unexpected fetch ${url}`);
  };

  const rt = await initLlamaRuntime(fetchImpl);
  await assertRejects(
    () =>
      generateStrictJson({
        schema,
        messages: [{ role: "user", content: "structure this" }],
        runtime: rt,
        fetchImpl,
      }),
    Error,
    "Strict JSON generation failed after one retry",
  );
  assertEquals(completionsCalls, 2);
  resetLlamaRuntime();
});

Deno.test("generateStrictJson returns typed data on valid schema response", async () => {
  resetLlamaRuntime();
  Deno.env.set("LLAMA_SERVER_BASE_URL", "http://127.0.0.1:8000/v1");

  const schema = z.object({
    title: z.string(),
    ok: z.boolean(),
  });

  const fetchImpl: typeof fetch = async (input) => {
    const url = String(input);
    if (url.endsWith("/models")) {
      return new Response(JSON.stringify(modelsPayload()), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response(
      JSON.stringify({
        choices: [{ message: { content: JSON.stringify({ title: "hi", ok: true }) } }],
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  };

  const rt: LlamaRuntime = await initLlamaRuntime(fetchImpl);
  const out = await generateStrictJson({
    schema,
    messages: [{ role: "user", content: "go" }],
    runtime: rt,
    fetchImpl,
  });
  assertEquals(out, { title: "hi", ok: true });
  resetLlamaRuntime();
});
