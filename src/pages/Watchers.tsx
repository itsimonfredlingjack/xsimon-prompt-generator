import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowLeft, FolderOpen, Plus, Trash2, Play, Loader2 } from "lucide-react";
import { supabase } from "@/integrations/supabase/client";
import { useAuth } from "@/contexts/AuthContext";
import { useToast } from "@/hooks/use-toast";
import { cn } from "@/lib/utils";
import { functionsUrl } from "@/lib/functions";

type Watcher = {
  id: string;
  bucket: string;
  path_prefix: string;
  event_types: string[];
  instructions: string;
  enabled: boolean;
  last_triggered_at: string | null;
  created_at: string;
};

const EVENTS = ["INSERT", "UPDATE", "DELETE"] as const;

export default function Watchers() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { toast } = useToast();
  const [watchers, setWatchers] = useState<Watcher[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({
    bucket: "",
    path_prefix: "",
    event_types: ["INSERT"] as string[],
    instructions: "",
  });

  const load = async () => {
    setLoading(true);
    const { data } = await supabase
      .from("storage_watchers")
      .select("*")
      .order("created_at", { ascending: false });
    setWatchers((data ?? []) as Watcher[]);
    setLoading(false);
  };

  useEffect(() => { if (user) load(); }, [user]);

  const create = async () => {
    if (!user || !form.bucket || !form.instructions) {
      toast({ title: "Bucket and instructions are required", variant: "destructive" });
      return;
    }
    const { error } = await supabase.from("storage_watchers").insert({
      user_id: user.id,
      bucket: form.bucket.trim(),
      path_prefix: form.path_prefix.trim(),
      event_types: form.event_types.length ? form.event_types : ["INSERT"],
      instructions: form.instructions.trim(),
    });
    if (error) {
      toast({ title: "Could not create watcher", description: error.message, variant: "destructive" });
      return;
    }
    setCreating(false);
    setForm({ bucket: "", path_prefix: "", event_types: ["INSERT"], instructions: "" });
    load();
  };

  const toggle = async (w: Watcher) => {
    const next = !w.enabled;
    setWatchers((prev) => prev.map((x) => x.id === w.id ? { ...x, enabled: next } : x));
    await supabase.from("storage_watchers").update({ enabled: next }).eq("id", w.id);
  };

  const remove = async (id: string) => {
    setWatchers((prev) => prev.filter((x) => x.id !== id));
    await supabase.from("storage_watchers").delete().eq("id", id);
  };

  const testFire = async (w: Watcher) => {
    const { data: { session } } = await supabase.auth.getSession();
    const watchHeaders: Record<string, string> = {
      "Content-Type": "application/json",
      Authorization: `Bearer ${session?.access_token ?? ""}`,
      apikey: import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
    };
    const watchSecret = import.meta.env.VITE_STORAGE_WATCH_SECRET;
    if (watchSecret) watchHeaders["X-Storage-Watch-Secret"] = watchSecret;

    const res = await fetch(functionsUrl("storage-watch"), {
      method: "POST",
      headers: watchHeaders,
      body: JSON.stringify({
        bucket: w.bucket,
        path: `${w.path_prefix || ""}example.txt`,
        event: w.event_types[0] ?? "INSERT",
        testMode: true,
      }),
    });
    if (res.ok) {
      toast({ title: "Watcher fired", description: "A new thread should appear in chat." });
      load();
    } else {
      toast({ title: "Test failed", description: `HTTP ${res.status}`, variant: "destructive" });
    }
  };

  return (
    <main className="min-h-dvh bg-chat-bg text-chat-text">
      <header className="h-14 border-b border-chat-border flex items-center justify-between px-6 sticky top-0 bg-chat-bg/80 backdrop-blur-md z-10">
        <div className="flex items-center gap-3">
          <button onClick={() => navigate(-1)} aria-label="Go back" className="p-1.5 rounded-md hover:bg-chat-border">
            <ArrowLeft className="w-4 h-4 text-zinc-400" aria-hidden="true" />
          </button>
          <FolderOpen className="w-4 h-4 text-chat-accent" aria-hidden="true" />
          <span className="text-sm font-semibold tracking-tight">Storage watchers</span>
          <span className="text-[10px] px-1.5 py-0.5 bg-chat-border border border-white/10 rounded text-zinc-500 uppercase font-mono">
            {watchers.length}
          </span>
        </div>
        <button
          onClick={() => setCreating((c) => !c)}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs bg-chat-accent text-black rounded-md hover:opacity-90"
        >
          <Plus className="w-3.5 h-3.5" aria-hidden="true" /> New watcher
        </button>
      </header>

      <div className="max-w-4xl mx-auto px-6 py-8 space-y-6">
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight">Storage watchers</h1>
          <p className="text-sm text-zinc-500 leading-relaxed max-w-2xl">
            Fire the agent automatically when files change in a Lovable Cloud Storage bucket.
            Each match creates a new chat thread with your instructions, ready for the agent to react.
            Wire your upload code to POST <code className="px-1 py-0.5 bg-chat-border rounded text-[11px] font-mono">/functions/v1/storage-watch</code> with{" "}
            <code className="px-1 py-0.5 bg-chat-border rounded text-[11px] font-mono">{`{bucket, path, event}`}</code>, or use the test button.
          </p>
        </div>

        {creating && (
          <div className="border border-chat-border rounded-xl p-4 space-y-3 bg-chat-panel">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="watcher-bucket" className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Bucket</label>
                <input
                  id="watcher-bucket"
                  value={form.bucket}
                  onChange={(e) => setForm((f) => ({ ...f, bucket: e.target.value }))}
                  placeholder="avatars"
                  className="w-full mt-1 bg-black border border-chat-border rounded-md px-2 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-chat-accent/50 focus:border-chat-accent/50"
                />
              </div>
              <div>
                <label htmlFor="watcher-prefix" className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Path prefix (optional)</label>
                <input
                  id="watcher-prefix"
                  value={form.path_prefix}
                  onChange={(e) => setForm((f) => ({ ...f, path_prefix: e.target.value }))}
                  placeholder="incoming/"
                  className="w-full mt-1 bg-black border border-chat-border rounded-md px-2 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-chat-accent/50 focus:border-chat-accent/50"
                />
              </div>
            </div>
            <div>
              <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Events</span>
              <div className="flex gap-2 mt-1" role="group" aria-label="Event types">
                {EVENTS.map((ev) => {
                  const pressed = form.event_types.includes(ev);
                  return (
                    <button
                      key={ev}
                      type="button"
                      aria-pressed={pressed}
                      onClick={() => setForm((f) => ({
                        ...f,
                        event_types: f.event_types.includes(ev)
                          ? f.event_types.filter((x) => x !== ev)
                          : [...f.event_types, ev],
                      }))}
                      className={cn(
                        "px-2 py-1 text-[11px] font-mono uppercase tracking-wider rounded border",
                        pressed
                          ? "bg-chat-accent/10 border-chat-accent/40 text-chat-accent"
                          : "border-chat-border text-zinc-500",
                      )}
                    >
                      {ev}
                    </button>
                  );
                })}
              </div>
            </div>
            <div>
              <label htmlFor="watcher-instructions" className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Instructions for the agent</label>
              <textarea
                id="watcher-instructions"
                value={form.instructions}
                onChange={(e) => setForm((f) => ({ ...f, instructions: e.target.value }))}
                rows={3}
                placeholder="Summarize the uploaded file and tag relevant team members."
                className="w-full mt-1 bg-black border border-chat-border rounded-md p-2 text-sm focus:outline-none focus:ring-2 focus:ring-chat-accent/50 focus:border-chat-accent/50 resize-y"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button onClick={() => setCreating(false)} className="px-3 py-1.5 text-xs text-zinc-400 hover:text-white">
                Cancel
              </button>
              <button onClick={create} className="px-3 py-1.5 text-xs bg-chat-accent text-black rounded-md hover:opacity-90">
                Create
              </button>
            </div>
          </div>
        )}

        {loading ? (
          <div className="flex items-center justify-center py-16 text-zinc-600">
            <Loader2 className="w-4 h-4 animate-spin" />
          </div>
        ) : watchers.length === 0 ? (
          <div className="border border-chat-border rounded-xl py-16 text-center text-sm text-zinc-500">
            No watchers yet. Create one to wire storage events to the agent.
          </div>
        ) : (
          <ul className="space-y-2">
            {watchers.map((w) => (
              <li key={w.id} className="bg-chat-panel border border-chat-border rounded-lg p-4 group hover:border-chat-accent/30 transition-colors">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 mb-2">
                      <span className="text-[11px] font-mono text-chat-accent bg-chat-accent/10 px-1.5 py-0.5 rounded">
                        {w.bucket}/{w.path_prefix || "*"}
                      </span>
                      {w.event_types.map((e) => (
                        <span key={e} className="text-[10px] font-mono uppercase text-zinc-500 border border-chat-border px-1 py-0.5 rounded">
                          {e}
                        </span>
                      ))}
                      <span className={cn(
                        "text-[10px] font-mono uppercase ml-auto",
                        w.enabled ? "text-green-400" : "text-zinc-600",
                      )}>
                        {w.enabled ? "Enabled" : "Paused"}
                      </span>
                    </div>
                    <div className="text-sm text-zinc-300 leading-relaxed">{w.instructions}</div>
                    {w.last_triggered_at && (
                      <div className="text-[10px] font-mono text-zinc-600 mt-2">
                        Last fired {new Date(w.last_triggered_at).toLocaleString()}
                      </div>
                    )}
                  </div>
                  <div className="flex items-center gap-1 shrink-0 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
                    <button onClick={() => testFire(w)} aria-label={`Fire test for ${w.bucket}`} title="Fire test" className="p-1.5 rounded-md text-zinc-400 hover:text-chat-accent hover:bg-chat-accent/10">
                      <Play className="w-3.5 h-3.5" aria-hidden="true" />
                    </button>
                    <button onClick={() => toggle(w)} aria-label={w.enabled ? `Pause watcher for ${w.bucket}` : `Enable watcher for ${w.bucket}`} className="px-2 py-1 text-[10px] font-mono uppercase text-zinc-500 hover:text-white">
                      {w.enabled ? "Pause" : "Enable"}
                    </button>
                    <button onClick={() => remove(w.id)} aria-label={`Delete watcher for ${w.bucket}`} className="p-1.5 rounded-md text-zinc-500 hover:text-red-400 hover:bg-red-500/10">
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
