// Thin Firecrawl v2 client used by the chat agent.
const FIRECRAWL_V2 = "https://api.firecrawl.dev/v2";

function key(): string {
  const k = Deno.env.get("FIRECRAWL_API_KEY");
  if (!k) throw new Error("FIRECRAWL_NOT_CONNECTED");
  return k;
}

export async function fcSearch(query: string, limit = 5) {
  const res = await fetch(`${FIRECRAWL_V2}/search`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${key()}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ query, limit }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as any)?.error ?? `Firecrawl ${res.status}`);
  return data;
}

export async function fcScrape(url: string, format: "markdown" | "summary" = "markdown") {
  const res = await fetch(`${FIRECRAWL_V2}/scrape`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${key()}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      url,
      formats: [format],
      onlyMainContent: true,
    }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as any)?.error ?? `Firecrawl ${res.status}`);
  return data;
}
