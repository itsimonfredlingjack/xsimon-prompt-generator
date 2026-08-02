import { authHeaders, remintSessionAfter401 } from "@/lib/device-token";
import { apiBaseUrl } from "@/lib/api";

export function functionsUrl(path: string): string {
  const base =
    import.meta.env.VITE_FUNCTIONS_URL ?? `${apiBaseUrl()}/functions/v1`;
  return `${base.replace(/\/$/, "")}/${path.replace(/^\//, "")}`;
}

export async function invokeFunction(
  name: string,
  opts: {
    body?: unknown;
    headers?: Record<string, string>;
  } = {},
  retried = false,
): Promise<{ data: unknown; error: Error | null }> {
  const headers = await authHeaders({
    "Content-Type": "application/json",
    ...opts.headers,
  });
  let res: Response;
  try {
    res = await fetch(functionsUrl(name), {
      method: "POST",
      headers,
      body: opts.body != null ? JSON.stringify(opts.body) : undefined,
    });
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    if (/failed to fetch|networkerror|load failed|connection refused/i.test(msg)) {
      return {
        data: null,
        error: new Error(
          "Cannot reach the local backend. Is the SSH tunnel up and is the Ubuntu backend running?",
        ),
      };
    }
    return { data: null, error: e instanceof Error ? e : new Error(msg) };
  }

  if (res.status === 401 && !retried) {
    const token = await remintSessionAfter401();
    if (token) {
      return invokeFunction(name, opts, true);
    }
  }

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg =
      typeof data === "object" && data && "error" in data
        ? String((data as { error: unknown }).error)
        : `HTTP ${res.status}`;
    return { data: null, error: new Error(msg) };
  }
  return { data, error: null };
}
