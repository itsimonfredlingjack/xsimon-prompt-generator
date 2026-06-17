export function functionsUrl(path: string): string {
  const base =
    import.meta.env.VITE_FUNCTIONS_URL ??
    `${import.meta.env.VITE_SUPABASE_URL}/functions/v1`;
  return `${base.replace(/\/$/, "")}/${path.replace(/^\//, "")}`;
}

export async function invokeFunction(
  name: string,
  opts: {
    body?: unknown;
    headers?: Record<string, string>;
  } = {},
): Promise<{ data: unknown; error: Error | null }> {
  const anon = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY as string;
  const res = await fetch(functionsUrl(name), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      apikey: anon,
      ...opts.headers,
    },
    body: opts.body != null ? JSON.stringify(opts.body) : undefined,
  });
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