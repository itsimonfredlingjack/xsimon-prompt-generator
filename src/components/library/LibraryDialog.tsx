import { useEffect, useState } from "react";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
import { supabase } from "@/integrations/supabase/client";
import { useAuth } from "@/contexts/AuthContext";
import { useToast } from "@/hooks/use-toast";
import { SKILLS_CATALOG, type CatalogSkill } from "@/lib/skills-catalog";
import { Plus, Trash2, Loader2, CheckCircle2, XCircle, RefreshCw, Sparkles, Server, Store } from "lucide-react";
import { cn } from "@/lib/utils";
import { invokeFunction } from "@/lib/functions";

type Skill = {
  id: string;
  name: string;
  description: string;
  system_prompt: string;
  tags: string[];
  enabled: boolean;
  source: string;
};

type McpServer = {
  id: string;
  name: string;
  url: string;
  enabled: boolean;
  status: string;
  status_message: string | null;
  tool_count: number;
  tool_names: string[];
  last_checked_at: string | null;
};

export function LibraryDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-4xl bg-chat-panel border-chat-border text-chat-text p-0 max-h-[85vh] overflow-hidden flex flex-col">
        <DialogHeader className="px-6 pt-6 pb-4 border-b border-chat-border">
          <DialogTitle className="text-base font-semibold tracking-tight flex items-center gap-2">
            <div className="w-5 h-5 bg-chat-accent rounded-sm flex items-center justify-center">
              <span className="text-[9px] font-bold text-black">XS</span>
            </div>
            Library
          </DialogTitle>
        </DialogHeader>
        <Tabs defaultValue="skills" className="flex-1 flex flex-col overflow-hidden">
          <TabsList className="bg-transparent border-b border-chat-border rounded-none h-11 px-6 justify-start gap-2 shrink-0">
            <TabTrig value="skills" icon={<Sparkles className="w-3.5 h-3.5" />}>Skills</TabTrig>
            <TabTrig value="mcp" icon={<Server className="w-3.5 h-3.5" />}>MCP Servers</TabTrig>
            <TabTrig value="market" icon={<Store className="w-3.5 h-3.5" />}>Marketplace</TabTrig>
          </TabsList>
          <div className="flex-1 overflow-y-auto">
            <TabsContent value="skills" className="m-0 p-6"><SkillsPanel /></TabsContent>
            <TabsContent value="mcp" className="m-0 p-6"><McpPanel /></TabsContent>
            <TabsContent value="market" className="m-0 p-6"><MarketPanel /></TabsContent>
          </div>
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}

function TabTrig({ value, icon, children }: any) {
  return (
    <TabsTrigger
      value={value}
      className="data-[state=active]:bg-chat-border data-[state=active]:text-white data-[state=active]:shadow-none text-zinc-500 text-xs font-mono uppercase tracking-wider gap-1.5 rounded-md px-3"
    >
      {icon}{children}
    </TabsTrigger>
  );
}

/* ----------------------------- Skills ----------------------------- */

