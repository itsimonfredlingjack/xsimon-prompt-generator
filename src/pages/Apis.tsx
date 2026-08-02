import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowLeft, Network, Plus, Trash2, Loader2, Key } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/contexts/AuthContext";
import { useToast } from "@/hooks/use-toast";
import { cn } from "@/lib/utils";

type ApiRow = {
  id: string;
  name: string;
  description: string;
  base_url: string;
  auth_header_name: string | null;
  enabled: boolean;
  has_auth: boolean;
  created_at: string;
};

export default function Apis() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { toast } = useToast();
  const [apis, setApis] = useState<ApiRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({
    name: "",
    description: "",
    base_url: "",
    auth_header_name: "Authorization",
    auth_header_value: "",
  });

  const load = async () => {
    setLoading(true);
    try {
      const data = await api.get<unknown[]>("custom_apis", { order: "created_at.desc" });
      setApis((data ?? []).map((a) => ({
        ...a,
        has_auth: !!(a.auth_header_name && a.auth_header_value),
        auth_header_value: undefined,
      })) as ApiRow[]);
    } catch {
      setApis([]);
    }
    setLoading(false);
  };

  useEffect(() => { if (user) load(); }, [user]);

  const create = async () => {
    if (!user || !form.name || !form.base_url) {
      toast({ title: "Name and base URL are required", variant: "destructive" });
      return;
    }
    const slug = form.name.trim().toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "");
    if (!slug) {
      toast({ title: "Invalid name", description: "Use letters, numbers, underscores.", variant: "destructive" });
      return;
    }
    try {
      await api.post("custom_apis", {
        name: slug,
        description: form.description.trim(),
        base_url: form.base_url.trim().replace(/\/$/, ""),
        auth_header_name: form.auth_header_name.trim() || null,
        auth_header_value: form.auth_header_value || null,
      });
    } catch (e: unknown) {
      toast({ title: "Could not save", description: (e instanceof Error ? e.message : String(e)), variant: "destructive" });
      return;
    }
    setCreating(false);
    setForm({ name: "", description: "", base_url: "", auth_header_name: "Authorization", auth_header_value: "" });
    load();
  };

  const toggle = async (a: ApiRow) => {
    const next = !a.enabled;
    setApis((prev) => prev.map((x) => x.id === a.id ? { ...x, enabled: next } : x));
    await api.patch(`custom_apis/${a.id}`, { enabled: next });
  };

  const remove = async (id: string) => {
    setApis((prev) => prev.filter((x) => x.id !== id));
    await api.delete(`custom_apis/${id}`);
  };

  return (
    <main className="min-h-dvh bg-chat-bg text-chat-text">
      <header className="h-14 border-b border-chat-border flex items-center justify-between px-6 sticky top-0 bg-chat-bg/80 backdrop-blur-md z-10">
        <div className="flex items-center gap-3">
          <button onClick={() => navigate(-1)} aria-label="Go back" className="p-1.5 rounded-md hover:bg-chat-border">
            <ArrowLeft className="w-4 h-4 text-zinc-400" aria-hidden="true" />
          </button>
          <Network className="w-4 h-4 text-chat-accent" aria-hidden="true" />
          <span className="text-sm font-semibold tracking-tight">Custom APIs</span>
          <span className="text-[10px] px-1.5 py-0.5 bg-chat-border border border-white/10 rounded text-zinc-500 uppercase font-mono">
            {apis.length}
          </span>
        </div>
        <button
          onClick={() => setCreating((c) => !c)}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs bg-chat-accent text-black rounded-md hover:opacity-90"
        >
          <Plus className="w-3.5 h-3.5" aria-hidden="true" /> New API
        </button>
      </header>

      <div className="max-w-4xl mx-auto px-6 py-8 space-y-6">
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight">API builder</h1>
          <p className="text-sm text-zinc-500 leading-relaxed max-w-2xl">
            Add REST APIs the agent can call via the <code className="px-1 py-0.5 bg-chat-border rounded text-[11px] font-mono">call_custom_api</code> tool.
            Auth header values are stored server-side and never returned to the browser.
          </p>
        </div>

        {creating && (
          <div className="border border-chat-border rounded-xl p-4 space-y-3 bg-chat-panel">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="api-name" className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Name</label>
                <input
                  id="api-name"
                  value={form.name}
                  onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
                  placeholder="github"
                  className="w-full mt-1 bg-black border border-chat-border rounded-md px-2 py-1.5 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-chat-accent/50 focus:border-chat-accent/50"
                />
              </div>
              <div>
                <label htmlFor="api-base" className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Base URL</label>
                <input
                  id="api-base"
                  value={form.base_url}
                  onChange={(e) => setForm((f) => ({ ...f, base_url: e.target.value }))}
                  placeholder="https://api.github.com"
                  className="w-full mt-1 bg-black border border-chat-border rounded-md px-2 py-1.5 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-chat-accent/50 focus:border-chat-accent/50"
                />
              </div>
            </div>
            <div>
              <label htmlFor="api-desc" className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Description</label>
              <input
                id="api-desc"
                value={form.description}
                onChange={(e) => setForm((f) => ({ ...f, description: e.target.value }))}
                placeholder="GitHub REST API v3 — issues, repos, PRs"
                className="w-full mt-1 bg-black border border-chat-border rounded-md px-2 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-chat-accent/50 focus:border-chat-accent/50"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="api-auth-name" className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Auth header name</label>
                <input
                  id="api-auth-name"
                  value={form.auth_header_name}
                  onChange={(e) => setForm((f) => ({ ...f, auth_header_name: e.target.value }))}
                  placeholder="Authorization"
                  className="w-full mt-1 bg-black border border-chat-border rounded-md px-2 py-1.5 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-chat-accent/50 focus:border-chat-accent/50"
                />
              </div>
              <div>
                <label htmlFor="api-auth-value" className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Auth header value</label>
                <input
                  id="api-auth-value"
                  type="password"
                  value={form.auth_header_value}
                  onChange={(e) => setForm((f) => ({ ...f, auth_header_value: e.target.value }))}
                  placeholder="Bearer ghp_…"
                  className="w-full mt-1 bg-black border border-chat-border rounded-md px-2 py-1.5 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-chat-accent/50 focus:border-chat-accent/50"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button onClick={() => setCreating(false)} className="px-3 py-1.5 text-xs text-zinc-400 hover:text-white">
                Cancel
              </button>
              <button onClick={create} className="px-3 py-1.5 text-xs bg-chat-accent text-black rounded-md hover:opacity-90">
                Save
              </button>
            </div>
          </div>
        )}

        {loading ? (
          <div className="flex items-center justify-center py-16 text-zinc-600">
            <Loader2 className="w-4 h-4 animate-spin" />
          </div>
        ) : apis.length === 0 ? (
          <div className="border border-chat-border rounded-xl py-16 text-center text-sm text-zinc-500">
            No APIs yet. Add one to let the agent call it via <code className="font-mono">call_custom_api</code>.
          </div>
        ) : (
          <ul className="space-y-2">
            {apis.map((a) => (
              <li key={a.id} className="bg-chat-panel border border-chat-border rounded-lg p-4 group hover:border-chat-accent/30">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 mb-1">
                      <span className="text-[13px] font-mono font-bold text-chat-accent">{a.name}</span>
                      <span className="text-[10px] font-mono text-zinc-500 truncate">{a.base_url}</span>
                      {a.has_auth && (
                        <span className="inline-flex items-center gap-1 text-[10px] font-mono text-amber-300 bg-amber-500/10 px-1.5 py-0.5 rounded">
                          <Key className="w-3 h-3" /> {a.auth_header_name}
                        </span>
                      )}
                      <span className={cn(
                        "text-[10px] font-mono uppercase ml-auto",
                        a.enabled ? "text-green-400" : "text-zinc-600",
                      )}>
                        {a.enabled ? "Enabled" : "Paused"}
                      </span>
                    </div>
                    {a.description && (
                      <div className="text-sm text-zinc-400">{a.description}</div>
                    )}
                  </div>
                  <div className="flex items-center gap-1 shrink-0 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
                    <button onClick={() => toggle(a)} aria-label={a.enabled ? `Pause API ${a.name}` : `Enable API ${a.name}`} className="px-2 py-1 text-[10px] font-mono uppercase text-zinc-500 hover:text-white">
                      {a.enabled ? "Pause" : "Enable"}
                    </button>
                    <button onClick={() => remove(a.id)} aria-label={`Delete API ${a.name}`} className="p-1.5 rounded-md text-zinc-500 hover:text-red-400 hover:bg-red-500/10">
                      <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                    </button>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </main>
  );
}
