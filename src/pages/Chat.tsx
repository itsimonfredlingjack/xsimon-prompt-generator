import { useEffect, useMemo, useRef, useState } from "react";
import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport, type UIMessage } from "ai";
import { useNavigate, useParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ArrowUp, Plus, Paperclip, Settings, Share2, Square, Loader2, Wrench, ChevronDown, ChevronRight, Library, Mic, X, ShieldAlert, Brain, FolderOpen, Network, LayoutDashboard } from "lucide-react";
import { functionsUrl } from "@/lib/functions";
import { supabase } from "@/integrations/supabase/client";
import { useAuth } from "@/contexts/AuthContext";
import { useToast } from "@/hooks/use-toast";
import { cn } from "@/lib/utils";
import { LibraryDialog } from "@/components/library/LibraryDialog";
import { useVoiceInput, isMediaRecorderSupported } from "@/hooks/use-voice-input";
import { useCommandPalette } from "@/contexts/CommandPaletteContext";
import { ToolActivityBar } from "@/components/chat/ToolActivityBar";
import { getToolIcon, shortToolName, previewInput } from "@/components/chat/tool-icons";
import { DangerApprovalCard, isApprovalPayload } from "@/components/chat/DangerApprovalCard";
import { PlanApprovalCard, isPlanPayload } from "@/components/chat/PlanApprovalCard";
import { SubAgentCard, isSubAgentResult } from "@/components/chat/SubAgentCard";

type Thread = { id: string; title: string; updated_at: string };

const STARTERS = [
  "Refactor the auth middleware to support multi-tenant tokens",
  "Search my Obsidian vault for notes about Gemma toolbelt",
  "Plan a recoverable migration for the chat schema",
];

function formatGroup(date: string) {
  const d = new Date(date);
  const now = new Date();
  const diff = (now.getTime() - d.getTime()) / 86400000;
  if (diff < 1 && d.getDate() === now.getDate()) return "Today";
  if (diff < 2) return "Yesterday";
  if (diff < 7) return "Last 7 days";
  if (diff < 30) return "Last 30 days";
  return "Older";
}

function formatElapsed(ms: number) {
  const s = Math.floor(ms / 1000);
  const m = Math.floor(s / 60);
  return `${m}:${String(s % 60).padStart(2, "0")}`;
}

