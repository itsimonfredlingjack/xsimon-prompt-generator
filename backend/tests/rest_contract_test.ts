/**
 * Contract tests for REST resources used by the frontend.
 * Uses an isolated temp database and in-process handlers.
 */
import { assertEquals, assertExists } from "jsr:@std/assert@1";
import { join } from "node:path";
import {
  authenticateDeviceCredential,
  clearTokenCache,
  mintSession,
} from "../src/auth.ts";
import { openDatabase, migrate, seedLocalProfile, closeDb } from "../src/db.ts";
import { handleApi } from "../src/api/rest.ts";
import { LOCAL_USER_ID } from "../src/paths.ts";

const DEVICE = "contract-test-device-token-0123456789abcdef";

let sessionToken = "";
let dbPath = "";

function authHeaders(extra: Record<string, string> = {}): HeadersInit {
  return {
    Authorization: `Bearer ${sessionToken}`,
    "Content-Type": "application/json",
    ...extra,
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
    headers: authHeaders(),
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const res = await handleApi(req, path);
  const data = await res.json().catch(() => ({}));
  return { status: res.status, data };
}

Deno.test({
  name: "REST contract suite",
  sanitizeResources: false,
  sanitizeOps: false,
  async fn() {
    const tmp = Deno.makeTempDirSync();
    dbPath = join(tmp, "contract.db");
    Deno.env.set("XSIMON_DB_PATH", dbPath);
    Deno.env.set("XSIMON_DEVICE_TOKEN", DEVICE);
    clearTokenCache();
    closeDb();

    // Open DB the same way the server does
    const { getDb } = await import("../src/db.ts");
    getDb();
    seedLocalProfile(getDb());

    sessionToken = mintSession(LOCAL_USER_ID).access_token;

    // --- auth / me ---
    {
      const unauth = await handleApi(
        new Request("http://127.0.0.1/api/v1/me"),
        "/api/v1/me",
      );
      assertEquals(unauth.status, 401);

      const me = await api("GET", "/api/v1/me");
      assertEquals(me.status, 200);
      assertEquals((me.data as { user: { id: string } }).user.id, "local");
    }

    // device credential rejected on me
    {
      const res = await handleApi(
        new Request("http://127.0.0.1/api/v1/me", {
          headers: { Authorization: `Bearer ${DEVICE}` },
        }),
        "/api/v1/me",
      );
      assertEquals(res.status, 401);
    }

    // session mint requires device
    {
      const bad = authenticateDeviceCredential(
        new Request("http://x", { headers: { Authorization: "Bearer no" } }),
      );
      assertEquals(bad.ok, false);
      const good = authenticateDeviceCredential(
        new Request("http://x", { headers: { Authorization: `Bearer ${DEVICE}` } }),
      );
      assertEquals(good.ok, true);
    }

    // --- chat_threads ---
    let threadId = "";
    {
      const created = await api("POST", "/api/v1/chat_threads", { title: "Contract thread" });
      assertEquals(created.status, 201);
      threadId = (created.data as { id: string }).id;
      assertExists(threadId);

      const list = await api("GET", "/api/v1/chat_threads", undefined, "order=updated_at.desc");
      assertEquals(list.status, 200);
      assertEquals(Array.isArray(list.data), true);
      assertEquals((list.data as unknown[]).length >= 1, true);

      const one = await api("GET", `/api/v1/chat_threads/${threadId}`);
      assertEquals(one.status, 200);

      const missing = await api("GET", `/api/v1/chat_threads/${crypto.randomUUID()}`);
      assertEquals(missing.status, 404);

      const badPost = await api("POST", "/api/v1/chat_threads", { title: 123 as unknown as string });
      // SQLite may still insert or coerce — ensure no 500
      assertEquals(badPost.status < 500, true);

      const patched = await api("PATCH", `/api/v1/chat_threads/${threadId}`, {
        title: "Renamed",
      });
      assertEquals(patched.status, 200);
      assertEquals((patched.data as { title: string }).title, "Renamed");
    }

    // --- chat_messages ---
    {
      const msg = await api("POST", "/api/v1/chat_messages", {
        thread_id: threadId,
        role: "user",
        parts: [{ type: "text", text: "hello" }],
      });
      assertEquals(msg.status, 201);
      const mid = (msg.data as { id: string }).id;

      const list = await api(
        "GET",
        "/api/v1/chat_messages",
        undefined,
        `thread_id.eq=${threadId}&order=created_at.asc`,
      );
      assertEquals(list.status, 200);
      assertEquals((list.data as unknown[]).length >= 1, true);

      const del = await api("DELETE", `/api/v1/chat_messages/${mid}`);
      assertEquals(del.status, 200);
    }

    // --- agent_memories ---
    {
      const m = await api("POST", "/api/v1/agent_memories", {
        content: "prefers terse replies",
        category: "preference",
      });
      assertEquals(m.status, 201);
      const id = (m.data as { id: string }).id;
      const up = await api("PATCH", `/api/v1/agent_memories/${id}`, {
        content: "prefers very terse replies",
      });
      assertEquals(up.status, 200);
      const list = await api("GET", "/api/v1/agent_memories", undefined, "order=created_at.desc");
      assertEquals((list.data as unknown[]).length >= 1, true);
      await api("DELETE", `/api/v1/agent_memories/${id}`);
    }

    // --- skills ---
    {
      const s = await api("POST", "/api/v1/skills", {
        name: "TDD",
        description: "test first",
        system_prompt: "Write tests first",
        tags: ["dev"],
        enabled: true,
      });
      assertEquals(s.status, 201);
      const id = (s.data as { id: string }).id;
      const toggle = await api("PATCH", `/api/v1/skills/${id}`, { enabled: false });
      assertEquals(toggle.status, 200);
      assertEquals((toggle.data as { enabled: boolean }).enabled, false);
      await api("DELETE", `/api/v1/skills/${id}`);
    }

    // --- mcp_servers ---
    {
      const s = await api("POST", "/api/v1/mcp_servers", {
        name: "test",
        url: "https://example.com/mcp",
        enabled: true,
      });
      assertEquals(s.status, 201);
      const id = (s.data as { id: string }).id;
      await api("PATCH", `/api/v1/mcp_servers/${id}`, { enabled: false });
      await api("DELETE", `/api/v1/mcp_servers/${id}`);
    }

    // --- custom_apis ---
    {
      const a = await api("POST", "/api/v1/custom_apis", {
        name: "httpbin",
        base_url: "https://httpbin.org",
        description: "test",
      });
      assertEquals(a.status, 201);
      const id = (a.data as { id: string }).id;
      await api("DELETE", `/api/v1/custom_apis/${id}`);
    }

    // --- storage_watchers ---
    {
      const w = await api("POST", "/api/v1/storage_watchers", {
        bucket: "uploads",
        path_prefix: "inbox/",
        event_types: ["INSERT"],
        instructions: "summarize new files",
      });
      assertEquals(w.status, 201);
      const id = (w.data as { id: string }).id;
      await api("PATCH", `/api/v1/storage_watchers/${id}`, { enabled: false });
      await api("DELETE", `/api/v1/storage_watchers/${id}`);
    }

    // --- tool_audit_log (read + insert) ---
    {
      const row = await api("POST", "/api/v1/tool_audit_log", {
        thread_id: threadId,
        tool_name: "test_tool",
        tool_call_id: crypto.randomUUID(),
        severity: "medium",
        reason: "contract test",
        status: "completed",
        input: { a: 1 },
        output: { b: 2 },
      });
      assertEquals(row.status, 201);
      const list = await api(
        "GET",
        "/api/v1/tool_audit_log",
        undefined,
        "order=created_at.desc&limit=10",
      );
      assertEquals(list.status, 200);
    }

    // --- agent_plans ---
    {
      const p = await api("POST", "/api/v1/agent_plans", {
        thread_id: threadId,
        title: "Plan",
        steps: ["step1", "step2"],
        status: "pending",
      });
      assertEquals(p.status, 201);
    }

    // --- tool_approvals ---
    {
      const callId = crypto.randomUUID();
      const p = await api("POST", "/api/v1/tool_approvals", {
        thread_id: threadId,
        tool_call_id: callId,
        tool_name: "rm",
        decision: "pending",
      });
      assertEquals(p.status, 201);
      const id = (p.data as { id: string }).id;
      const up = await api("PATCH", `/api/v1/tool_approvals/${id}`, {
        decision: "approved",
      });
      assertEquals(up.status, 200);
    }

    // --- bugs / comments / activity ---
    {
      const bug = await api("POST", "/api/v1/bugs", {
        title: "Crash on save",
        description: "repro steps",
        severity: "high",
        status: "open",
        reporter_id: LOCAL_USER_ID,
      });
      assertEquals(bug.status, 201);
      const bugId = (bug.data as { id: string }).id;
      assertExists((bug.data as { tracking_id: string }).tracking_id);

      const c = await api("POST", "/api/v1/comments", {
        bug_id: bugId,
        content: "looking into it",
        user_id: LOCAL_USER_ID,
      });
      assertEquals(c.status, 201);

      const act = await api("POST", "/api/v1/activity_log", {
        bug_id: bugId,
        user_id: LOCAL_USER_ID,
        action: "status_change",
        old_value: "open",
        new_value: "in_progress",
      });
      assertEquals(act.status, 201);

      const list = await api("GET", "/api/v1/bugs", undefined, "order=created_at.desc");
      assertEquals(list.status, 200);
    }

    // --- profiles / company / notifications / invitations ---
    {
      const prof = await api("PUT", "/api/v1/me/profile", {
        full_name: "Operator",
        job_title: "Owner",
      });
      assertEquals(prof.status, 200);

      const co = await api("POST", "/api/v1/company_settings", {
        company_name: "xsimon Lab",
      });
      assertEquals(co.status, 201);

      const prefs = await api("POST", "/api/v1/notification_preferences", {
        email_on_new_bug: false,
      });
      assertEquals(prefs.status, 201);

      const inv = await api("POST", "/api/v1/invitations", {
        email: "a@b.c",
        role: "member",
        invited_by: LOCAL_USER_ID,
      });
      assertEquals(inv.status, 201);
      const invId = (inv.data as { id: string }).id;
      await api("DELETE", `/api/v1/invitations/${invId}`);
    }

    // --- unknown resource ---
    {
      const u = await api("GET", "/api/v1/does_not_exist");
      assertEquals(u.status, 404);
    }

    // --- malformed / empty patch ---
    {
      const empty = await api("PATCH", `/api/v1/chat_threads/${threadId}`, {});
      assertEquals(empty.status, 400);
    }

    // cleanup thread (cascade messages)
    {
      const del = await api("DELETE", `/api/v1/chat_threads/${threadId}`);
      assertEquals(del.status, 200);
    }

    closeDb();
    clearTokenCache();
    Deno.env.delete("XSIMON_DB_PATH");
    Deno.env.delete("XSIMON_DEVICE_TOKEN");
    Deno.removeSync(tmp, { recursive: true });
  },
});
