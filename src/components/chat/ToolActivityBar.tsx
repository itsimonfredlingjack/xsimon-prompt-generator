import { useEffect, useMemo, useRef, useState } from "react";
import type { UIMessage } from "ai";
import { Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { getToolIcon, shortToolName, previewInput } from "./tool-icons";

type RunningTool = {
  key: string;
  name: string;
  input: unknown;
  startedAt: number;
};

function isRunning(state?: string) {
  return state === "input-streaming" || state === "input-available";
}

export function ToolActivityBar({
  messages,
  status,
}: {
  messages: UIMessage[];
  status: string;
}) {
  // Track first-seen timestamps per tool part key, so we get a real elapsed.
  const startsRef = useRef<Map<string, number>>(new Map());
  const [, force] = useState(0);

  // Compute running tools from the last assistant message.
  const running: RunningTool[] = useMemo(() => {
    const last = [...messages].reverse().find((m) => m.role === "assistant");
    if (!last) return [];
    const out: RunningTool[] = [];
    (last.parts || []).forEach((p: unknown, i: number) => {
      if (typeof p.type !== "string" || !p.type.startsWith("tool-")) return;
      if (!isRunning(p.state)) return;
      const key = `${last.id}:${p.toolCallId ?? i}`;
      if (!startsRef.current.has(key)) {
        startsRef.current.set(key, Date.now());
      }
      out.push({
        key,
        name: shortToolName(p.type),
        input: p.input,
        startedAt: startsRef.current.get(key)!,
      });
    });
    return out;
  }, [messages]);

  // Cycle visible tool when multiple are mid-flight.
  const [cycleIdx, setCycleIdx] = useState(0);
  useEffect(() => {
    if (running.length <= 1) return;
    const t = setInterval(() => setCycleIdx((i) => (i + 1) % running.length), 1500);
    return () => clearInterval(t);
  }, [running.length]);

  // Tick elapsed timer.
  useEffect(() => {
    if (running.length === 0) return;
    const t = setInterval(() => force((n) => n + 1), 100);
    return () => clearInterval(t);
  }, [running.length]);

  const visible = running[cycleIdx % Math.max(running.length, 1)];
  const show = status === "streaming" && !!visible;

  if (!show) return null;

  const Icon = getToolIcon(visible.name);
  const elapsedMs = Date.now() - visible.startedAt;
  const elapsedLabel = elapsedMs < 1000 ? `${elapsedMs}ms` : `${(elapsedMs / 1000).toFixed(1)}s`;
  const argPreview = previewInput(visible.input);

  return (
    <div className="max-w-3xl mx-auto mb-2">
      <div
        className={cn(
          "flex items-center gap-2 h-8 px-3 rounded-lg",
          "bg-chat-panel border border-chat-accent/30",
          "shadow-[0_0_0_1px_rgba(255,122,85,0.05)]",
        )}
      >
        <Icon className="w-3.5 h-3.5 text-chat-accent shrink-0" />
        <span className="font-mono text-[12px] font-semibold text-zinc-200 shrink-0">
          {visible.name}
        </span>
        <span className="text-zinc-700 shrink-0">·</span>
        <Loader2 className="w-3 h-3 text-chat-accent animate-spin shrink-0" />
        <span className="text-[11px] font-mono text-chat-accent uppercase tracking-wider shrink-0">
          Running
        </span>
        <span className="text-[11px] font-mono text-zinc-500 tabular-nums shrink-0">
          {elapsedLabel}
        </span>
        {running.length > 1 && (
          <span className="text-[10px] font-mono text-zinc-600 uppercase tracking-wider shrink-0">
            +{running.length - 1} more
          </span>
        )}
        {argPreview && (
          <span className="ml-auto text-[11px] font-mono text-zinc-600 truncate min-w-0">
            {argPreview}
          </span>
        )}
      </div>
    </div>
  );
}
