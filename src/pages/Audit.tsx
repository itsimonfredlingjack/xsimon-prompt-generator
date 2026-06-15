import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { supabase } from "@/integrations/supabase/client";
import { useAuth } from "@/contexts/AuthContext";
import { ShieldAlert, ArrowLeft, Search, ChevronDown, ChevronRight, ExternalLink } from "lucide-react";
import { cn } from "@/lib/utils";
import { getToolIcon, shortToolName } from "@/components/chat/tool-icons";

type AuditRow = {
  id: string;
  thread_id: string;
  tool_name: string;
  tool_call_id: string;
  input: any;
  output: any;
  severity: "high" | "medium";
  reason: string;
  status: "pending" | "approved" | "denied" | "completed" | "failed";
  duration_ms: number | null;
  created_at: string;
};

const SEVERITIES = ["high", "medium"] as const;
const STATUSES = ["pending", "approved", "denied", "completed", "failed"] as const;

export default function Audit() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [threadTitles, setThreadTitles] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [sevFilter, setSevFilter] = useState<Set<string>>(new Set(SEVERITIES));
  const [statusFilter, setStatusFilter] = useState<Set<string>>(new Set(STATUSES));
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (!user) return;
    (async () => {
      setLoading(true);
      const { data } = await supabase
        .from("tool_audit_log")
        .select("id,thread_id,tool_name,tool_call_id,input,output,severity,reason,status,duration_ms,created_at")
        .order("created_at", { ascending: false })
        .limit(500);
      const list = (data ?? []) as AuditRow[];
      setRows(list);
      const threadIds = Array.from(new Set(list.map((r) => r.thread_id)));
      if (threadIds.length) {
        const { data: ts } = await supabase
          .from("chat_threads")
          .select("id,title")
          .in("id", threadIds);
        const map: Record<string, string> = {};
        (ts ?? []).forEach((t: any) => { map[t.id] = t.title || "Untitled"; });
        setThreadTitles(map);
      }
      setLoading(false);
    })();
  }, [user]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return rows.filter((r) => {
      if (!sevFilter.has(r.severity)) return false;
      if (!statusFilter.has(r.status)) return false;
      if (!q) return true;
      const hay = `${r.tool_name} ${r.reason} ${JSON.stringify(r.input ?? {})} ${JSON.stringify(r.output ?? {})}`.toLowerCase();
      return hay.includes(q);
    });
  }, [rows, search, sevFilter, statusFilter]);

  const toggleFilter = (set: Set<string>, val: string, fn: (s: Set<string>) => void) => {
    const next = new Set(set);
    if (next.has(val)) next.delete(val); else next.add(val);
    fn(next);
  };

  return (
    <main className="min-h-dvh bg-chat-bg text-chat-text">
      <header className="h-14 border-b border-chat-border flex items-center justify-between px-6 sticky top-0 bg-chat-bg/80 backdrop-blur-md z-10">
        <div className="flex items-center gap-3">
          <button onClick={() => navigate(-1)} aria-label="Go back" className="p-1.5 hover:bg-chat-border rounded-md text-zinc-400">
            <ArrowLeft className="w-4 h-4" aria-hidden="true" />
          </button>
          <ShieldAlert className="w-4 h-4 text-chat-accent" aria-hidden="true" />
          <h1 className="text-sm font-semibold tracking-tight">Audit log</h1>
          <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">
            Dangerous & confirmed tool calls
          </span>
        </div>
        <div className="text-[11px] font-mono text-zinc-500">{filtered.length} / {rows.length}</div>
      </header>

      <div className="max-w-6xl mx-auto px-6 py-6">
        <div className="flex flex-wrap items-center gap-3 mb-4">
          <div className="relative flex-1 min-w-[220px]">
            <Search className="w-3.5 h-3.5 text-zinc-600 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search tool, reason, input/output…"
              className="w-full bg-chat-panel border border-chat-border rounded-md pl-9 pr-3 py-2 text-sm focus:outline-none focus:border-chat-accent/50"
            />
          </div>
          <FilterGroup label="Severity" values={SEVERITIES} selected={sevFilter} onToggle={(v) => toggleFilter(sevFilter, v, setSevFilter)} />
          <FilterGroup label="Status" values={STATUSES} selected={statusFilter} onToggle={(v) => toggleFilter(statusFilter, v, setStatusFilter)} />
        </div>

        <div className="bg-chat-panel border border-chat-border rounded-lg overflow-hidden">
          <div className="grid grid-cols-[180px_1fr_140px_100px_110px_70px_24px] gap-3 px-4 py-2 border-b border-chat-border text-[10px] font-mono uppercase tracking-wider text-zinc-500 bg-chat-border/30">
            <div>Timestamp</div><div>Tool · Reason</div><div>Thread</div><div>Severity</div><div>Status</div><div>Duration</div><div></div>
          </div>
          {loading ? (
            <div className="py-12 text-center text-zinc-600 text-sm">Loading…</div>
          ) : filtered.length === 0 ? (
            <div className="py-12 text-center text-zinc-600 text-sm">No matching audit entries.</div>
          ) : filtered.map((r) => {
            const Icon = getToolIcon(shortToolName(r.tool_name));
            const isOpen = expanded[r.id];
            return (
              <div key={r.id} className="border-b border-chat-border/50 last:border-0">
                <button
                  onClick={() => setExpanded((m) => ({ ...m, [r.id]: !m[r.id] }))}
                  className="w-full grid grid-cols-[180px_1fr_140px_100px_110px_70px_24px] gap-3 px-4 py-2 items-center text-left hover:bg-chat-border/30 transition-colors"
                >
                  <div className="text-[11px] font-mono text-zinc-500 tabular-nums">
                    {new Date(r.created_at).toLocaleString()}
                  </div>
                  <div className="flex items-center gap-2 min-w-0">
                    <Icon className="w-3.5 h-3.5 text-chat-accent shrink-0" />
                    <span className="text-[12px] font-mono font-bold text-zinc-200 shrink-0">{shortToolName(r.tool_name)}</span>
                    <span className="text-[12px] text-zinc-500 truncate">— {r.reason}</span>
                  </div>
                  <div className="text-[11px] text-zinc-500 truncate">{threadTitles[r.thread_id] ?? "—"}</div>
                  <SeverityPill severity={r.severity} />
                  <StatusPill status={r.status} />
                  <div className="text-[11px] font-mono text-zinc-500 tabular-nums">
                    {r.duration_ms != null ? `${r.duration_ms}ms` : "—"}
                  </div>
                  {isOpen ? <ChevronDown className="w-3.5 h-3.5 text-zinc-600" /> : <ChevronRight className="w-3.5 h-3.5 text-zinc-600" />}
                </button>
                {isOpen && (
                  <div className="bg-black px-4 py-3 font-mono text-[12px] text-zinc-400 space-y-3 border-t border-chat-border/50">
                    <Link
                      to={`/c/${r.thread_id}`}
                      className="inline-flex items-center gap-1 text-chat-accent hover:underline text-[11px] uppercase tracking-wider"
                    >
                      Open thread <ExternalLink className="w-3 h-3" />
                    </Link>
                    <div>
                      <div className="text-[10px] uppercase tracking-wider text-zinc-600 mb-1">Input</div>
                      <pre className="whitespace-pre-wrap break-all text-zinc-300">{JSON.stringify(r.input, null, 2)}</pre>
                    </div>
                    {r.output != null && (
                      <div>
                        <div className="text-[10px] uppercase tracking-wider text-zinc-600 mb-1">Output</div>
                        <pre className="whitespace-pre-wrap break-all text-zinc-300">{JSON.stringify(r.output, null, 2)}</pre>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </main>
  );
}

function FilterGroup({
  label, values, selected, onToggle,
}: {
  label: string; values: readonly string[]; selected: Set<string>; onToggle: (v: string) => void;
}) {
  return (
    <div className="flex items-center gap-1.5">
      <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-600">{label}</span>
      {values.map((v) => (
        <button
          key={v}
          onClick={() => onToggle(v)}
          className={cn(
            "px-2 py-1 text-[10px] font-mono uppercase tracking-wider rounded border transition-colors",
            selected.has(v)
              ? "bg-chat-border text-white border-chat-border"
              : "bg-transparent text-zinc-600 border-chat-border hover:text-zinc-300",
          )}
        >
          {v}
        </button>
      ))}
    </div>
  );
}

function SeverityPill({ severity }: { severity: "high" | "medium" }) {
  const high = severity === "high";
  return (
    <span className={cn(
      "inline-flex items-center px-2 py-0.5 text-[10px] font-mono uppercase tracking-wider rounded w-fit",
      high ? "bg-red-500/15 text-red-300" : "bg-amber-500/15 text-amber-300",
    )}>{severity}</span>
  );
}

function StatusPill({ status }: { status: AuditRow["status"] }) {
  const color =
    status === "approved" || status === "completed" ? "bg-green-500/15 text-green-300" :
    status === "denied" || status === "failed" ? "bg-red-500/15 text-red-300" :
    "bg-zinc-700/40 text-zinc-300";
  return (
    <span className={cn("inline-flex items-center px-2 py-0.5 text-[10px] font-mono uppercase tracking-wider rounded w-fit", color)}>
      {status}
    </span>
  );
}