export default function Chat() {
  const { threadId } = useParams<{ threadId: string }>();
  const navigate = useNavigate();
  const { user, signOut, profile } = useAuth();
  const { toast } = useToast();

  const [threads, setThreads] = useState<Thread[]>([]);
  const [initialMessages, setInitialMessages] = useState<UIMessage[] | null>(null);
  const [loadingThread, setLoadingThread] = useState(true);
  const [accessToken, setAccessToken] = useState<string | null>(null);
  const [libraryOpen, setLibraryOpen] = useState(false);

  // Get access token for edge function auth
  useEffect(() => {
    supabase.auth.getSession().then(({ data: { session } }) => {
      setAccessToken(session?.access_token ?? null);
    });
    const { data: { subscription } } = supabase.auth.onAuthStateChange((_e, s) => {
      setAccessToken(s?.access_token ?? null);
    });
    return () => subscription.unsubscribe();
  }, []);

  // Load thread list
  const loadThreads = async () => {
    const { data } = await supabase
      .from("chat_threads")
      .select("id,title,updated_at")
      .order("updated_at", { ascending: false });
    setThreads(data ?? []);
  };
  useEffect(() => {
    if (user) loadThreads();
  }, [user]);

  // Load messages for current thread
  useEffect(() => {
    if (!threadId || !user) return;
    setLoadingThread(true);
    setInitialMessages(null);
    (async () => {
      const { data } = await supabase
        .from("chat_messages")
        .select("id, role, parts, created_at")
        .eq("thread_id", threadId)
        .order("created_at", { ascending: true });
      const msgs: UIMessage[] = (data ?? []).map((row: any) => ({
        id: row.id,
        role: row.role,
        parts: row.parts ?? [],
      }));
      setInitialMessages(msgs);
      setLoadingThread(false);
    })();
  }, [threadId, user]);

  const transport = useMemo(() => {
    return new DefaultChatTransport({
      api: functionsUrl("chat"),
      headers: () => ({
        Authorization: `Bearer ${accessToken ?? ""}`,
        apikey: import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
      }),
      body: { threadId },
    });
  }, [accessToken, threadId]);

  const { messages, sendMessage, status, stop, error } = useChat({
    id: threadId,
    messages: initialMessages ?? [],
    transport,
    onError: (e) => {
      toast({ title: "Chat error", description: e.message, variant: "destructive" });
    },
    onFinish: () => loadThreads(),
  });

  const [input, setInput] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  const insertTranscript = (text: string) => {
    const ta = textareaRef.current;
    if (!ta) {
      setInput((prev) => (prev ? `${prev} ${text}` : text));
      return;
    }
    const start = ta.selectionStart ?? input.length;
    const end = ta.selectionEnd ?? input.length;
    const before = input.slice(0, start);
    const after = input.slice(end);
    const sep = before && !before.endsWith(" ") && !before.endsWith("\n") ? " " : "";
    const next = `${before}${sep}${text}${after}`;
    setInput(next);
    requestAnimationFrame(() => {
      const pos = (before + sep + text).length;
      ta.focus();
      ta.setSelectionRange(pos, pos);
    });
  };

  const voice = useVoiceInput({
    onTranscript: insertTranscript,
    onError: (msg) => toast({ title: "Voice input", description: msg, variant: "destructive" }),
    getAuthHeaders: () => ({
      Authorization: `Bearer ${accessToken ?? ""}`,
      apikey: import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
    }),
  });

  // Esc cancels recording
  useEffect(() => {
    if (voice.state !== "recording") return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        voice.cancel();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [voice.state, voice]);


  // Focus textarea on relevant events
  useEffect(() => {
    if (status === "ready") textareaRef.current?.focus();
  }, [status, threadId]);

  // Auto-scroll to bottom
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, status]);

  const handleNewThread = async () => {
    if (!user) return;
    const { data, error } = await supabase
      .from("chat_threads")
      .insert({ user_id: user.id, title: "New chat" })
      .select("id")
      .single();
    if (error || !data) {
      toast({ title: "Could not create thread", variant: "destructive" });
      return;
    }
    await loadThreads();
    navigate(`/c/${data.id}`);
  };

  // Register command palette handlers
  const { registerHandlers, open: paletteOpen, setOpen: setPaletteOpen } = useCommandPalette();
  useEffect(() => {
    return registerHandlers({
      onNewChat: handleNewThread,
      onOpenLibrary: () => setLibraryOpen(true),
      onFocusComposer: () => textareaRef.current?.focus(),
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  // Slash shortcut: focus composer when not typing; open palette when composer empty
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "/") return;
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      const inField = tag === "INPUT" || tag === "TEXTAREA" || target?.isContentEditable;
      if (!inField) {
        e.preventDefault();
        textareaRef.current?.focus();
        return;
      }
      if (target === textareaRef.current && input.length === 0 && !paletteOpen) {
        e.preventDefault();
        setPaletteOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [input, paletteOpen, setPaletteOpen]);

  const handleSubmit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const text = input.trim();
    if (!text || !threadId) return;
    if (status === "submitted" || status === "streaming") return;
    setInput("");
    await sendMessage({ text });
  };

  const isLoading = status === "submitted" || status === "streaming";

  // Group threads by recency
  const grouped = useMemo(() => {
    const map = new Map<string, Thread[]>();
    for (const t of threads) {
      const k = formatGroup(t.updated_at);
      if (!map.has(k)) map.set(k, []);
      map.get(k)!.push(t);
    }
    return Array.from(map.entries());
  }, [threads]);

  const currentThread = threads.find((t) => t.id === threadId);
  const initials = profile?.full_name?.split(" ").map((n) => n[0]).join("").slice(0, 2).toUpperCase() || "U";

  return (
    <div className="flex h-dvh w-full bg-chat-bg text-chat-text overflow-hidden">
      {/* Sidebar */}
      <aside className="w-72 bg-chat-panel border-r border-chat-border flex flex-col">
        <div className="p-4 border-b border-chat-border flex items-center justify-between">
          <div className="flex items-center gap-2">
            <div className="w-6 h-6 bg-chat-accent rounded-sm flex items-center justify-center">
              <span className="text-[10px] font-bold text-black">XS</span>
            </div>
            <span className="text-sm font-semibold tracking-tight">xsimon Agent</span>
          </div>
          <button
            onClick={handleNewThread}
            className="p-1.5 hover:bg-chat-border rounded-md transition-colors"
            aria-label="New chat"
            title="New chat"
          >
            <Plus className="w-4 h-4 text-zinc-500" aria-hidden="true" />
          </button>
        </div>

        <nav className="flex-1 overflow-y-auto p-2 space-y-3">
          {grouped.length === 0 ? (
            <div className="px-3 py-6 text-xs text-zinc-600 text-center">
              No conversations yet. Start a new chat.
            </div>
          ) : (
            grouped.map(([label, items]) => (
              <div key={label}>
                <div className="px-3 py-2 text-[11px] font-semibold text-zinc-500 uppercase tracking-wider">
                  {label}
                </div>
                {items.map((t) => (
                  <button
                    key={t.id}
                    onClick={() => navigate(`/c/${t.id}`)}
                    className={cn(
                      "w-full text-left flex items-center gap-3 px-3 py-2 text-sm rounded-lg transition-all",
                      t.id === threadId
                        ? "bg-chat-border border border-white/5 text-white"
                        : "text-zinc-400 hover:bg-chat-border hover:text-white",
                    )}
                  >
                    <Wrench className={cn("w-3.5 h-3.5 shrink-0", t.id === threadId ? "text-chat-accent" : "text-zinc-600")} />
                    <span className="truncate">{t.title || "Untitled"}</span>
                  </button>
                ))}
              </div>
            ))
          )}
        </nav>

        <div className="p-4 border-t border-chat-border space-y-3">
          <button
            onClick={() => setLibraryOpen(true)}
            className="w-full flex items-center gap-2 px-3 py-2 text-xs text-zinc-300 hover:text-white bg-chat-border/40 hover:bg-chat-border border border-chat-border rounded-md transition-colors"
          >
            <Library className="w-3.5 h-3.5 text-chat-accent" />
            <span className="flex-1 text-left">Library</span>
            <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Skills · MCP</span>
          </button>
          <button
            onClick={() => navigate("/memory")}
            className="w-full flex items-center gap-2 px-3 py-2 text-xs text-zinc-300 hover:text-white bg-chat-border/40 hover:bg-chat-border border border-chat-border rounded-md transition-colors"
          >
            <Brain className="w-3.5 h-3.5 text-chat-accent" />
            <span className="flex-1 text-left">Memory</span>
            <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Agent</span>
          </button>
          <button
            onClick={() => navigate("/watchers")}
            className="w-full flex items-center gap-2 px-3 py-2 text-xs text-zinc-300 hover:text-white bg-chat-border/40 hover:bg-chat-border border border-chat-border rounded-md transition-colors"
          >
            <FolderOpen className="w-3.5 h-3.5 text-chat-accent" />
            <span className="flex-1 text-left">Watchers</span>
            <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Storage</span>
          </button>
          <button
            onClick={() => navigate("/apis")}
            className="w-full flex items-center gap-2 px-3 py-2 text-xs text-zinc-300 hover:text-white bg-chat-border/40 hover:bg-chat-border border border-chat-border rounded-md transition-colors"
          >
            <Network className="w-3.5 h-3.5 text-chat-accent" />
            <span className="flex-1 text-left">APIs</span>
            <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Custom</span>
          </button>
          <button
            onClick={() => navigate("/audit")}
            className="w-full flex items-center gap-2 px-3 py-2 text-xs text-zinc-300 hover:text-white bg-chat-border/40 hover:bg-chat-border border border-chat-border rounded-md transition-colors"
          >
            <ShieldAlert className="w-3.5 h-3.5 text-chat-accent" />
            <span className="flex-1 text-left">Audit log</span>
            <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">T&amp;S</span>
          </button>
          <button
            onClick={() => navigate("/dashboard")}
            className="w-full flex items-center gap-2 px-3 py-2 text-xs text-zinc-300 hover:text-white bg-chat-border/40 hover:bg-chat-border border border-chat-border rounded-md transition-colors"
          >
            <LayoutDashboard className="w-3.5 h-3.5 text-chat-accent" />
            <span className="flex-1 text-left">Dashboard</span>
            <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Triage</span>
          </button>
          <button
            onClick={() => navigate("/settings")}
            className="w-full flex items-center gap-2 px-3 py-2 text-xs text-zinc-300 hover:text-white bg-chat-border/40 hover:bg-chat-border border border-chat-border rounded-md transition-colors"
          >
            <Settings className="w-3.5 h-3.5 text-chat-accent" />
            <span className="flex-1 text-left">Settings</span>
            <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Triage</span>
          </button>
          <button
            onClick={() => signOut()}
            aria-label="Sign out"
            className="w-full flex items-center gap-2 px-2 py-1.5 text-xs text-zinc-500 hover:text-white hover:bg-chat-border rounded-md transition-colors"
          >
            <div aria-hidden="true" className="w-5 h-5 rounded-full bg-chat-border flex items-center justify-center text-[9px] font-mono">
              {initials}
            </div>
            <span className="truncate flex-1 text-left">{profile?.full_name || user?.email}</span>
            <span className="text-[10px] uppercase tracking-wider">Sign out</span>
          </button>
        </div>
      </aside>

      {/* Main */}
      <main className="flex-1 flex flex-col relative min-w-0">
        <header className="h-14 border-b border-chat-border flex items-center justify-between px-6 bg-chat-bg/80 backdrop-blur-md sticky top-0 z-10">
          <div className="flex items-center gap-3 min-w-0">
            <span className="text-sm font-medium truncate">{currentThread?.title || "New chat"}</span>
            <span className="text-[10px] px-1.5 py-0.5 bg-chat-border border border-white/10 rounded text-zinc-500 uppercase font-mono shrink-0">
              {import.meta.env.VITE_LM_STUDIO_MODEL || "LM Studio"}
            </span>
          </div>
          <div className="flex items-center gap-4 shrink-0">
            <button
              type="button"
              onClick={() => {
                const url = `${window.location.origin}/c/${threadId}`;
                void navigator.clipboard.writeText(url);
                toast({ title: "Link copied", description: url });
              }}
              className="text-xs text-zinc-400 hover:text-white transition-colors inline-flex items-center gap-1.5"
            >
              <Share2 className="w-3.5 h-3.5" /> Share
            </button>
            <div className="h-4 w-px bg-zinc-800" />
            <button
              type="button"
              onClick={() => navigate("/settings")}
              className="text-xs text-zinc-400 hover:text-white inline-flex items-center gap-1.5"
            >
              <Settings className="w-3.5 h-3.5" /> Settings
            </button>
          </div>
        </header>

        <div ref={scrollRef} className="flex-1 overflow-y-auto px-6 py-8">
          <div className="max-w-3xl mx-auto space-y-8">
            {loadingThread ? (
              <div className="flex items-center justify-center py-20 text-zinc-600">
                <Loader2 className="w-4 h-4 animate-spin" />
              </div>
            ) : messages.length === 0 ? (
              <EmptyState onPick={(p) => { setInput(p); textareaRef.current?.focus(); }} />
            ) : (
              messages.map((m) => (
                <Message
                  key={m.id}
                  message={m}
                  onApprovalResolved={(decision) => {
                    sendMessage({
                      text: decision === "approved"
                        ? "approved — retry the previous tool call"
                        : "denied — do not retry; choose another approach",
                    });
                  }}
                  onPlanResolved={(decision) => {
                    sendMessage({
                      text: decision === "approved"
                        ? "plan approved — proceed with the steps"
                        : "plan rejected — stop and wait for new instructions",
                    });
                  }}
                />
              ))
            )}
            {status === "submitted" && (
              <div className="flex gap-4">
                <div className="w-8 h-8 rounded-full bg-chat-accent/10 border border-chat-accent/20 shrink-0 flex items-center justify-center">
                  <div className="w-3 h-3 bg-chat-accent rounded-full animate-pulse" />
                </div>
                <div className="pt-2 text-sm text-zinc-500 font-mono">Thinking…</div>
              </div>
            )}
          </div>
        </div>

        <div className="px-6 pt-2 w-full">
          <ToolActivityBar messages={messages} status={status} />
        </div>
        <div className="px-6 pb-6 w-full">
          <form onSubmit={handleSubmit} className="max-w-3xl mx-auto">
            <div className="relative flex items-center group">
              <div className="absolute left-3 flex items-center gap-1 z-10">
                <button type="button" aria-label="Attach file" className="p-1.5 rounded-lg text-zinc-500 hover:bg-chat-border transition-colors" title="Attach file">
                  <Paperclip className="w-4 h-4" aria-hidden="true" />
                </button>
                {isMediaRecorderSupported && import.meta.env.VITE_VOICE_ENABLED === "true" && (
                  voice.state === "recording" ? (
                    <button
                      type="button"
                      onClick={voice.cancel}
                      aria-label="Cancel recording"
                      className="p-1.5 rounded-lg text-red-400 hover:bg-red-500/10 transition-colors"
                      title="Cancel recording (Esc)"
                    >
                      <X className="w-4 h-4" aria-hidden="true" />
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={voice.start}
                      disabled={isLoading || voice.state === "transcribing"}
                      aria-label={voice.state === "transcribing" ? "Transcribing voice input" : "Start voice input"}
                      className="p-1.5 rounded-lg text-zinc-500 hover:bg-chat-border hover:text-white transition-colors disabled:opacity-40"
                      title="Voice input"
                    >
                      {voice.state === "transcribing" ? (
                        <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
                      ) : (
                        <Mic className="w-4 h-4" aria-hidden="true" />
                      )}
                    </button>
                  )
                )}
              </div>
              {voice.state === "recording" && (
                <div className="absolute left-20 flex items-center gap-2 pointer-events-none z-10">
                  <span className="w-2 h-2 bg-red-500 rounded-full animate-pulse" />
                  <span className="text-xs font-mono text-red-400 tabular-nums">
                    {formatElapsed(voice.elapsedMs)}
                  </span>
                  <span className="text-[10px] font-mono text-zinc-600 uppercase tracking-wider hidden sm:inline">
                    Recording · Esc to cancel
                  </span>
                </div>
              )}
              <textarea
                ref={textareaRef}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    handleSubmit();
                  }
                }}
                placeholder={voice.state === "recording" ? "" : "Ask xsimon to build, fix, or search…"}
                rows={1}
                disabled={voice.state === "recording"}
                className="w-full bg-chat-panel border border-chat-border rounded-2xl py-4 pl-20 pr-14 focus:outline-none focus:border-chat-accent/50 focus:ring-1 focus:ring-chat-accent/20 transition-all resize-none text-[15px] leading-relaxed max-h-48 disabled:opacity-80"
              />
              <div className="absolute right-3">
                {isLoading ? (
                  <button
                    type="button"
                    onClick={stop}
                    aria-label="Stop generation"
                    className="p-2 bg-chat-border hover:bg-zinc-800 text-zinc-200 rounded-xl transition-all"
                  >
                    <Square className="w-4 h-4" aria-hidden="true" />
                  </button>
                ) : (
                  <button
                    type="submit"
                    disabled={!input.trim() || !threadId}
                    aria-label="Send message"
                    className="p-2 bg-chat-accent hover:bg-[#ff7a55] text-black rounded-xl shadow-lg shadow-chat-accent/10 transition-all disabled:opacity-40 disabled:cursor-not-allowed"
                  >
                    <ArrowUp className="w-4 h-4" strokeWidth={2.5} aria-hidden="true" />
                  </button>
                )}
              </div>
            </div>
            <div className="flex justify-center mt-3 gap-6">
              <div className="flex items-center gap-1.5 text-[10px] font-mono text-zinc-600 uppercase tracking-wider">
                <span className="w-1 h-1 bg-green-500/60 rounded-full" />
                Local LLM Active
              </div>
              <div className="flex items-center gap-1.5 text-[10px] font-mono text-zinc-600 uppercase tracking-wider">
                ⏎ to send · ⇧⏎ for newline
              </div>
            </div>
          </form>
        </div>
      </main>
      <LibraryDialog open={libraryOpen} onOpenChange={setLibraryOpen} />
    </div>
  );
}

