import { useState } from "react";
import { Bot, ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";

export type SubAgentResult = {
  __subagent: true;
  role: string;
  task: string;
  result?: string;
  steps?: number;
  durationMs?: number;
  error?: string;
};

export function isSubAgentResult(output: unknown): output is SubAgentResult {
  return !!output && typeof output === "object" && (output as unknown).__subagent === true;
}

export function SubAgentCard({ part }: { part: { type?: string; text?: string; output?: unknown; state?: string; input?: unknown; errorText?: string } }) {
  const [open, setOpen] = useState(false);
  const state: string = part.state || "input-streaming";
  const isRunning = state === "input-streaming" || state === "input-available";
  const isDone = state === "output-available";
  const isError = state === "output-error";

  const out = (part.output ?? {}) as Partial<SubAgentResult>;
  const role = out.role ?? part.input?.role ?? "agent";
  const task = out.task ?? part.input?.task ?? "";
  const result = out.result;
  const steps = out.steps;
  const durationMs = out.durationMs;

  return (
    <div className="bg-chat-panel border border-chat-accent/30 rounded-xl overflow-hidden">
      <button
        onClick={() => setOpen((o) => !o)}
        className="w-full px-4 py-2 bg-chat-accent/5 flex items-center justify-between border-b border-chat-border hover:bg-chat-accent/10 transition-colors gap-3"
      >
        <div className="flex items-center gap-2 min-w-0">
          {open ? <ChevronDown className="w-3 h-3 text-zinc-500 shrink-0" /> : <ChevronRight className="w-3 h-3 text-zinc-500 shrink-0" />}
          <Bot className="w-3.5 h-3.5 shrink-0 text-chat-accent" />
          <span className="text-[11px] font-mono font-bold tracking-tight text-zinc-300 shrink-0">
            Sub-agent: {role}
          </span>
          <span className="text-[11px] font-mono text-zinc-600 truncate min-w-0">{task}</span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {isRunning && (
            <>
              <Loader2 className="w-3 h-3 text-chat-accent animate-spin" />
              <span className="text-[10px] font-mono uppercase text-chat-accent">Working</span>
            </>
          )}
          {isDone && !out.error && (
            <span className="text-[10px] font-mono uppercase text-green-400">Done</span>
          )}
          {(isError || out.error) && (
            <span className="text-[10px] font-mono uppercase text-red-400">Failed</span>
          )}
          {steps != null && (
            <span className="text-[10px] font-mono text-zinc-500 tabular-nums">{steps} steps</span>
          )}
          {durationMs != null && (
            <span className="text-[10px] font-mono text-zinc-500 tabular-nums">
              {durationMs < 1000 ? `${durationMs}ms` : `${(durationMs / 1000).toFixed(1)}s`}
            </span>
          )}
        </div>
      </button>
      {open && (
        <div className="p-3 bg-black font-mono text-[12px] text-zinc-400 overflow-x-auto space-y-2">
          <div>
            <div className="text-[10px] uppercase tracking-wider text-zinc-600 mb-1">Task</div>
            <pre className="whitespace-pre-wrap break-words text-zinc-300">{task}</pre>
          </div>
          {result && (
            <div>
              <div className="text-[10px] uppercase tracking-wider text-zinc-600 mb-1">Result</div>
              <pre className="whitespace-pre-wrap break-words text-zinc-200">{result}</pre>
            </div>
          )}
          {out.error && (
            <div className={cn("text-red-400 whitespace-pre-wrap")}>{out.error}</div>
          )}
        </div>
      )}
    </div>
  );
}
