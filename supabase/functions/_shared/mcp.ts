// Minimal MCP Streamable HTTP JSON-RPC client.
// We implement just `tools/list` and `tools/call` over HTTP POST.
// MCP spec requires Accept: application/json, text/event-stream.

import { jsonSchema, tool, type Tool } from "npm:ai@5";

export type McpServerConfig = {
  id: string;
  name: string;
  url: string;
  bearer_token?: string | null;
  /** Optional MCP gateway profile, sent as the X-MCP-Profile header (e.g. "admin"). */
  profile?: string | null;
};

export type McpToolInfo = { name: string; description?: string; inputSchema?: any };

function slugify(s: string) {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 32) || "mcp";
}

function isLocalMcpUrl(url: URL): boolean {
  return (
    url.protocol === "http:" &&
    (url.hostname === "127.0.0.1" || url.hostname === "localhost")
  );
}

async function rpc(server: McpServerConfig, method: string, params: any, id: number) {
  const u = new URL(server.url);
  if (u.protocol !== "https:" && !isLocalMcpUrl(u)) {
    throw new Error("MCP URL must be https (or http://127.0.0.1 / localhost for local dev)");
  }

  const res = await fetch(server.url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json, text/event-stream",
      ...(server.bearer_token ? { Authorization: `Bearer ${server.bearer_token}` } : {}),
      ...(server.profile ? { "X-MCP-Profile": server.profile } : {}),
    },
    body: JSON.stringify({ jsonrpc: "2.0", id, method, params }),
  });
  if (!res.ok) {
    const txt = await res.text().catch(() => "");
    throw new Error(`MCP ${method} failed: ${res.status} ${txt.slice(0, 200)}`);
  }
  const ct = res.headers.get("content-type") || "";
  let payload: any;
  if (ct.includes("text/event-stream")) {
    const text = await res.text();
    // Parse SSE: find last data: line that is JSON
    const dataLines = text.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trim());
    const parsed = dataLines.map((d) => { try { return JSON.parse(d); } catch { return null; } }).filter(Boolean);
    payload = parsed[parsed.length - 1];
  } else {
    payload = await res.json();
  }
  if (!payload) throw new Error("Empty MCP response");
  if (payload.error) throw new Error(payload.error.message || "MCP error");
  return payload.result;
}

export async function mcpListTools(server: McpServerConfig): Promise<McpToolInfo[]> {
  const result = await rpc(server, "tools/list", {}, 1);
  return (result?.tools ?? []) as McpToolInfo[];
}

export async function mcpCallTool(server: McpServerConfig, name: string, args: any) {
  const result = await rpc(server, "tools/call", { name, arguments: args }, 2);
  return result;
}

export async function loadMcpTools(servers: McpServerConfig[]): Promise<Record<string, Tool>> {
  const out: Record<string, Tool> = {};
  await Promise.all(
    servers.map(async (srv) => {
      try {
        const tools = await mcpListTools(srv);
        const prefix = slugify(srv.name);
        for (const t of tools) {
          const safeName = `${prefix}__${t.name.replace(/[^a-zA-Z0-9_]/g, "_")}`.slice(0, 60);
          out[safeName] = tool({
            description: t.description || `Tool ${t.name} from MCP server ${srv.name}`,
            inputSchema: jsonSchema(t.inputSchema ?? { type: "object", properties: {} }),
            execute: async (args: any) => {
              try {
                const r = await mcpCallTool(srv, t.name, args);
                return r;
              } catch (e) {
                return { error: String(e instanceof Error ? e.message : e) };
              }
            },
          });
        }
      } catch (e) {
        console.error(`MCP server ${srv.name} failed to load:`, e);
      }
    }),
  );
  return out;
}