function EmptyState({ onPick }: { onPick: (p: string) => void }) {
  return (
    <div className="flex flex-col items-center justify-center py-20 text-center">
      <div className="w-12 h-12 bg-chat-accent rounded-md flex items-center justify-center mb-5">
        <span className="text-base font-bold text-black">XS</span>
      </div>
      <h1 className="text-2xl font-semibold tracking-tight mb-2">xsimon Agent</h1>
      <p className="text-sm text-zinc-500 max-w-md mb-10 leading-relaxed">
        Local code-first AI agent on LM Studio (Gemma 4 12B) with a 36-tool MCP server. Precise, recoverable,
        and built for long-running tasks.
      </p>
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 w-full max-w-2xl">
        {STARTERS.map((s) => (
          <button
            key={s}
            onClick={() => onPick(s)}
            className="text-left p-3 text-xs leading-relaxed bg-chat-panel border border-chat-border rounded-lg hover:border-chat-accent/30 hover:bg-chat-border transition-all text-zinc-400 hover:text-white"
          >
            {s}
          </button>
        ))}
      </div>
    </div>
  );
}

function Message({ message, onApprovalResolved, onPlanResolved }: { message: UIMessage; onApprovalResolved?: (decision: "approved" | "denied") => void; onPlanResolved?: (decision: "approved" | "rejected") => void }) {
  const isUser = message.role === "user";
  return (
    <div className="flex gap-4 group">
      <div
        className={cn(
          "w-8 h-8 rounded-full shrink-0 flex items-center justify-center",
          isUser
            ? "bg-chat-border text-xs font-mono text-zinc-500"
            : "bg-chat-accent/10 border border-chat-accent/20",
        )}
      >
        {isUser ? "U" : <div className="w-3 h-3 bg-chat-accent rounded-full" />}
      </div>
      <div className="flex-1 pt-1.5 space-y-3 min-w-0">
        {message.parts.map((part: any, i: number) => {
          if (part.type === "text") {
            return (
              <div key={i} className="prose-chat text-[15px] text-chat-text">
                <ReactMarkdown
                  remarkPlugins={[remarkGfm]}
                  components={{
                    code({ inline, className, children }: any) {
                      const match = /language-(\w+)/.exec(className || "");
                      const lang = match?.[1];
                      if (inline) return <code>{children}</code>;
                      return <CodeBlock language={lang}>{String(children).replace(/\n$/, "")}</CodeBlock>;
                    },
                  }}
                >
                  {part.text}
                </ReactMarkdown>
              </div>
            );
          }
          if (typeof part.type === "string" && part.type.startsWith("tool-")) {
            return <ToolCard key={i} part={part} onApprovalResolved={onApprovalResolved} onPlanResolved={onPlanResolved} />;
          }
          if (part.type === "reasoning") {
            return (
              <div key={i} className="text-xs text-zinc-600 italic border-l-2 border-chat-border pl-3">
                {part.text}
              </div>
            );
          }
          return null;
        })}
        {!isUser && <ToolSummaryChip message={message} />}
      </div>
    </div>
  );
}

