// Helper for calling Lovable Connector Gateway endpoints.
const GATEWAY = "https://connector-gateway.lovable.dev";

export type GatewayCallOpts = {
  connectorId: "google_calendar" | "gmail";
  path: string; // starts with /
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  query?: Record<string, string | number | undefined>;
  body?: unknown;
};

function apiKeyEnvFor(connector: string): string {
  if (connector === "google_calendar") return "GOOGLE_CALENDAR_API_KEY";
  if (connector === "gmail") return "GMAIL_API_KEY";
  return `${connector.toUpperCase()}_API_KEY`;
}

export async function gatewayCall({ connectorId, path, method = "GET", query, body }: GatewayCallOpts) {
  const lovableKey = Deno.env.get("LOVABLE_API_KEY");
  const connectorKey = Deno.env.get(apiKeyEnvFor(connectorId));
  if (!lovableKey) throw new Error("LOVABLE_API_KEY missing");
  if (!connectorKey) throw new Error(`${connectorId.toUpperCase()}_NOT_CONNECTED`);

  let url = `${GATEWAY}/${connectorId}${path.startsWith("/") ? path : `/${path}`}`;
  if (query) {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) {
      if (v != null) qs.set(k, String(v));
    }
    const s = qs.toString();
    if (s) url += (url.includes("?") ? "&" : "?") + s;
  }

  const res = await fetch(url, {
    method,
    headers: {
      Authorization: `Bearer ${lovableKey}`,
      "X-Connection-Api-Key": connectorKey,
      "Content-Type": "application/json",
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  let data: unknown = text;
  try { data = JSON.parse(text); } catch { /* keep as text */ }
  if (!res.ok) {
    throw new Error(typeof data === "object" ? JSON.stringify(data) : String(data));
  }
  return data;
}
