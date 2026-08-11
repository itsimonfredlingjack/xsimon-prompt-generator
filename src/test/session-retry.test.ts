/**
 * Frontend session recovery: 401 → remint once → retry; no retry loops.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const invoke = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({
  invoke: (...args: unknown[]) => invoke(...args),
}));

vi.mock("@/lib/platform", () => ({
  isDesktop: () => true,
}));

describe("session 401 remint + single retry", () => {
  beforeEach(() => {
    vi.resetModules();
    invoke.mockReset();
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("remints and retries API request exactly once on 401", async () => {
    invoke.mockImplementation(async (cmd: string) => {
      if (cmd === "clear_backend_session") return;
      if (cmd === "create_backend_session") {
        return {
          access_token: "session-token-v2",
          expires_at: new Date(Date.now() + 3600_000).toISOString(),
          expires_in: 3600,
        };
      }
      return null;
    });

    // First getSessionToken during request
    let mintCount = 0;
    invoke.mockImplementation(async (cmd: string, args?: { force?: boolean }) => {
      if (cmd === "clear_backend_session") return;
      if (cmd === "create_backend_session") {
        mintCount += 1;
        return {
          access_token: mintCount === 1 ? "session-token-v1" : "session-token-v2",
          expires_at: new Date(Date.now() + 3600_000).toISOString(),
          expires_in: 3600,
        };
      }
      return null;
    });

    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      const auth = new Headers(init?.headers).get("Authorization");
      if (auth === "Bearer session-token-v1") {
        return new Response(JSON.stringify({ error: "Unauthorized" }), { status: 401 });
      }
      return new Response(JSON.stringify({ ok: true, userId: "local" }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const { api } = await import("@/lib/api");
    // seed cache with v1
    const { getSessionToken, clearDeviceTokenCache } = await import("@/lib/device-token");
    clearDeviceTokenCache();
    const t1 = await getSessionToken(true);
    expect(t1).toBe("session-token-v1");

    const health = await api.health();
    expect(health.ok).toBe(true);
    // initial + retry after 401
    expect(fetchMock.mock.calls.length).toBe(2);
    const secondAuth = new Headers(fetchMock.mock.calls[1][1]?.headers as HeadersInit).get(
      "Authorization",
    );
    expect(secondAuth).toBe("Bearer session-token-v2");
  });

  it("does not loop when remint still yields 401", async () => {
    invoke.mockImplementation(async (cmd: string) => {
      if (cmd === "clear_backend_session") return;
      if (cmd === "create_backend_session") {
        return {
          access_token: "always-bad",
          expires_at: new Date(Date.now() + 3600_000).toISOString(),
          expires_in: 3600,
        };
      }
      return null;
    });

    const fetchMock = vi.fn(async () => {
      return new Response(JSON.stringify({ error: "Unauthorized" }), { status: 401 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const { clearDeviceTokenCache, getSessionToken } = await import("@/lib/device-token");
    clearDeviceTokenCache();
    await getSessionToken(true);

    const { api, ApiError } = await import("@/lib/api");
    await expect(api.health()).rejects.toBeInstanceOf(ApiError);
    // one original + one retry only
    expect(fetchMock.mock.calls.length).toBe(2);
  });

  it("authenticatedFetch retries streaming-style POST body string once", async () => {
    let n = 0;
    invoke.mockImplementation(async (cmd: string) => {
      if (cmd === "clear_backend_session") return;
      if (cmd === "create_backend_session") {
        n += 1;
        return {
          access_token: `tok-${n}`,
          expires_at: new Date(Date.now() + 3600_000).toISOString(),
          expires_in: 3600,
        };
      }
      return null;
    });

    const fetchMock = vi.fn(async (_u: string, init?: RequestInit) => {
      const auth = new Headers(init?.headers).get("Authorization");
      if (auth === "Bearer tok-1") {
        return new Response("nope", { status: 401 });
      }
      return new Response("stream-ok", { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const { clearDeviceTokenCache, getSessionToken, authenticatedFetch } = await import(
      "@/lib/device-token"
    );
    clearDeviceTokenCache();
    await getSessionToken(true);

    const res = await authenticatedFetch("http://127.0.0.1:54322/functions/v1/chat", {
      method: "POST",
      headers: { Authorization: "Bearer tok-1", "Content-Type": "application/json" },
      body: JSON.stringify({ messages: [] }),
    });
    expect(res.status).toBe(200);
    expect(fetchMock.mock.calls.length).toBe(2);
  });
});
