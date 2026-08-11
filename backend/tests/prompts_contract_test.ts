/**
 * Contract + allowlist tests for prompts / versions / techniques.
 */
import { assertEquals, assertExists, assertStringIncludes } from "jsr:@std/assert@1";
import { join } from "node:path";
import { clearTokenCache, mintSession } from "../src/auth.ts";
import { closeDb, seedLocalProfile } from "../src/db.ts";
import { handleApi } from "../src/api/rest.ts";
import { handlePromptRefine } from "../src/handlers/prompt-refine.ts";
import {
  abortGeneration,
  activeGenerationCount,
  clearGenerations,
  registerGeneration,
} from "../src/abort-registry.ts";
import { LOCAL_USER_ID } from "../src/paths.ts";

const DEVICE = "prompts-contract-device-token-0123456789abcdef";
let sessionToken = "";

function authH(): HeadersInit {
  return {
    Authorization: `Bearer ${sessionToken}`,
    "Content-Type": "application/json",
  };
}

async function api(
  method: string,
  path: string,
  body?: unknown,
  query = "",
): Promise<{ status: number; data: unknown }> {
  const url = `http://127.0.0.1${path}${query ? `?${query}` : ""}`;
  const req = new Request(url, {
    method,
    headers: authH(),
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const res = await handleApi(req, path);
  const data = await res.json().catch(() => ({}));
  return { status: res.status, data };
}

Deno.test({
  name: "prompts REST: CRUD, versions history, techniques seed, allowlists",
  sanitizeResources: false,
  sanitizeOps: false,
  async fn() {
    const tmp = Deno.makeTempDirSync();
    const dbPath = join(tmp, "prompts.db");
    Deno.env.set("XSIMON_DB_PATH", dbPath);
    Deno.env.set("XSIMON_DEVICE_TOKEN", DEVICE);
    clearTokenCache();
    closeDb();
    const { getDb } = await import("../src/db.ts");
    getDb();
    seedLocalProfile(getDb());
    sessionToken = mintSession(LOCAL_USER_ID).access_token;

    // migration seeded techniques
    {
      const tech = await api("GET", "/api/v1/prompt_techniques", undefined, "domain.eq=code");
      assertEquals(tech.status, 200);
      const rows = tech.data as Array<{ term: string; domain: string }>;
      assertEquals(rows.length > 0, true);
      assertEquals(rows.every((r) => r.domain === "code"), true);
    }

    // create prompt
    const created = await api("POST", "/api/v1/prompts", { title: "Dark mode toggle" });
    assertEquals(created.status, 201);
    const prompt = created.data as { id: string; title: string; status: string };
    assertExists(prompt.id);
    assertEquals(prompt.title, "Dark mode toggle");
    assertEquals(prompt.status, "draft");

    // unknown body key → 400
    {
      const bad = await api("POST", "/api/v1/prompts", {
        title: "x",
        evil_drop: "nope",
      });
      assertEquals(bad.status, 400);
      assertStringIncludes(String((bad.data as { error: string }).error), "Unknown");
    }

    // malicious order / filter
    {
      const badOrder = await api(
        "GET",
        "/api/v1/prompts",
        undefined,
        "order=password.desc",
      );
      assertEquals(badOrder.status, 400);
      const badFilter = await api(
        "GET",
        "/api/v1/prompt_versions",
        undefined,
        "not_a_col.eq=1",
      );
      assertEquals(badFilter.status, 400);
      assertStringIncludes(
        String((badFilter.data as { error: string }).error),
        "Filter column not allowed",
      );
    }

    // version 1 — raw input preserved beside built prompt
    const v1 = await api("POST", "/api/v1/prompt_versions", {
      prompt_id: prompt.id,
      version_number: 1,
      raw_input: "toggle dark mode react a11y",
      built_prompt: "# Role\nFrontend engineer\n",
      sections: {
        role: "Frontend engineer",
        context: "",
        instructions: ["Add accessible dark mode toggle"],
        examples: [],
        output_format: "markdown",
      },
    });
    assertEquals(v1.status, 201);
    const version = v1.data as {
      id: string;
      raw_input: string;
      built_prompt: string;
      sections: { role: string };
      version_number: number;
    };
    assertEquals(version.raw_input, "toggle dark mode react a11y");
    assertEquals(version.built_prompt.includes("Frontend"), true);
    assertEquals(version.sections.role, "Frontend engineer");
    assertEquals(version.version_number, 1);

    // point current version + tags
    const patched = await api("PATCH", `/api/v1/prompts/${prompt.id}`, {
      current_version_id: version.id,
      status: "ready",
      tags: ["code", "a11y"],
    });
    assertEquals(patched.status, 200);
    assertEquals((patched.data as { current_version_id: string }).current_version_id, version.id);
    assertEquals((patched.data as { tags: string[] }).tags, ["code", "a11y"]);

    const listed = await api("GET", "/api/v1/prompts");
    assertEquals(listed.status, 200);
    const promptRows = listed.data as Array<{ id: string; tags: string[] }>;
    assertEquals(promptRows.some((r) => r.id === prompt.id && r.tags.includes("a11y")), true);

    // nondestructive v2 keeps v1
    const v2 = await api("POST", "/api/v1/prompt_versions", {
      prompt_id: prompt.id,
      version_number: 2,
      raw_input: "toggle dark mode react a11y + prefers-color-scheme",
      built_prompt: "# Role\nFrontend engineer\n# Instructions\nRespect prefers-color-scheme\n",
      sections: { role: "Frontend engineer", instructions: ["Respect prefers-color-scheme"] },
    });
    assertEquals(v2.status, 201);

    const history = await api(
      "GET",
      "/api/v1/prompt_versions",
      undefined,
      `prompt_id.eq=${prompt.id}&order=version_number.asc`,
    );
    assertEquals(history.status, 200);
    const versions = history.data as Array<{ version_number: number; raw_input: string }>;
    assertEquals(versions.length, 2);
    assertEquals(versions[0].version_number, 1);
    assertEquals(versions[0].raw_input, "toggle dark mode react a11y");
    assertEquals(versions[1].version_number, 2);

    // prompt-refine auth / validation (no model call)
    {
      const unauth = await handlePromptRefine(
        new Request("http://127.0.0.1/functions/v1/prompt-refine", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rawInput: "hi" }),
        }),
      );
      assertEquals(unauth.status, 401);

      const bad = await handlePromptRefine(
        new Request("http://127.0.0.1/functions/v1/prompt-refine", {
          method: "POST",
          headers: authH(),
          body: JSON.stringify({}),
        }),
      );
      assertEquals(bad.status, 400);
    }

    // abort registry works with prompt ids (same cancel path as chat)
    {
      clearGenerations();
      const gen = registerGeneration(prompt.id);
      assertEquals(activeGenerationCount(), 1);
      assertEquals(abortGeneration(gen.id), true);
      assertEquals(activeGenerationCount(), 0);
    }

    closeDb();
  },
});
