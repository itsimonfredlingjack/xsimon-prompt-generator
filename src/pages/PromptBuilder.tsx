import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  Copy,
  Download,
  FolderOpen,
  Lock,
  LockOpen,
  Mic,
  MicOff,
  RefreshCw,
  Square,
  Sparkles,
  X,
} from "lucide-react";
import { AppLayout } from "@/components/AppLayout";
import { LibraryDialog } from "@/components/library/LibraryDialog";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { ScrollArea } from "@/components/ui/scroll-area";
import { cn } from "@/lib/utils";
import { useAuth } from "@/contexts/AuthContext";
import { useCommandPalette } from "@/contexts/CommandPaletteContext";
import { authHeaders } from "@/lib/device-token";
import { useVoiceInput } from "@/hooks/use-voice-input";
import {
  cancelGeneration,
  fetchBackendStatus,
  listPromptVersions,
  patchPrompt,
  refinePrompt,
} from "@/lib/prompt-api";
import {
  SECTION_KEYS,
  SECTION_LABELS,
  emptySections,
  estimateTokens,
  slugifyFilename,
  toCleanPromptText,
  type BackendStatus,
  type EnrichmentSuggestion,
  type PromptIntent,
  type PromptSections,
  type PromptVersion,
  type SectionKey,
} from "@/lib/prompt-types";
import { toast } from "sonner";

type RunPhase = "idle" | "intent" | "compose" | "enrich" | "section";

function ModelStatusBar({
  status,
  statusError,
  rawTokens,
  builtTokens,
  nCtx,
}: {
  status: BackendStatus | null;
  statusError: string | null;
  rawTokens: number;
  builtTokens: number;
  nCtx: number | null;
}) {
  const online = !!status?.lm?.discovered && !statusError;
  const ctx = nCtx ?? status?.lm?.nCtx ?? null;
  const used = rawTokens + builtTokens;
  const pct = ctx ? Math.min(100, Math.round((used / ctx) * 100)) : null;

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border px-4 py-2 text-[12px] text-muted-foreground">
      <span className="inline-flex items-center gap-1.5">
        <span
          className={cn(
            "h-1.5 w-1.5 rounded-full",
            online ? "bg-emerald-500/80" : "bg-red-500/80",
          )}
          aria-hidden
        />
        {statusError
          ? "Backend unreachable"
          : online
            ? "llama-server connected"
            : status?.lm?.baseUrlConfigured
              ? "Model not discovered"
              : "Waiting for backend"}
      </span>
      {status?.lm?.model && (
        <span className="pb-mono max-w-[28rem] truncate text-[11px] text-chat-dim" title={status.lm.model}>
          {status.lm.model.split("/").pop()}
        </span>
      )}
      {ctx != null && (
        <span className="pb-mono tabular-nums">
          context ~{used}/{ctx}
          {pct != null ? ` (${pct}%)` : ""}
        </span>
      )}
    </div>
  );
}

