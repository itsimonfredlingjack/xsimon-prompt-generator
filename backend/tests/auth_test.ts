import { assertEquals } from "jsr:@std/assert@1";
import {
  authenticateRequest,
  clearTokenCache,
  loadDeviceToken,
} from "../src/auth.ts";
import { join } from "node:path";

Deno.test("rejects missing Authorization", () => {
  const prev = Deno.env.get("XSIMON_DEVICE_TOKEN");
  Deno.env.set("XSIMON_DEVICE_TOKEN", "test-secret-token-abcdef0123456789");
  clearTokenCache();

  const res = authenticateRequest(new Request("http://localhost/api/v1/me"));
  assertEquals(res.ok, false);
  if (!res.ok) assertEquals(res.status, 401);

  if (prev === undefined) Deno.env.delete("XSIMON_DEVICE_TOKEN");
  else Deno.env.set("XSIMON_DEVICE_TOKEN", prev);
  clearTokenCache();
});

Deno.test("accepts matching bearer token", () => {
  const token = "test-secret-token-abcdef0123456789";
  Deno.env.set("XSIMON_DEVICE_TOKEN", token);
  clearTokenCache();

  const res = authenticateRequest(
    new Request("http://localhost/api/v1/me", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  );
  assertEquals(res.ok, true);
  if (res.ok) assertEquals(res.userId, "local");

  Deno.env.delete("XSIMON_DEVICE_TOKEN");
  clearTokenCache();
});

Deno.test("rejects wrong token", () => {
  Deno.env.set("XSIMON_DEVICE_TOKEN", "correct-token-value-0123456789abcdef");
  clearTokenCache();

  const res = authenticateRequest(
    new Request("http://localhost/x", {
      headers: { Authorization: "Bearer wrong-token-value-0123456789abcdef" },
    }),
  );
  assertEquals(res.ok, false);

  Deno.env.delete("XSIMON_DEVICE_TOKEN");
  clearTokenCache();
});

Deno.test("loads token from file when env unset", () => {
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
