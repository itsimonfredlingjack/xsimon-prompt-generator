import { useState } from "react";
import { ShieldAlert, AlertTriangle, Check, X, ChevronDown, ChevronRight } from "lucide-react";
import { supabase } from "@/integrations/supabase/client";
import { functionsUrl } from "@/lib/functions";
import { useToast } from "@/hooks/use-toast";
import { cn } from "@/lib/utils";
import { getToolIcon } from "./tool-icons";

type ApprovalPayload = {
  __needsApproval: true;
  tool: string;
  toolCallId: string;
  severity: "high" | "medium";
  reason: string;
  input: unknown;
};

export function DangerApprovalCard({
  payload,
  onResolved,
}: {
  payload: ApprovalPayload;
  onResolved: (decision: "approved" | "denied") => void;
}) {
  const [open, setOpen] = useState(true);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<"approved" | "denied" | null>(null);
  const { toast } = useToast();
  const Icon = getToolIcon(payload.tool);

  const decide = async (decision: "approve" | "deny", forever = false) => {
    if (busy || done) return;
    setBusy(true);
    try {
      const { data: { session } } = await supabase.auth.getSession();
      const res = await fetch(
        functionsUrl("tool-approval"),
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${session?.access_token ?? ""}`,
            apikey: import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
          },
          body: JSON.stringify({ toolCallId: payload.toolCallId, decision, forever }),
        },
      );
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err?.error ? JSON.stringify(err.error) : `HTTP ${res.status}`);
      }
      const final = decision === "approve" ? "approved" : "denied";
      setDone(final);
      onResolved(final);
    } catch (e: any) {
      toast({ title: "Approval failed", description: e?.message ?? String(e), variant: "destructive" });
    } finally {
      setBusy(false);
    }
  };

  const isHigh = payload.severity === "high";

  return (
    <div className={cn(
      "rounded-xl overflow-hidden border-2",
      isHigh ? "border-red-500/60 bg-red-950/20" : "border-amber-500/60 bg-amber-950/10",
    )}>
      <div className="px-4 py-3 flex items-center gap-3 border-b border-white/5">
        <ShieldAlert className={cn("w-4 h-4 shrink-0", isHigh ? "text-red-400" : "text-amber-400")} />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className={cn(
              "text-[10px] font-mono font-bold uppercase tracking-wider px-1.5 py-0.5 rounded",
              isHigh ? "bg-red-500/20 text-red-300" : "bg-amber-500/20 text-amber-300",
            )}>
              {payload.severity} risk
            </span>
            <Icon className="w-3.5 h-3.5 text-zinc-400" />
            <span className="text-[12px] font-mono font-bold text-zinc-200">{payload.tool}</span>
          </div>
          <div className="text-[13px] text-zinc-300 mt-1">{payload.reason}</div>
        </div>
        {done && (
          <span className={cn(
            "text-[10px] font-mono uppercase px-2 py-1 rounded",
            done === "approved" ? "bg-green-500/20 text-green-300" : "bg-zinc-700 text-zinc-400",
          )}>
            {done}
          </span>
        )}
      </div>

      <button
        onClick={() => setOpen((o) => !o)}
        className="w-full px-4 py-2 flex items-center gap-2 text-[11px] font-mono uppercase tracking-wider text-zinc-500 hover:text-zinc-300 transition-colors border-b border-white/5"
      >
        {open ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
        Arguments
      </button>
      {open && (
        <div className="bg-black p-3 font-mono text-[12px] text-zinc-300 overflow-x-auto">
          <pre className="whitespace-pre-wrap break-all">{JSON.stringify(payload.input, null, 2)}</pre>
        </div>
      )}

      {!done && (
        <div className="p-3 flex flex-wrap gap-2 bg-black/40">
          <button
            onClick={() => decide("approve")}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-mono uppercase tracking-wider bg-chat-accent text-black rounded-md hover:opacity-90 disabled:opacity-50 transition-opacity"
          >
            <Check className="w-3.5 h-3.5" /> Approve & run
          </button>
          <button
            onClick={() => decide("deny")}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-mono uppercase tracking-wider bg-zinc-800 text-zinc-200 rounded-md hover:bg-zinc-700 disabled:opacity-50 transition-colors"
          >
            <X className="w-3.5 h-3.5" /> Deny
          </button>
          <button
            onClick={() => decide("approve", true)}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-mono uppercase tracking-wider border border-chat-border text-zinc-400 hover:text-white rounded-md disabled:opacity-50 transition-colors"
          >
            <AlertTriangle className="w-3.5 h-3.5" /> Approve & don't ask again
          </button>
        </div>
      )}
    </div>
  );
}

export function isApprovalPayload(output: unknown): output is ApprovalPayload {
  return !!output && typeof output === "object" && (output as any).__needsApproval === true;
}
