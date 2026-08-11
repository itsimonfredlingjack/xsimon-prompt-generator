/**
 * Local backend REST client (replaces Supabase PostgREST).
 */

import { authHeaders, authenticatedFetch, remintSessionAfter401 } from "@/lib/device-token";

export function apiBaseUrl(): string {
  const base =
    import.meta.env.VITE_API_URL ??
    import.meta.env.VITE_FUNCTIONS_URL?.replace(/\/functions\/v1\/?$/, "") ??
    "http://127.0.0.1:54322";
  return base.replace(/\/$/, "");
}

export function apiUrl(path: string): string {
  return `${apiBaseUrl()}/api/v1/${path.replace(/^\//, "")}`;
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  query?: Record<string, string | number | boolean | undefined | null>,
  retried = false,
): Promise<T> {
  const url = new URL(apiUrl(path));
  if (query) {
    for (const [k, v] of Object.entries(query)) {
      if (v === undefined || v === null) continue;
      url.searchParams.set(k, String(v));
    }
  }

  const headers = await authHeaders(
    body !== undefined ? { "Content-Type": "application/json" } : {},
  );

  let res: Response;
  try {
    res = await fetch(url.toString(), {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    if (/failed to fetch|networkerror|load failed|connection refused/i.test(msg)) {
      throw new ApiError(
        "Cannot reach the local backend. Is the SSH tunnel up and is the Ubuntu backend running?",
        0,
      );
    }
    throw e;
  }

  if (res.status === 401 && !retried) {
    const token = await remintSessionAfter401();
    if (token) {
      return request<T>(method, path, body, query, true);
    }
  }

  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg =
      typeof data === "object" && data && "error" in data
        ? String((data as { error: unknown }).error)
        : `HTTP ${res.status}`;
    throw new ApiError(msg, res.status);
  }
  return data as T;
}

export const api = {
  get: <T>(path: string, query?: Record<string, string | number | boolean | undefined | null>) =>
    request<T>("GET", path, undefined, query),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, body),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body),
  delete: <T>(path: string) => request<T>("DELETE", path),
  me: () =>
    api.get<{
      user: { id: string; email: string; full_name: string };
      profile: LocalProfile | null;
    }>("me"),
  health: () => api.get<{ ok: boolean; userId: string }>("health"),
};

/** Exported for streaming transports that need the same 401 policy. */
export { authenticatedFetch };

export type LocalUser = {
  id: string;
  email: string;
};

export type LocalProfile = {
  id: string;
  user_id: string;
  full_name: string;
  job_title: string | null;
  avatar_url: string | null;
  created_at: string;
  updated_at: string;
};

export type ChatThread = {
  id: string;
  user_id: string;
  title: string;
  model: string;
  created_at: string;
  updated_at: string;
};

export type ChatMessage = {
  id: string;
  thread_id: string;
  user_id: string;
  role: string;
  parts: unknown;
  created_at: string;
};
