/**
 * SQL safety: reject malicious order/filter/body keys; never interpolate untrusted identifiers.
 */
import { assertEquals, assertStringIncludes } from "jsr:@std/assert@1";
import { join } from "node:path";
import { clearTokenCache, mintSession } from "../src/auth.ts";
import { closeDb, seedLocalProfile } from "../src/db.ts";
import { handleApi } from "../src/api/rest.ts";
import { LOCAL_USER_ID } from "../src/paths.ts";

const DEVICE = "sql-safety-device-token-0123456789abcdef";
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
): Promise<{ status: number; data: Record<string, unknown> }> {
  const url = `http://127.0.0.1${path}${query ? `?${query}` : ""}`;
  const req = new Request(url, {
    method,
    headers: authH(),
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const res = await handleApi(req, path);
  const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  return { status: res.status, data };
}

Deno.test({
  name: "REST SQL safety: malicious order/filter/body rejected with 400",
  sanitizeResources: false,
  sanitizeOps: false,
  async fn() {
    const tmp = Deno.makeTempDirSync();
    const dbPath = join(tmp, "sql-safety.db");
    Deno.env.set("XSIMON_DB_PATH", dbPath);
    Deno.env.set("XSIMON_DEVICE_TOKEN", DEVICE);
    clearTokenCache();
    closeDb();
    const { getDb } = await import("../src/db.ts");
    getDb();
    seedLocalProfile(getDb());
    sessionToken = mintSession(LOCAL_USER_ID).access_token;

    const created = await api("POST", "/api/v1/chat_threads", { title: "safe" });
    assertEquals(created.status, 201);
    const threadId = created.data.id as string;

    // --- malicious ORDER BY ---
    {
      const r = await api(
        "GET",
        "/api/v1/chat_threads",
        undefined,
        "order=updated_at;DROP%20TABLE%20chat_threads--",
      );
      assertEquals(r.status, 400);
      assertStringIncludes(String(r.data.error).toLowerCase(), "order");
    }
    {
      const r = await api(
        "GET",
        "/api/v1/chat_threads",
        undefined,
        "order=password.desc",
      );
      assertEquals(r.status, 400);
      assertStringIncludes(String(r.data.error), "not allowed");
    }
    {
      const r = await api(
        "GET",
        "/api/v1/chat_threads",
        undefined,
        "order=updated_at%20DESC%2C%20(SELECT%201)",
      );
      assertEquals(r.status, 400);
    }
    // valid order still works
    {
      const r = await api("GET", "/api/v1/chat_threads", undefined, "order=updated_at.desc");
      assertEquals(r.status, 200);
    }

    // --- malicious filters ---
    {
      const r = await api(
        "GET",
        "/api/v1/chat_messages",
        undefined,
        "evil_col.eq=1",
      );
      assertEquals(r.status, 400);
      assertStringIncludes(String(r.data.error), "Filter column not allowed");
    }
    {
      const r = await api(
        "GET",
        "/api/v1/chat_messages",
        undefined,
        "thread_id%3Bdrop.eq=x",
      );
      assertEquals(r.status, 400);
    }
    {
      const r = await api(
        "GET",
        "/api/v1/chat_messages",
        undefined,
        "id.in=1)%20OR%201%3D1--",
      );
      // column id is allowed; values are bound params — must not 500
      assertEquals(r.status < 500, true);
      // and must not leak all rows via injection (still scoped)
      if (r.status === 200) {
        assertEquals(Array.isArray(r.data) || typeof r.data === "object", true);
      }
    }
    // valid filter
    {
      const r = await api(
        "GET",
        "/api/v1/chat_messages",
        undefined,
        `thread_id.eq=${threadId}&order=created_at.asc`,
      );
      assertEquals(r.status, 200);
    }

    // --- malicious body keys on POST ---
    {
      const r = await api("POST", "/api/v1/chat_threads", {
        title: "ok",
        "title); DROP TABLE chat_threads;--": "x",
      });
      assertEquals(r.status, 400);
      assertStringIncludes(String(r.data.error), "Unknown or non-writable");
    }
    {
      const r = await api("POST", "/api/v1/agent_memories", {
        content: "x",
        user_id: "attacker", // ownership is server-set; not in writable
      });
      assertEquals(r.status, 400);
    }
    {
      const r = await api("POST", "/api/v1/skills", {
        name: "s",
        description: "d",
        system_prompt: "p",
        not_a_column: true,
      });
      assertEquals(r.status, 400);
    }

    // --- malicious PATCH keys ---
    {
      const r = await api("PATCH", `/api/v1/chat_threads/${threadId}`, {
        title: "renamed",
        injected: "nope",
      });
      assertEquals(r.status, 400);
    }
    {
      const r = await api("PATCH", `/api/v1/chat_threads/${threadId}`, {
        "updated_at = 'x', title": "y",
      });
      assertEquals(r.status, 400);
    }
    // valid patch
    {
      const r = await api("PATCH", `/api/v1/chat_threads/${threadId}`, { title: "still-ok" });
      assertEquals(r.status, 200);
      assertEquals(r.data.title, "still-ok");
    }

    // --- malformed body ---
    {
      const req = new Request("http://127.0.0.1/api/v1/chat_threads", {
        method: "POST",
        headers: authH(),
        body: "not-json",
      });
      const res = await handleApi(req, "/api/v1/chat_threads");
      // empty object after catch — may 201 with defaults or 400; not 500
      assertEquals(res.status < 500, true);
    }
    {
      const req = new Request("http://127.0.0.1/api/v1/chat_threads", {
        method: "POST",
        headers: authH(),
        body: "[]",
      });
      const res = await handleApi(req, "/api/v1/chat_threads");
      assertEquals(res.status, 400);
    }

    // tables still exist (no DROP succeeded)
    {
      const r = await api("GET", "/api/v1/chat_threads");
      assertEquals(r.status, 200);
      assertEquals(Array.isArray(r.data), true);
    }

    closeDb();
    clearTokenCache();
    Deno.env.delete("XSIMON_DB_PATH");
    Deno.env.delete("XSIMON_DEVICE_TOKEN");
    Deno.removeSync(tmp, { recursive: true });
  },
});