function CodeBlock({ language, children }: { language?: string; children: string }) {
  const isDiff = language === "diff";
  if (isDiff) {
    const lines = children.split("\n");
    return (
      <div className="rounded-xl border border-chat-border bg-chat-panel font-mono text-[13px] overflow-hidden my-3">
        <div className="px-4 py-2 border-b border-chat-border bg-chat-border/30 text-zinc-500 text-xs uppercase tracking-wider flex justify-between">
          <span>Diff</span>
          <span className="text-zinc-600">{lines.length} lines</span>
        </div>
        <div className="overflow-x-auto">
          {lines.map((l, i) => {
            const add = l.startsWith("+") && !l.startsWith("+++");
            const del = l.startsWith("-") && !l.startsWith("---");
            const hunk = l.startsWith("@@");
            return (
              <div
                key={i}
                className={cn(
                  "px-4 py-0.5 whitespace-pre",
                  add && "bg-green-500/10 text-green-400",
                  del && "bg-red-500/10 text-red-400",
                  hunk && "text-zinc-500 bg-zinc-900/20",
                  !add && !del && !hunk && "text-zinc-400",
                )}
              >
                {l || " "}
              </div>
            );
          })}
        </div>
      </div>
    );
  }
  return (
    <div className="rounded-xl border border-chat-border bg-chat-panel font-mono text-[13px] overflow-hidden my-3">
      <div className="px-4 py-2 border-b border-chat-border bg-chat-border/30 text-zinc-500 text-[11px] uppercase tracking-wider flex justify-between font-mono">
        <span>{language || "code"}</span>
      </div>
      <pre className="p-4 overflow-x-auto text-zinc-200"><code>{children}</code></pre>
    </div>
  );
}

