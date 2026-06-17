import { useState } from "react";
import { ClipboardList, Check, X } from "lucide-react";
import { supabase } from "@/integrations/supabase/client";
import { functionsUrl } from "@/lib/functions";
import { useToast } from "@/hooks/use-toast";
import { cn } from "@/lib/utils";

export type PlanPayload = {
  __needsPlanApproval: true;
  planId: string;
  title: string;
  steps: string[];
  estimatedToolCalls?: number;
};

export function isPlanPayload(output: unknown): output is PlanPayload {
  return !!output && typeof output === "object" && (output as any).__needsPlanApproval === true;
}

export function PlanApprovalCard({
  payload,
  onResolved,
}: {
  payload: PlanPayload;
  onResolved: (decision: "approved" | "rejected") => void;
}) {
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<"approved" | "rejected" | null>(null);
  const { toast } = useToast();

  const decide = async (decision: "approve" | "reject") => {
    if (busy || done) return;
    setBusy(true);
    try {
      const { data: { session } } = await supabase.auth.getSession();
      const res = await fetch(
        functionsUrl("plan-decision"),
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${session?.access_token ?? ""}`,
            apikey: import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
          },
          body: JSON.stringify({ planId: payload.planId, decision }),
        },
      );
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err?.error ? JSON.stringify(err.error) : `HTTP ${res.status}`);
      }
      const final = decision === "approve" ? "approved" : "rejected";
      setDone(final);
      onResolved(final);
    } catch (e: any) {
      toast({ title: "Plan decision failed", description: e?.message ?? String(e), variant: "destructive" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-xl overflow-hidden border-2 border-chat-accent/50 bg-chat-accent/5">
      <div className="px-4 py-3 flex items-center gap-3 border-b border-white/5">
        <ClipboardList className="w-4 h-4 shrink-0 text-chat-accent" />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-[10px] font-mono font-bold uppercase tracking-wider px-1.5 py-0.5 rounded bg-chat-accent/20 text-chat-accent">
              Plan approval
            </span>
            {payload.estimatedToolCalls != null && (
              <span className="text-[10px] font-mono text-zinc-500 uppercase">
                ~{payload.estimatedToolCalls} steps
              </span>
            )}
          </div>
          <div className="text-[14px] font-medium text-zinc-100 mt-1 truncate">{payload.title}</div>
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

      <ol className="px-4 py-3 space-y-2 list-none">
        {payload.steps.map((step, i) => (
          <li key={i} className="flex gap-3 text-[13px] text-zinc-300">
            <span className="text-[11px] font-mono text-chat-accent shrink-0 mt-0.5 tabular-nums w-5">
              {String(i + 1).padStart(2, "0")}
            </span>
            <span className="flex-1">{step}</span>
          </li>
        ))}
      </ol>

      {!done && (
        <div className="p-3 flex flex-wrap gap-2 bg-black/40 border-t border-white/5">
          <button
            onClick={() => decide("approve")}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-mono uppercase tracking-wider bg-chat-accent text-black rounded-md hover:opacity-90 disabled:opacity-50 transition-opacity"
          >
            <Check className="w-3.5 h-3.5" /> Approve plan
          </button>
          <button
            onClick={() => decide("reject")}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-mono uppercase tracking-wider bg-zinc-800 text-zinc-200 rounded-md hover:bg-zinc-700 disabled:opacity-50 transition-colors"
          >
            <X className="w-3.5 h-3.5" /> Reject
          </button>
        </div>
      )}
    </div>
  );
}
