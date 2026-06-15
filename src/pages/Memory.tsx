import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowLeft, Brain, Search, Trash2, Save, Loader2 } from "lucide-react";
import { supabase } from "@/integrations/supabase/client";
import { useAuth } from "@/contexts/AuthContext";
import { useToast } from "@/hooks/use-toast";
import { cn } from "@/lib/utils";

type Memory = {
  id: string;
  content: string;
  category: string;
  created_at: string;
  updated_at: string;
};

const CATEGORIES = ["all", "preference", "fact", "project", "recurring"] as const;

const CATEGORY_COLORS: Record<string, string> = {
  preference: "text-chat-accent bg-chat-accent/10",
  fact: "text-blue-300 bg-blue-500/10",
  project: "text-purple-300 bg-purple-500/10",
  recurring: "text-green-300 bg-green-500/10",
};

export default function Memory() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { toast } = useToast();
  const [memories, setMemories] = useState<Memory[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<(typeof CATEGORIES)[number]>("all");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editValue, setEditValue] = useState("");

  const load = async () => {
    setLoading(true);
    const { data } = await supabase
      .from("agent_memories")
      .select("id,content,category,created_at,updated_at")
      .order("created_at", { ascending: false });
    setMemories((data ?? []) as Memory[]);
    setLoading(false);
  };

  useEffect(() => {
    if (user) load();
  }, [user]);

  const filtered = useMemo(() => {
    const q = search.toLowerCase().trim();
    return memories.filter((m) => {
      if (filter !== "all" && m.category !== filter) return false;
      if (q && !m.content.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [memories, search, filter]);

  const remove = async (id: string) => {
    const prev = memories;
    setMemories((m) => m.filter((x) => x.id !== id));
    const { error } = await supabase.from("agent_memories").delete().eq("id", id);
    if (error) {
      setMemories(prev);
      toast({ title: "Could not delete", description: error.message, variant: "destructive" });
    }
  };

  const startEdit = (m: Memory) => {
    setEditingId(m.id);
    setEditValue(m.content);
  };

  const saveEdit = async () => {
    if (!editingId) return;
    const val = editValue.trim();
    if (!val) return;
    const { error } = await supabase
      .from("agent_memories")
      .update({ content: val })
      .eq("id", editingId);
    if (error) {
      toast({ title: "Could not save", description: error.message, variant: "destructive" });
      return;
    }
    setMemories((prev) => prev.map((m) => (m.id === editingId ? { ...m, content: val } : m)));
    setEditingId(null);
  };

  const counts = useMemo(() => {
    const c: Record<string, number> = { all: memories.length };
    for (const m of memories) c[m.category] = (c[m.category] ?? 0) + 1;
    return c;
  }, [memories]);

  return (
    <main className="min-h-dvh bg-chat-bg text-chat-text">
      <header className="h-14 border-b border-chat-border flex items-center justify-between px-6 sticky top-0 bg-chat-bg/80 backdrop-blur-md z-10">
        <div className="flex items-center gap-3">
          <button
            onClick={() => navigate(-1)}
            aria-label="Go back"
            className="p-1.5 rounded-md hover:bg-chat-border transition-colors"
          >
            <ArrowLeft className="w-4 h-4 text-zinc-400" aria-hidden="true" />
          </button>
          <Brain className="w-4 h-4 text-chat-accent" aria-hidden="true" />
          <span className="text-sm font-semibold tracking-tight">Agent memory</span>
          <span className="text-[10px] px-1.5 py-0.5 bg-chat-border border border-white/10 rounded text-zinc-500 uppercase font-mono">
            {memories.length} entries
          </span>
        </div>
      </header>

      <div className="max-w-4xl mx-auto px-6 py-8 space-y-6">
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight">Memory</h1>
          <p className="text-sm text-zinc-500 leading-relaxed max-w-2xl">
            Durable facts the agent remembers about you across every conversation. Extracted automatically
            after each session — edit or delete anything you don't want injected into future threads.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="relative flex-1 min-w-[240px]">
            <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-zinc-500" aria-hidden="true" />
            <label htmlFor="memory-search" className="sr-only">Search memories</label>
            <input
              id="memory-search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search memories…"
              className="w-full bg-chat-panel border border-chat-border rounded-md pl-9 pr-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-chat-accent/50 focus:border-chat-accent/50"
            />
          </div>
          <div className="flex items-center gap-1">
            {CATEGORIES.map((c) => (
              <button
                key={c}
                onClick={() => setFilter(c)}
                className={cn(
                  "px-2.5 py-1.5 text-[11px] font-mono uppercase tracking-wider rounded-md border transition-colors",
                  filter === c
                    ? "bg-chat-accent/10 border-chat-accent/40 text-chat-accent"
                    : "border-chat-border text-zinc-500 hover:text-zinc-200",
                )}
              >
                {c} {counts[c] != null && <span className="text-zinc-600 ml-1">{counts[c]}</span>}
              </button>
            ))}
          </div>
        </div>

        {loading ? (
          <div className="flex items-center justify-center py-16 text-zinc-600">
            <Loader2 className="w-4 h-4 animate-spin" />
          </div>
        ) : filtered.length === 0 ? (
          <div className="border border-chat-border rounded-xl py-16 text-center text-sm text-zinc-500">
            {memories.length === 0
              ? "No memories yet. Start chatting and the agent will remember durable facts about you."
              : "No memories match your filter."}
          </div>
        ) : (
          <ul className="space-y-2">
            {filtered.map((m) => (
              <li
                key={m.id}
                className="bg-chat-panel border border-chat-border rounded-lg p-4 group hover:border-chat-accent/30 transition-colors"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 mb-2">
                      <span
                        className={cn(
                          "text-[10px] font-mono uppercase tracking-wider px-1.5 py-0.5 rounded",
                          CATEGORY_COLORS[m.category] ?? "text-zinc-400 bg-zinc-800",
                        )}
                      >
                        {m.category}
                      </span>
                      <span className="text-[10px] font-mono text-zinc-600">
                        {new Date(m.created_at).toLocaleDateString()}
                      </span>
                    </div>
                    {editingId === m.id ? (
                      <textarea
                        value={editValue}
                        onChange={(e) => setEditValue(e.target.value)}
                        aria-label="Edit memory content"
                        rows={2}
                        className="w-full bg-black border border-chat-accent/40 rounded-md p-2 text-sm focus:outline-none focus:ring-2 focus:ring-chat-accent/50 resize-y"
                      />
                    ) : (
                      <button
                        onClick={() => startEdit(m)}
                        className="text-left text-[14px] text-zinc-200 leading-relaxed w-full hover:text-white"
                      >
                        {m.content}
                      </button>
                    )}
                  </div>
                  <div className="flex items-center gap-1 shrink-0 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
                    {editingId === m.id ? (
                      <>
                        <button
                          onClick={saveEdit}
                          aria-label="Save memory"
                          className="p-1.5 rounded-md bg-chat-accent text-black hover:opacity-90"
                          title="Save"
                        >
                          <Save className="w-3.5 h-3.5" aria-hidden="true" />
                        </button>
                        <button
                          onClick={() => setEditingId(null)}
                          className="px-2 py-1 text-[10px] font-mono uppercase text-zinc-500 hover:text-white"
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        onClick={() => remove(m.id)}
                        aria-label={`Delete memory: ${m.content.slice(0, 40)}`}
                        className="p-1.5 rounded-md text-zinc-500 hover:text-red-400 hover:bg-red-500/10"
                        title="Delete"
                      >
                        <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                      </button>
                    )}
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