function SkillsPanel() {
  const { user } = useAuth();
  const { toast } = useToast();
  const [skills, setSkills] = useState<Skill[]>([]);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState<Skill | null>(null);
  const [creating, setCreating] = useState(false);

  const load = async () => {
    setLoading(true);
    const { data } = await supabase.from("skills").select("*").order("created_at", { ascending: false });
    setSkills((data as any) ?? []);
    setLoading(false);
  };
  useEffect(() => { if (user) load(); }, [user]);

  const toggleEnabled = async (s: Skill, enabled: boolean) => {
    await supabase.from("skills").update({ enabled }).eq("id", s.id);
    setSkills((prev) => prev.map((x) => x.id === s.id ? { ...x, enabled } : x));
  };

  const remove = async (s: Skill) => {
    await supabase.from("skills").delete().eq("id", s.id);
    setSkills((prev) => prev.filter((x) => x.id !== s.id));
  };

  const installCatalog = async (c: CatalogSkill) => {
    if (!user) return;
    const { error } = await supabase.from("skills").insert({
      user_id: user.id,
      name: c.name,
      description: c.description,
      system_prompt: c.system_prompt,
      tags: c.tags,
      enabled: true,
      source: `catalog:${c.slug}`,
    });
    if (error) {
      toast({ title: "Install failed", description: error.message, variant: "destructive" });
      return;
    }
    toast({ title: `Installed ${c.name}` });
    load();
  };

  const installedSlugs = new Set(skills.map((s) => s.source.startsWith("catalog:") ? s.source.slice(8) : null).filter(Boolean));

  return (
    <div className="space-y-8">
      <section>
        <SectionHeader title="Your skills" sub={`${skills.length} installed`}>
          <Button size="sm" onClick={() => setCreating(true)} className="bg-chat-accent text-black hover:bg-[#ff7a55]">
            <Plus className="w-3.5 h-3.5 mr-1" /> New skill
          </Button>
        </SectionHeader>
        {loading ? <Loader /> : skills.length === 0 ? (
          <Empty text="No skills yet. Install one from the catalog below or create your own." />
        ) : (
          <div className="space-y-2">
            {skills.map((s) => (
              <div key={s.id} className="border border-chat-border rounded-lg p-4 bg-chat-bg/40 flex items-start gap-4">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 mb-1">
                    <h3 className="text-sm font-medium">{s.name}</h3>
                    {s.tags.map((t) => (
                      <span key={t} className="text-[10px] font-mono uppercase tracking-wider px-1.5 py-0.5 bg-chat-border rounded text-zinc-500">{t}</span>
                    ))}
                  </div>
                  <p className="text-xs text-zinc-500 leading-relaxed">{s.description}</p>
                </div>
                <div className="flex items-center gap-3 shrink-0">
                  <Switch checked={s.enabled} onCheckedChange={(v) => toggleEnabled(s, v)} />
                  <button onClick={() => setEditing(s)} className="text-[11px] uppercase tracking-wider text-zinc-500 hover:text-white">Edit</button>
                  <button onClick={() => remove(s)} className="text-zinc-600 hover:text-red-400"><Trash2 className="w-3.5 h-3.5" /></button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section>
        <SectionHeader title="Catalog" sub="One-click install" />
        <div className="grid sm:grid-cols-2 gap-2">
          {SKILLS_CATALOG.map((c) => {
            const installed = installedSlugs.has(c.slug);
            return (
              <div key={c.slug} className="border border-chat-border rounded-lg p-4 bg-chat-bg/40">
                <div className="flex items-center justify-between mb-1">
                  <h3 className="text-sm font-medium">{c.name}</h3>
                  <Button
                    size="sm"
                    variant={installed ? "secondary" : "outline"}
                    disabled={installed}
                    onClick={() => installCatalog(c)}
                    className="h-7 text-[11px] uppercase tracking-wider"
                  >
                    {installed ? "Installed" : "Install"}
                  </Button>
                </div>
                <p className="text-xs text-zinc-500 leading-relaxed mb-2">{c.description}</p>
                <div className="flex gap-1">
                  {c.tags.map((t) => (
                    <span key={t} className="text-[10px] font-mono uppercase tracking-wider px-1.5 py-0.5 bg-chat-border rounded text-zinc-500">{t}</span>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {(creating || editing) && (
        <SkillEditor
          skill={editing}
          onClose={() => { setCreating(false); setEditing(null); }}
          onSaved={() => { setCreating(false); setEditing(null); load(); }}
        />
      )}
    </div>
  );
}

function SkillEditor({ skill, onClose, onSaved }: { skill: Skill | null; onClose: () => void; onSaved: () => void }) {
  const { user } = useAuth();
  const { toast } = useToast();
  const [name, setName] = useState(skill?.name ?? "");
  const [description, setDescription] = useState(skill?.description ?? "");
  const [systemPrompt, setSystemPrompt] = useState(skill?.system_prompt ?? "");
  const [tagsInput, setTagsInput] = useState(skill?.tags.join(", ") ?? "");
  const [saving, setSaving] = useState(false);

  const save = async () => {
    if (!user || !name.trim() || !systemPrompt.trim()) {
      toast({ title: "Name and system prompt are required", variant: "destructive" });
      return;
    }
    setSaving(true);
    const tags = tagsInput.split(",").map((t) => t.trim()).filter(Boolean);
    const payload = { name: name.trim(), description: description.trim(), system_prompt: systemPrompt, tags };
    const { error } = skill
      ? await supabase.from("skills").update(payload).eq("id", skill.id)
      : await supabase.from("skills").insert({ ...payload, user_id: user.id, source: "user" });
    setSaving(false);
    if (error) { toast({ title: "Save failed", description: error.message, variant: "destructive" }); return; }
    onSaved();
  };

  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent className="max-w-xl bg-chat-panel border-chat-border text-chat-text">
        <DialogHeader>
          <DialogTitle className="text-sm">{skill ? "Edit skill" : "New skill"}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} className="bg-chat-bg border-chat-border" /></Field>
          <Field label="Description"><Input value={description} onChange={(e) => setDescription(e.target.value)} className="bg-chat-bg border-chat-border" /></Field>
          <Field label="Tags (comma-separated)"><Input value={tagsInput} onChange={(e) => setTagsInput(e.target.value)} className="bg-chat-bg border-chat-border" /></Field>
          <Field label="System prompt">
            <Textarea value={systemPrompt} onChange={(e) => setSystemPrompt(e.target.value)} rows={8} className="bg-chat-bg border-chat-border font-mono text-xs" />
          </Field>
        </div>
        <div className="flex justify-end gap-2 mt-4">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button disabled={saving} onClick={save} className="bg-chat-accent text-black hover:bg-[#ff7a55]">
            {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : "Save"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ----------------------------- MCP Servers ----------------------------- */

function McpPanel() {
  const { user } = useAuth();
  const { toast } = useToast();
  const [servers, setServers] = useState<McpServer[]>([]);
  const [loading, setLoading] = useState(true);
  const [adding, setAdding] = useState(false);

  const load = async () => {
    setLoading(true);
    const { data } = await supabase
      .from("mcp_servers")
      .select("id,name,url,enabled,status,status_message,tool_count,tool_names,last_checked_at")
      .order("created_at", { ascending: false });
    setServers((data as any) ?? []);
    setLoading(false);
  };
  useEffect(() => { if (user) load(); }, [user]);

  const toggleEnabled = async (s: McpServer, enabled: boolean) => {
    await supabase.from("mcp_servers").update({ enabled }).eq("id", s.id);
    setServers((prev) => prev.map((x) => x.id === s.id ? { ...x, enabled } : x));
  };

  const remove = async (s: McpServer) => {
    await supabase.from("mcp_servers").delete().eq("id", s.id);
    setServers((prev) => prev.filter((x) => x.id !== s.id));
  };

  const test = async (s: McpServer) => {
    const { data: { session } } = await supabase.auth.getSession();
    const { data, error } = await invokeFunction("mcp-test", {
      body: { id: s.id, url: s.url },
      headers: { Authorization: `Bearer ${session?.access_token ?? ""}` },
    });
    if (error) { toast({ title: "Test failed", description: error.message, variant: "destructive" }); return; }
    const result = data as { ok?: boolean; tool_count?: number; error?: string };
    if (result?.ok) toast({ title: `${s.name}: ${result.tool_count} tools` });
    else toast({ title: `${s.name} failed`, description: result?.error, variant: "destructive" });
    load();
  };

  return (
    <div className="space-y-6">
      <SectionHeader title="MCP servers" sub={`${servers.length} configured`}>
        <Button size="sm" onClick={() => setAdding(true)} className="bg-chat-accent text-black hover:bg-[#ff7a55]">
          <Plus className="w-3.5 h-3.5 mr-1" /> Add server
        </Button>
      </SectionHeader>

      {loading ? <Loader /> : servers.length === 0 ? (
        <Empty text="No MCP servers yet. Add a remote MCP server URL to extend the agent with new tools." />
      ) : (
        <div className="space-y-2">
          {servers.map((s) => (
            <div key={s.id} className="border border-chat-border rounded-lg p-4 bg-chat-bg/40">
              <div className="flex items-start gap-4">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 mb-1">
                    <h3 className="text-sm font-medium truncate">{s.name}</h3>
                    <StatusPill status={s.status} />
                    {s.tool_count > 0 && (
                      <span className="text-[10px] font-mono uppercase tracking-wider px-1.5 py-0.5 bg-chat-border rounded text-zinc-400">
                        {s.tool_count} tools
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-zinc-500 font-mono truncate">{s.url}</p>
                  {s.status_message && (
                    <p className="text-xs text-red-400/80 mt-1 font-mono">{s.status_message}</p>
                  )}
                </div>
                <div className="flex items-center gap-3 shrink-0">
                  <Switch checked={s.enabled} onCheckedChange={(v) => toggleEnabled(s, v)} />
                  <button onClick={() => test(s)} className="text-zinc-500 hover:text-white" title="Re-test"><RefreshCw className="w-3.5 h-3.5" /></button>
                  <button onClick={() => remove(s)} className="text-zinc-600 hover:text-red-400"><Trash2 className="w-3.5 h-3.5" /></button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {adding && <McpEditor onClose={() => setAdding(false)} onSaved={() => { setAdding(false); load(); }} />}
    </div>
  );
}

function McpEditor({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const { user } = useAuth();
  const { toast } = useToast();
  const [name, setName] = useState("");
  const [url, setUrl] = useState("https://");
  const [token, setToken] = useState("");
  const [saving, setSaving] = useState(false);

  const save = async () => {
    if (!user || !name.trim() || !url.startsWith("https://")) {
      toast({ title: "Name and https URL are required", variant: "destructive" });
      return;
    }
    setSaving(true);
    const { data: inserted, error } = await supabase.from("mcp_servers").insert({
      user_id: user.id, name: name.trim(), url: url.trim(), bearer_token: token.trim() || null, enabled: true,
    }).select("id").single();
    if (error || !inserted) { setSaving(false); toast({ title: "Save failed", description: error?.message, variant: "destructive" }); return; }

    // Test immediately
    const { data: { session } } = await supabase.auth.getSession();
    const { data } = await invokeFunction("mcp-test", {
      body: { id: inserted.id, url: url.trim(), bearer_token: token.trim() || null },
      headers: { Authorization: `Bearer ${session?.access_token ?? ""}` },
    });
    setSaving(false);
    const result = data as { ok?: boolean; tool_count?: number; error?: string };
    if (result?.ok) toast({ title: `Connected: ${result.tool_count} tools available` });
    else toast({ title: "Saved, but test failed", description: result?.error, variant: "destructive" });
    onSaved();
  };

  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent className="max-w-md bg-chat-panel border-chat-border text-chat-text">
        <DialogHeader><DialogTitle className="text-sm">Add MCP server</DialogTitle></DialogHeader>
        <div className="space-y-3">
          <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="My MCP" className="bg-chat-bg border-chat-border" /></Field>
          <Field label="URL (https only)"><Input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://example.com/mcp" className="bg-chat-bg border-chat-border font-mono text-xs" /></Field>
          <Field label="Bearer token (optional)"><Input type="password" value={token} onChange={(e) => setToken(e.target.value)} className="bg-chat-bg border-chat-border font-mono text-xs" /></Field>
          <p className="text-[11px] text-zinc-500 leading-relaxed">
            Connects to a remote MCP server over Streamable HTTP. Tools become available to the agent on your next message.
          </p>
        </div>
        <div className="flex justify-end gap-2 mt-4">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button disabled={saving} onClick={save} className="bg-chat-accent text-black hover:bg-[#ff7a55]">
            {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : "Save & test"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function StatusPill({ status }: { status: string }) {
  const map: Record<string, { c: string; i: any; l: string }> = {
    ready: { c: "text-green-400 bg-green-500/10 border-green-500/30", i: <CheckCircle2 className="w-3 h-3" />, l: "Ready" },
    error: { c: "text-red-400 bg-red-500/10 border-red-500/30", i: <XCircle className="w-3 h-3" />, l: "Error" },
    unknown: { c: "text-zinc-500 bg-chat-border border-chat-border", i: null, l: "Untested" },
  };
  const v = map[status] ?? map.unknown;
  return (
    <span className={cn("inline-flex items-center gap-1 text-[10px] font-mono uppercase tracking-wider px-1.5 py-0.5 rounded border", v.c)}>
      {v.i} {v.l}
    </span>
  );
}

/* ----------------------------- Marketplace ----------------------------- */

function MarketPanel() {
  return (
    <div className="border border-dashed border-chat-border rounded-lg p-12 text-center">
      <Store className="w-8 h-8 mx-auto text-zinc-600 mb-3" />
      <h3 className="text-sm font-medium mb-1">Marketplace coming soon</h3>
      <p className="text-xs text-zinc-500 max-w-sm mx-auto leading-relaxed">
        Curated, one-click installable skills, MCP servers, and plugins from the xsimon community.
        For now, install starter skills from the Skills tab.
      </p>
    </div>
  );
}

/* ----------------------------- Bits ----------------------------- */

function SectionHeader({ title, sub, children }: any) {
  return (
    <div className="flex items-center justify-between mb-4">
      <div>
        <h2 className="text-sm font-semibold">{title}</h2>
        {sub && <p className="text-[11px] font-mono uppercase tracking-wider text-zinc-500 mt-0.5">{sub}</p>}
      </div>
      {children}
    </div>
  );
}
function Field({ label, children }: any) {
  return (
    <label className="block">
      <div className="text-[11px] font-mono uppercase tracking-wider text-zinc-500 mb-1.5">{label}</div>
      {children}
    </label>
  );
}
function Loader() { return <div className="py-8 flex justify-center text-zinc-600"><Loader2 className="w-4 h-4 animate-spin" /></div>; }
function Empty({ text }: { text: string }) {
  return <div className="border border-dashed border-chat-border rounded-lg p-8 text-center text-xs text-zinc-500">{text}</div>;
}