function ToolCard({ part, onApprovalResolved, onPlanResolved }: { part: any; onApprovalResolved?: (d: "approved" | "denied") => void; onPlanResolved?: (d: "approved" | "rejected") => void }) {
  // Render plan-approval card when output is plan sentinel.
  if (isPlanPayload(part.output)) {
    return (
      <PlanApprovalCard
        payload={part.output}
        onResolved={(d) => onPlanResolved?.(d)}
      />
    );
  }
  // Render sub-agent card when output is sub-agent result, OR while the tool call is in-flight.
  if (part.type === "tool-spawn_subagent" || isSubAgentResult(part.output)) {
    return <SubAgentCard part={part} />;
  }
  // Render danger-approval card when the tool result is a sentinel.
  if (isApprovalPayload(part.output)) {
    return (
      <DangerApprovalCard
        payload={part.output}
        onResolved={(d) => onApprovalResolved?.(d)}
      />
    );
  }
  const [open, setOpen] = useState(false);
  const name = shortToolName(part.type || "");
  const state: string = part.state || "input-streaming";
  const isRunning = state === "input-streaming" || state === "input-available";
  const isDone = state === "output-available";
  const isError = state === "output-error";

  // Track start + end timestamps locally for elapsed display.
  const startRef = useRef<number>(Date.now());
  const endRef = useRef<number | null>(null);
  const [, force] = useState(0);

  useEffect(() => {
    if ((isDone || isError) && endRef.current == null) {
      endRef.current = Date.now();
      force((n) => n + 1);
    }
  }, [isDone, isError]);

  // Tick while running.
  useEffect(() => {
    if (!isRunning) return;
    const t = setInterval(() => force((n) => n + 1), 200);
    return () => clearInterval(t);
  }, [isRunning]);

  const elapsedMs = (endRef.current ?? Date.now()) - startRef.current;
  const elapsedLabel = elapsedMs < 1000 ? `${elapsedMs}ms` : `${(elapsedMs / 1000).toFixed(1)}s`;

  const Icon = getToolIcon(name);
  const argPreview = previewInput(part.input);

  return (
    <div className="bg-chat-panel border border-chat-border rounded-xl overflow-hidden">
      <button
        onClick={() => setOpen((o) => !o)}
        className="w-full px-4 py-2 bg-chat-border/50 flex items-center justify-between border-b border-chat-border hover:bg-chat-border/80 transition-colors gap-3"
      >
        <div className="flex items-center gap-2 min-w-0">
          {open ? <ChevronDown className="w-3 h-3 text-zinc-500 shrink-0" /> : <ChevronRight className="w-3 h-3 text-zinc-500 shrink-0" />}
          <Icon className={cn("w-3.5 h-3.5 shrink-0", isError ? "text-red-400" : "text-chat-accent")} />
          <span className="text-[11px] font-mono font-bold tracking-tight text-zinc-300 shrink-0">
            MCP: {name}
          </span>
          {isRunning && argPreview && (
            <span className="text-[11px] font-mono text-zinc-600 truncate min-w-0">
              {argPreview}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {isRunning && (
            <>
              <Loader2 className="w-3 h-3 text-chat-accent animate-spin" />
              <span className="text-[10px] font-mono uppercase text-chat-accent">Running</span>
            </>
          )}
          {isDone && (
            <span className="text-[10px] font-mono uppercase text-green-400">Done</span>
          )}
          {isError && (
            <span className="text-[10px] font-mono uppercase text-red-400">Failed</span>
          )}
          <span className="text-[10px] font-mono text-zinc-500 tabular-nums">{elapsedLabel}</span>
        </div>
      </button>
      {open && (
        <div className="p-3 bg-black font-mono text-[12px] text-zinc-400 overflow-x-auto space-y-2">
          {part.input && (
            <div>
              <div className="text-[10px] uppercase tracking-wider text-zinc-600 mb-1 flex items-center gap-2">
                Input
                {isRunning && (
                  <span className="text-chat-accent animate-pulse">streaming…</span>
                )}
              </div>
              <pre className={cn("whitespace-pre-wrap break-all", isRunning && "opacity-70")}><span className="text-chat-accent">$</span> {JSON.stringify(part.input, null, 2)}</pre>
            </div>
          )}
          {part.output !== undefined && (
            <div>
              <div className="text-[10px] uppercase tracking-wider text-zinc-600 mb-1">Output</div>
              <pre className="whitespace-pre-wrap break-all text-zinc-300">{JSON.stringify(part.output, null, 2)}</pre>
            </div>
          )}
          {part.errorText && (
            <div className="text-red-400">{part.errorText}</div>
          )}
        </div>
      )}
    </div>
  );
}

function ToolSummaryChip({ message }: { message: UIMessage }) {
  const tools = (message.parts || []).filter(
    (p: any) => typeof p.type === "string" && p.type.startsWith("tool-"),
  );
  if (tools.length === 0) return null;
  const counts = new Map<string, number>();
  for (const p of tools as any[]) {
    const n = shortToolName(p.type);
    counts.set(n, (counts.get(n) ?? 0) + 1);
  }
  const parts = Array.from(counts.entries()).map(([n, c]) => (c > 1 ? `${n} ×${c}` : n));
  const label = `${tools.length} tool${tools.length === 1 ? "" : "s"} · ${parts.join(", ")}`;
  return (
    <div className="inline-flex items-center gap-2 mt-2 px-2.5 py-1 bg-chat-border/40 border border-chat-border rounded-md text-[10px] font-mono uppercase tracking-wider text-zinc-500">
      <span className="w-1 h-1 bg-chat-accent rounded-full" />
      {label}
    </div>
  );
}