export default function PromptBuilder() {
  const { session } = useAuth();
  const { registerHandlers } = useCommandPalette();
  const [rawInput, setRawInput] = useState("");
  const [title, setTitle] = useState("Untitled prompt");
  const [promptId, setPromptId] = useState<string | undefined>();
  const [tags, setTags] = useState<string[]>([]);
  const [intent, setIntent] = useState<PromptIntent | null>(null);
  const [sections, setSections] = useState<PromptSections>(emptySections());
  const [builtPrompt, setBuiltPrompt] = useState("");
  const [suggestions, setSuggestions] = useState<EnrichmentSuggestion[]>([]);
  const [rejectedIds, setRejectedIds] = useState<Set<string>>(new Set());
  const [locked, setLocked] = useState<Partial<Record<SectionKey, boolean>>>({});
  const [versions, setVersions] = useState<PromptVersion[]>([]);
  const [phase, setPhase] = useState<RunPhase>("idle");
  const [status, setStatus] = useState<BackendStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [tagsInput, setTagsInput] = useState("");
  const abortRef = useRef<AbortController | null>(null);
  const generationIdRef = useRef<string | null>(null);

  const rawTokens = useMemo(() => estimateTokens(rawInput), [rawInput]);
  const builtTokens = useMemo(() => estimateTokens(builtPrompt), [builtPrompt]);
  const busy = phase !== "idle";

  const refreshStatus = useCallback(async () => {
    try {
      const s = await fetchBackendStatus();
      setStatus(s);
      setStatusError(null);
    } catch (e) {
      setStatus(null);
      setStatusError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    if (!session) return;
    void refreshStatus();
    const id = window.setInterval(() => void refreshStatus(), 15_000);
    return () => window.clearInterval(id);
  }, [session, refreshStatus]);

  useEffect(() => {
    return registerHandlers({
      onOpenLibrary: () => setLibraryOpen(true),
    });
  }, [registerHandlers]);

  useEffect(() => {
    setTagsInput(tags.join(", "));
  }, [tags]);

  const cleanText = useMemo(
    () => toCleanPromptText(sections, builtPrompt),
    [sections, builtPrompt],
  );

  const copyClean = useCallback(async () => {
    if (!cleanText) {
      toast.error("Nothing to copy yet");
      return;
    }
    try {
      await navigator.clipboard.writeText(cleanText);
      toast.success("Copied clean prompt text");
    } catch {
      toast.error("Clipboard unavailable");
    }
  }, [cleanText]);

  const exportFile = useCallback(() => {
    if (!cleanText) {
      toast.error("Nothing to export yet");
      return;
    }
    const blob = new Blob([cleanText], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${slugifyFilename(title)}.md`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success("Exported markdown file");
  }, [cleanText, title]);

  const voice = useVoiceInput({
    onTranscript: (text) => {
      setRawInput((prev) => (prev ? `${prev.trim()}\n\n${text}` : text));
    },
    onError: (message) => toast.error(message),
    getAuthHeaders: () => authHeaders(),
  });

  const refreshVersions = useCallback(async (id: string) => {
    try {
      setVersions(await listPromptVersions(id));
    } catch {
      /* ignore */
    }
  }, []);

  const stop = useCallback(async () => {
    abortRef.current?.abort();
    abortRef.current = null;
    await cancelGeneration({
      generationId: generationIdRef.current ?? undefined,
      promptId,
    });
    generationIdRef.current = null;
    setPhase("idle");
  }, [promptId]);

  const runRefine = useCallback(
    async (opts: {
      pass?: "intent" | "compose" | "enrich" | "full";
      enrich?: boolean;
      onlySection?: SectionKey;
      phaseLabel: RunPhase;
    }) => {
      if (!rawInput.trim()) {
        toast.error("Paste or dictate raw notes first");
        return;
      }
      await stop();
      const ac = new AbortController();
      abortRef.current = ac;
      setPhase(opts.phaseLabel);
      try {
        const { data, generationId, error } = await refinePrompt(
          {
            rawInput,
            promptId,
            title,
            pass: opts.pass,
            enrich: opts.enrich,
            intent: intent ?? undefined,
            sections: sections,
            onlySection: opts.onlySection,
          },
          { signal: ac.signal },
        );
        generationIdRef.current = generationId;
        if (error) {
          if (error.message !== "cancelled") toast.error(error.message);
          return;
        }
        if (!data) return;
        setPromptId(data.promptId);
        setIntent(data.intent);
        setSections(data.sections);
        setBuiltPrompt(data.builtPrompt);
        if (data.suggestions?.length) {
          setSuggestions(data.suggestions);
          setRejectedIds(new Set());
        } else if (opts.enrich || opts.pass === "enrich") {
          setSuggestions([]);
        }
        if (data.budget?.nCtx && status) {
          setStatus({
            ...status,
            lm: {
              ...(status.lm ?? {
                baseUrlConfigured: true,
                model: null,
                discovered: true,
                nCtx: data.budget.nCtx,
              }),
              nCtx: data.budget.nCtx,
              discovered: true,
            },
          });
        }
        await refreshVersions(data.promptId);
        toast.success(
          opts.onlySection
            ? `Rebuilt ${SECTION_LABELS[opts.onlySection]}`
            : opts.enrich || opts.pass === "enrich"
              ? "Suggestions ready — accept or reject each"
              : "Prompt composed",
        );
      } finally {
        setPhase("idle");
        abortRef.current = null;
        generationIdRef.current = null;
      }
    },
    [rawInput, promptId, title, intent, sections, stop, refreshVersions, status],
  );

  const onSectionEdit = (key: SectionKey, value: string) => {
    if (locked[key]) return;
    setSections((prev) => {
      const next = { ...prev, [key]: value };
      setBuiltPrompt(
        SECTION_KEYS.map(
          (k) => `## ${SECTION_LABELS[k]}\n${(next[k] || "").trim() || "(empty)"}`,
        ).join("\n\n"),
      );
      return next;
    });
  };

  const acceptSuggestion = (s: EnrichmentSuggestion) => {
    const target = s.applies_to_section;
    if (target && !locked[target]) {
      onSectionEdit(
        target,
        `${sections[target] ? `${sections[target].trim()}\n` : ""}${s.proposal}`.trim(),
      );
    } else {
      // Append to instructions if no section target
      onSectionEdit(
        "instructions",
        `${sections.instructions ? `${sections.instructions.trim()}\n` : ""}${s.proposal}`.trim(),
      );
    }
    setSuggestions((prev) => prev.filter((x) => x.id !== s.id));
  };

  const rejectSuggestion = (id: string) => {
    setRejectedIds((prev) => new Set(prev).add(id));
    setSuggestions((prev) => prev.filter((x) => x.id !== id));
  };

  const loadVersion = (v: PromptVersion) => {
    setRawInput(v.raw_input);
    const sec = v.sections as PromptSections;
    if (sec && typeof sec === "object") {
      setSections({ ...emptySections(), ...sec });
    }
    setBuiltPrompt(v.built_prompt);
    const meta = v.metadata as { intent?: PromptIntent };
    if (meta?.intent) setIntent(meta.intent);
    toast.message(`Loaded v${v.version_number}`);
  };

  const loadFromLibrary = (payload: {
    prompt: { id: string; title: string; tags: string[] };
    version: PromptVersion | null;
  }) => {
    setPromptId(payload.prompt.id);
    setTitle(payload.prompt.title);
    setTags(payload.prompt.tags ?? []);
    setSuggestions([]);
    setRejectedIds(new Set());
    setLocked({});
    if (payload.version) {
      loadVersion(payload.version);
    } else {
      setRawInput("");
      setSections(emptySections());
      setBuiltPrompt("");
      setIntent(null);
    }
    void refreshVersions(payload.prompt.id);
  };

  const saveCurrentTags = async () => {
    if (!promptId) return;
    const next = tagsInput
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    if (next.join("\0") === tags.join("\0")) return;
    try {
      await patchPrompt(promptId, { tags: next });
      setTags(next);
      toast.success("Tags saved");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not save tags");
    }
  };

  const visibleSuggestions = suggestions.filter((s) => !rejectedIds.has(s.id));

  return (
    <AppLayout>
      <div className="flex h-[calc(100dvh-0px)] flex-col md:h-dvh">
        <ModelStatusBar
          status={status}
          statusError={statusError}
          rawTokens={rawTokens}
          builtTokens={builtTokens}
          nCtx={status?.lm?.nCtx ?? null}
        />

        <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-2">
          <input
            className="min-w-0 flex-1 bg-transparent text-sm font-medium text-foreground outline-none placeholder:text-muted-foreground"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            aria-label="Prompt title"
          />
          <input
            className="w-40 bg-transparent text-[11px] text-muted-foreground outline-none placeholder:text-chat-dim sm:w-52"
            value={tagsInput}
            onChange={(e) => setTagsInput(e.target.value)}
            onBlur={() => void saveCurrentTags()}
            placeholder="tags…"
            aria-label="Prompt tags"
            title="Comma-separated tags (saved on blur)"
          />
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setLibraryOpen(true)}
          >
            <FolderOpen className="mr-1.5 h-3.5 w-3.5" />
            Library
          </Button>
          <Button
            size="sm"
            variant="secondary"
            disabled={busy || !rawInput.trim()}
            onClick={() =>
              void runRefine({ pass: "full", enrich: false, phaseLabel: "compose" })
            }
          >
            {phase === "compose" || phase === "intent" ? (
              <RefreshCw className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : null}
            Build
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy || !intent}
            onClick={() =>
              void runRefine({ pass: "enrich", enrich: true, phaseLabel: "enrich" })
            }
          >
            <Sparkles className="mr-1.5 h-3.5 w-3.5" />
            Suggest
          </Button>
          <Button
            size="sm"
            variant="destructive"
            disabled={!busy}
            onClick={() => void stop()}
          >
            <Square className="mr-1.5 h-3.5 w-3.5" />
            Stop
          </Button>
        </div>

        <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-border lg:grid-cols-3 lg:divide-x lg:divide-y-0">
          {/* Left — raw input */}
          <section className="flex min-h-0 flex-col bg-[hsl(var(--pb-raw))]">
            <header className="flex items-center justify-between px-4 py-2.5">
              <h2 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                Raw input
              </h2>
              <div className="flex items-center gap-2">
                <span className="pb-mono text-[11px] text-chat-dim tabular-nums">
                  ~{rawTokens} tok
                </span>
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  className="h-7 w-7"
                  aria-label={voice.state === "recording" ? "Stop recording" : "Dictate"}
                  onClick={() =>
                    voice.state === "recording" ? voice.stop() : void voice.start()
                  }
                >
                  {voice.state === "recording" ? (
                    <MicOff className="h-3.5 w-3.5 text-red-400" />
                  ) : (
                    <Mic className="h-3.5 w-3.5" />
                  )}
                </Button>
              </div>
            </header>
            <Textarea
              value={rawInput}
              onChange={(e) => setRawInput(e.target.value)}
              placeholder="Paste notes, half-formed ideas, or dictate…"
              className="min-h-0 flex-1 resize-none rounded-none border-0 bg-transparent px-4 pb-4 pt-0 text-[15px] leading-relaxed text-foreground placeholder:text-chat-dim focus-visible:ring-0"
            />
            {voice.state !== "idle" && (
              <p className="px-4 pb-3 text-[11px] text-muted-foreground">
                {voice.state === "recording"
                  ? `Recording… ${Math.round(voice.elapsedMs / 1000)}s`
                  : "Transcribing…"}
              </p>
            )}
          </section>

          {/* Center — sections */}
          <section className="flex min-h-0 flex-col bg-[hsl(var(--pb-built))]">
            <header className="flex items-center justify-between px-4 py-2.5">
              <h2 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                Built prompt
              </h2>
              <div className="flex items-center gap-1">
                <span className="pb-mono mr-1 text-[11px] text-chat-dim tabular-nums">
                  ~{builtTokens} tok
                </span>
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  className="h-7 w-7"
                  disabled={!cleanText}
                  title="Copy clean text"
                  onClick={() => void copyClean()}
                >
                  <Copy className="h-3.5 w-3.5" />
                </Button>
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  className="h-7 w-7"
                  disabled={!cleanText}
                  title="Export markdown"
                  onClick={exportFile}
                >
                  <Download className="h-3.5 w-3.5" />
                </Button>
              </div>
            </header>
            <ScrollArea className="min-h-0 flex-1">
              <div className="space-y-3 px-3 pb-6">
                {SECTION_KEYS.map((key) => (
                  <div
                    key={key}
                    className="rounded-md border border-border/80 bg-background/40"
                  >
                    <div className="flex items-center justify-between gap-2 border-b border-border/60 px-3 py-1.5">
                      <span className="text-[11px] font-semibold uppercase tracking-[0.12em] text-primary/90">
                        {SECTION_LABELS[key]}
                      </span>
                      <div className="flex items-center gap-1">
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          className="h-6 w-6"
                          disabled={busy || !!locked[key] || !intent}
                          title="Rebuild this section"
                          onClick={() =>
                            void runRefine({
                              onlySection: key,
                              phaseLabel: "section",
                            })
                          }
                        >
                          <RefreshCw
                            className={cn(
                              "h-3 w-3",
                              phase === "section" && "animate-spin",
                            )}
                          />
                        </Button>
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          className="h-6 w-6"
                          title={locked[key] ? "Unlock section" : "Lock against rewrite"}
                          onClick={() =>
                            setLocked((prev) => ({ ...prev, [key]: !prev[key] }))
                          }
                        >
                          {locked[key] ? (
                            <Lock className="h-3 w-3 text-primary" />
                          ) : (
                            <LockOpen className="h-3 w-3" />
                          )}
                        </Button>
                      </div>
                    </div>
                    <Textarea
                      value={sections[key]}
                      onChange={(e) => onSectionEdit(key, e.target.value)}
                      readOnly={!!locked[key]}
                      className="pb-mono min-h-[5.5rem] resize-y rounded-none border-0 bg-transparent px-3 py-2 text-[12.5px] leading-relaxed focus-visible:ring-0"
                    />
                  </div>
                ))}
              </div>
            </ScrollArea>
          </section>

          {/* Right — suggestions + history */}
          <section className="flex min-h-0 flex-col bg-[hsl(var(--pb-suggest))]">
            <header className="px-4 py-2.5">
              <h2 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                Suggestions
              </h2>
              <p className="mt-1 text-[11px] text-chat-dim">
                Pass C — accept or reject one at a time. Nothing is applied silently.
              </p>
            </header>
            <ScrollArea className="min-h-0 flex-1">
              <div className="space-y-2 px-3 pb-4">
                {visibleSuggestions.length === 0 && (
                  <p className="px-1 py-6 text-center text-[12px] text-muted-foreground">
                    Run Suggest after a build to review terminology and style proposals.
                  </p>
                )}
                {visibleSuggestions.map((s) => (
                  <article
                    key={s.id}
                    className="rounded-md border border-border/80 bg-background/35 p-3"
                  >
                    <div className="mb-1.5 flex items-center justify-between gap-2">
                      <span className="text-[10px] font-semibold uppercase tracking-wider text-chat-dim">
                        {s.kind.replace("_", " ")}
                        {s.applies_to_section
                          ? ` · ${SECTION_LABELS[s.applies_to_section]}`
                          : ""}
                      </span>
                      <div className="flex gap-1">
                        <Button
                          size="icon"
                          variant="ghost"
                          className="h-6 w-6 text-emerald-400/90"
                          aria-label="Accept suggestion"
                          onClick={() => acceptSuggestion(s)}
                        >
                          <Check className="h-3.5 w-3.5" />
                        </Button>
                        <Button
                          size="icon"
                          variant="ghost"
                          className="h-6 w-6 text-red-400/80"
                          aria-label="Reject suggestion"
                          onClick={() => rejectSuggestion(s.id)}
                        >
                          <X className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>
                    <p className="text-[13px] leading-snug text-foreground">{s.proposal}</p>
                    <p className="mt-1.5 text-[11px] leading-snug text-muted-foreground">
                      {s.rationale}
                    </p>
                    {s.catalog_term && (
                      <p className="mt-1 pb-mono text-[10px] text-primary/70">
                        catalog: {s.catalog_term}
                      </p>
                    )}
                  </article>
                ))}
              </div>

              <div className="border-t border-border px-4 py-3">
                <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                  Versions
                </h3>
                {versions.length === 0 ? (
                  <p className="text-[12px] text-chat-dim">No versions yet.</p>
                ) : (
                  <ul className="space-y-1">
                    {versions.map((v) => (
                      <li key={v.id}>
                        <button
                          type="button"
                          className="flex w-full items-center justify-between rounded px-2 py-1.5 text-left text-[12px] hover:bg-secondary/80"
                          onClick={() => loadVersion(v)}
                        >
                          <span className="pb-mono text-foreground">v{v.version_number}</span>
                          <span className="text-[10px] text-chat-dim">
                            {new Date(v.created_at).toLocaleString()}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </ScrollArea>
          </section>
        </div>
      </div>
      <LibraryDialog
        open={libraryOpen}
        onOpenChange={setLibraryOpen}
        onSelectPrompt={loadFromLibrary}
      />
    </AppLayout>
  );
}
