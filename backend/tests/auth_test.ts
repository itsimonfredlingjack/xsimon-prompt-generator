import { assertEquals } from "jsr:@std/assert@1";
import {
  authenticateDeviceCredential,
  authenticateRequest,
  clearTokenCache,
  loadDeviceToken,
  mintSession,
  sessionCount,
} from "../src/auth.ts";
import { join } from "node:path";

function withDevice(token: string, fn: () => void) {
  const prev = Deno.env.get("XSIMON_DEVICE_TOKEN");
  Deno.env.set("XSIMON_DEVICE_TOKEN", token);
  clearTokenCache();
  try {
    fn();
  } finally {
    if (prev === undefined) Deno.env.delete("XSIMON_DEVICE_TOKEN");
    else Deno.env.set("XSIMON_DEVICE_TOKEN", prev);
    clearTokenCache();
  }
}

Deno.test("rejects missing Authorization", () => {
  withDevice("test-secret-token-abcdef0123456789", () => {
    const res = authenticateRequest(new Request("http://localhost/api/v1/me"));
    assertEquals(res.ok, false);
    if (!res.ok) assertEquals(res.status, 401);
  });
});

Deno.test("rejects raw device credential on API routes", () => {
  const token = "test-secret-token-abcdef0123456789";
  withDevice(token, () => {
    const res = authenticateRequest(
      new Request("http://localhost/api/v1/me", {
        headers: { Authorization: `Bearer ${token}` },
      }),
    );
    assertEquals(res.ok, false);
    if (!res.ok) assertEquals(res.status, 401);
  });
});

Deno.test("device credential accepted only via authenticateDeviceCredential", () => {
  const token = "test-secret-token-abcdef0123456789";
  withDevice(token, () => {
    const res = authenticateDeviceCredential(
      new Request("http://localhost/api/v1/session", {
        headers: { Authorization: `Bearer ${token}` },
      }),
    );
    assertEquals(res.ok, true);
    if (res.ok) assertEquals(res.kind, "device");
  });
});

Deno.test("session token authenticates API routes", () => {
  const device = "test-secret-token-abcdef0123456789";
  withDevice(device, () => {
    const session = mintSession("local");
    assertEquals(sessionCount() >= 1, true);
    const res = authenticateRequest(
      new Request("http://localhost/api/v1/me", {
        headers: { Authorization: `Bearer ${session.access_token}` },
      }),
    );
    assertEquals(res.ok, true);
    if (res.ok) {
      assertEquals(res.userId, "local");
      assertEquals(res.kind, "session");
    }
  });
});

Deno.test("rejects wrong session token", () => {
  withDevice("correct-token-value-0123456789abcdef", () => {
    mintSession();
    const res = authenticateRequest(
      new Request("http://localhost/x", {
        headers: { Authorization: "Bearer wrong-session-token-not-minted" },
      }),
    );
    assertEquals(res.ok, false);
  });
});

Deno.test("loads device token from file when env unset", () => {
  Deno.env.delete("XSIMON_DEVICE_TOKEN");
  clearTokenCache();
  const dir = Deno.makeTempDirSync();
  const file = join(dir, "device-token");
  Deno.writeTextFileSync(file, "file-based-token-secret-value-xyz\n");
  Deno.env.set("XSIMON_DEVICE_TOKEN_FILE", file);
  clearTokenCache();

  const t = loadDeviceToken();
  assertEquals(t, "file-based-token-secret-value-xyz");

  Deno.env.delete("XSIMON_DEVICE_TOKEN_FILE");
  clearTokenCache();
  Deno.removeSync(dir, { recursive: true });
});
