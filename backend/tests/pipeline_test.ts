import { assertEquals } from "jsr:@std/assert@1";
import { assembleBuiltPrompt, IntentSchema, SectionsSchema } from "../src/lib/prompt-pipeline/schemas.ts";
import { join } from "node:path";
import { clearTokenCache, mintSession } from "../src/auth.ts";
import { closeDb, seedLocalProfile } from "../src/db.ts";
import { LOCAL_USER_ID } from "../src/paths.ts";
import {
  initLlamaRuntime,
  resetLlamaRuntime,
  type LlamaRuntime,
} from "../src/lib/ai-gateway.ts";
import { runPassAIntent } from "../src/lib/prompt-pipeline/pass-a-intent.ts";
import { runPassBCompose } from "../src/lib/prompt-pipeline/pass-b-compose.ts";
import { runPassCEnrich } from "../src/lib/prompt-pipeline/pass-c-enrich.ts";

Deno.test("assembleBuiltPrompt is deterministic section order", () => {
  const sections = SectionsSchema.parse({
    role: "R",
    context: "C",
    instructions: "I",
    examples: "E",
    output_format: "O",
  });
  const a = assembleBuiltPrompt(sections);
  const b = assembleBuiltPrompt(sections);
  assertEquals(a, b);
  assertEquals(a.startsWith("## Role\nR"), true);
  assertEquals(a.includes("## Output format\nO"), true);
});

Deno.test({
  name: "pipeline passes A/B/C with mocked llama-server",
  sanitizeResources: false,
  sanitizeOps: false,
  async fn() {
    resetLlamaRuntime();
    Deno.env.set("LLAMA_SERVER_BASE_URL", "http://127.0.0.1:8000/v1");

    const tmp = Deno.makeTempDirSync();
    Deno.env.set("XSIMON_DB_PATH", join(tmp, "pipe.db"));
    Deno.env.set("XSIMON_DEVICE_TOKEN", "pipeline-test-device-token-0123456789ab");
    clearTokenCache();
    closeDb();
    const { getDb } = await import("../src/db.ts");
    getDb();
    seedLocalProfile(getDb());

    let call = 0;
    const fetchImpl: typeof fetch = async (input) => {
      const url = String(input);
      if (url.endsWith("/models")) {
        return new Response(
          JSON.stringify({
            data: [{
              id: "/models/test.gguf",
              meta: { n_ctx: 16384, n_ctx_train: 262144 },
            }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      call += 1;
      // Pass A
      if (call === 1) {
        return new Response(
          JSON.stringify({
            choices: [{
              message: {
                content: JSON.stringify({
                  core_task: "dark mode toggle",
                  target_model: "unspecified",
                  desired_format: "markdown",
                  hard_requirements: ["accessible labels"],
                  missing_fields: ["framework"],
                }),
              },
            }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      // Pass B — five sections
      if (call >= 2 && call <= 6) {
        const keys = ["role", "context", "instructions", "examples", "output_format"];
        const key = keys[call - 2];
        return new Response(
          JSON.stringify({
            choices: [{
              message: {
                content: JSON.stringify({
                  key,
                  title: key,
                  body: `body-${key}`,
                }),
              },
            }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      // Pass C
      return new Response(
        JSON.stringify({
          choices: [{
            message: {
              content: JSON.stringify({
                suggestions: [{
                  id: "term-contrast",
                  kind: "terminology",
                  proposal: "Use contrast ratio ≥ 4.5:1",
                  rationale: "a11y for dark mode text",
                  applies_to_section: "instructions",
                  catalog_term: "contrast ratio",
                }],
              }),
            },
          }],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    };

    const rt: LlamaRuntime = await initLlamaRuntime(fetchImpl);
    const intent = await runPassAIntent("react dark mode toggle a11y", {
      runtime: rt,
    });
    // Patch generateStrictJson path — runPassA used fetch via runtime only for models;
    // generateStrictJson needs fetchImpl. Re-run with env by injecting via generateStrictJson options.
    // The passes call generateStrictJson without fetchImpl — they use global fetch.
    // Override global fetch for this test.
    const originalFetch = globalThis.fetch;
    globalThis.fetch = fetchImpl;
    try {
      resetLlamaRuntime();
      const rt2 = await initLlamaRuntime(fetchImpl);
      call = 0;
      const intent2 = await runPassAIntent("react dark mode toggle a11y", {
        runtime: rt2,
      });
      assertEquals(intent2.core_task, "dark mode toggle");
      IntentSchema.parse(intent2);

      const composed = await runPassBCompose(intent2, "react dark mode", {
        runtime: rt2,
      });
      assertEquals(composed.sections.role, "body-role");
      assertEquals(composed.builtPrompt.includes("## Role\nbody-role"), true);

      // rebuild one section only
      call = 1; // next completion will be treated as section — set call so next is section role
      // Actually rebuild calls one generateStrictJson — whatever call# is, return role body
      const fetchOne: typeof fetch = async (input, init) => {
        const url = String(input);
        if (url.endsWith("/models")) {
          return fetchImpl(input, init);
        }
        return new Response(
          JSON.stringify({
            choices: [{
              message: {
                content: JSON.stringify({
                  key: "instructions",
                  title: "Instructions",
                  body: "body-instructions-v2",
                }),
              },
            }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      };
      globalThis.fetch = fetchOne;
      const { rebuildSection } = await import("../src/lib/prompt-pipeline/pass-b-compose.ts");
      const rebuilt = await rebuildSection(
        "instructions",
        intent2,
        "react dark mode",
        composed.sections,
        { runtime: rt2 },
      );
      assertEquals(rebuilt.sections.instructions, "body-instructions-v2");
      assertEquals(rebuilt.sections.role, "body-role");

      globalThis.fetch = fetchImpl;
      call = 99;
      const enrich = await runPassCEnrich(rebuilt.sections, { runtime: rt2 });
      assertEquals(enrich.suggestions.length, 1);
      assertEquals(enrich.suggestions[0].catalog_term, "contrast ratio");
    } finally {
      globalThis.fetch = originalFetch;
      resetLlamaRuntime();
      closeDb();
    }

    void intent;
    void mintSession;
    void LOCAL_USER_ID;
  },
});
