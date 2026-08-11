import { useEffect, useMemo, useState } from "react";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useAuth } from "@/contexts/AuthContext";
import {
  deletePrompt,
  getPromptVersion,
  listPrompts,
  listPromptVersions,
  patchPrompt,
} from "@/lib/prompt-api";
import {
  slugifyFilename,
  toCleanPromptText,
  type PromptRecord,
  type PromptSections,
  type PromptVersion,
} from "@/lib/prompt-types";
import { cn } from "@/lib/utils";
import {
  Copy,
  Download,
  FolderOpen,
  Loader2,
  Search,
  Trash2,
} from "lucide-react";
import { toast } from "sonner";

export type LibrarySelectPayload = {
  prompt: PromptRecord;
  version: PromptVersion | null;
};

export function LibraryDialog({
  open,
  onOpenChange,
  onSelectPrompt,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onSelectPrompt?: (payload: LibrarySelectPayload) => void;
}) {
  const { user } = useAuth();
  const [prompts, setPrompts] = useState<PromptRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");
  const [tagFilter, setTagFilter] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [version, setVersion] = useState<PromptVersion | null>(null);
  const [versionLoading, setVersionLoading] = useState(false);
  const [tagsDraft, setTagsDraft] = useState("");
  const [savingTags, setSavingTags] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      const rows = await listPrompts();
      setPrompts(rows);
      if (selectedId && !rows.some((p) => p.id === selectedId)) {
        setSelectedId(null);
        setVersion(null);
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Failed to load library");
      setPrompts([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!open || !user) return;
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reload only when dialog opens for this user
  }, [open, user]);

  const allTags = useMemo(() => {
    const set = new Set<string>();
    for (const p of prompts) {
      for (const t of p.tags ?? []) set.add(t);
    }
    return [...set].sort((a, b) => a.localeCompare(b));
  }, [prompts]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return prompts.filter((p) => {
      if (tagFilter && !(p.tags ?? []).includes(tagFilter)) return false;
      if (!q) return true;
      const hay = `${p.title} ${(p.tags ?? []).join(" ")}`.toLowerCase();
      return hay.includes(q);
    });
  }, [prompts, query, tagFilter]);

  const selected = prompts.find((p) => p.id === selectedId) ?? null;

  useEffect(() => {
    if (!selected) {
      setVersion(null);
      setTagsDraft("");
      return;
    }
    setTagsDraft((selected.tags ?? []).join(", "));
    let cancelled = false;
    setVersionLoading(true);
    (async () => {
      try {
        let v: PromptVersion | null = null;
        if (selected.current_version_id) {
          v = await getPromptVersion(selected.current_version_id);
        }
        if (!v) {
          const versions = await listPromptVersions(selected.id);
          v = versions[0] ?? null;
        }
        if (!cancelled) setVersion(v);
      } catch {
        if (!cancelled) setVersion(null);
      } finally {
        if (!cancelled) setVersionLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [selected]);

  const cleanText = useMemo(() => {
    if (!version) return "";
    return toCleanPromptText(
      version.sections as PromptSections,
      version.built_prompt,
    );
  }, [version]);

  const copyClean = async () => {
    if (!cleanText) {
      toast.error("Nothing to copy — build a prompt first");
      return;
    }
    try {
      await navigator.clipboard.writeText(cleanText);
      toast.success("Copied clean prompt text");
    } catch {
      toast.error("Clipboard unavailable");
    }
  };

  const exportFile = () => {
    if (!selected || !cleanText) {
      toast.error("Nothing to export");
      return;
    }
    const blob = new Blob([cleanText], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${slugifyFilename(selected.title)}.md`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success("Exported markdown file");
  };

  const saveTags = async () => {
    if (!selected) return;
    const tags = tagsDraft
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    setSavingTags(true);
    try {
      const updated = await patchPrompt(selected.id, { tags });
      setPrompts((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
      toast.success("Tags saved");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not save tags");
    } finally {
      setSavingTags(false);
    }
  };

  const remove = async (p: PromptRecord) => {
    if (!window.confirm(`Delete “${p.title}”? Versions are removed too.`)) return;
    try {
      await deletePrompt(p.id);
      setPrompts((prev) => prev.filter((x) => x.id !== p.id));
      if (selectedId === p.id) {
        setSelectedId(null);
        setVersion(null);
      }
      toast.success("Deleted");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Delete failed");
    }
  };

  const openInBuilder = () => {
    if (!selected) return;
    onSelectPrompt?.({ prompt: selected, version });
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[85vh] max-w-4xl flex-col overflow-hidden border-border bg-card p-0 text-foreground">
        <DialogHeader className="border-b border-border px-6 pb-4 pt-6">
          <DialogTitle className="flex items-center gap-2 text-base font-semibold tracking-tight">
            <FolderOpen className="h-4 w-4 text-primary" />
            Prompt library
          </DialogTitle>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-3 px-6 py-4 md:flex-row">
          <div className="flex min-h-0 w-full flex-col md:w-[42%]">
            <div className="relative mb-2">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search title or tags…"
                className="h-9 bg-background pl-8 text-sm"
                aria-label="Search saved prompts"
              />
            </div>

            {allTags.length > 0 && (
              <div className="mb-2 flex flex-wrap gap-1">
                <TagChip
                  label="All"
                  active={tagFilter === null}
                  onClick={() => setTagFilter(null)}
                />
                {allTags.map((t) => (
                  <TagChip
                    key={t}
                    label={t}
                    active={tagFilter === t}
                    onClick={() => setTagFilter(tagFilter === t ? null : t)}
                  />
                ))}
              </div>
            )}

            <ScrollArea className="min-h-[14rem] flex-1 rounded-md border border-border">
              {loading ? (
                <div className="flex justify-center py-10 text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" />
                </div>
              ) : filtered.length === 0 ? (
                <p className="px-4 py-8 text-center text-xs text-muted-foreground">
                  {prompts.length === 0
                    ? "No saved prompts yet. Build one in the workspace first."
                    : "No matches for this search."}
                </p>
              ) : (
                <ul className="divide-y divide-border">
                  {filtered.map((p) => (
                    <li key={p.id}>
                      <button
                        type="button"
                        onClick={() => setSelectedId(p.id)}
                        className={cn(
                          "flex w-full flex-col gap-1 px-3 py-2.5 text-left transition-colors",
                          selectedId === p.id
                            ? "bg-secondary/80"
                            : "hover:bg-secondary/50",
                        )}
                      >
                        <span className="truncate text-sm font-medium">{p.title}</span>
                        <span className="flex flex-wrap items-center gap-1">
                          {(p.tags ?? []).map((t) => (
                            <span
                              key={t}
                              className="rounded bg-muted px-1.5 py-0.5 text-[10px] uppercase tracking-wider text-muted-foreground"
                            >
                              {t}
                            </span>
                          ))}
                          <span className="ml-auto text-[10px] text-muted-foreground">
                            {new Date(p.updated_at).toLocaleDateString()}
                          </span>
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </ScrollArea>
          </div>

          <div className="flex min-h-0 min-w-0 flex-1 flex-col rounded-md border border-border bg-background/40">
            {!selected ? (
              <p className="m-auto px-6 py-10 text-center text-xs text-muted-foreground">
                Select a prompt to preview, copy, export, or open in the builder.
              </p>
            ) : (
              <>
                <div className="border-b border-border px-4 py-3">
                  <h3 className="truncate text-sm font-medium">{selected.title}</h3>
                  <p className="mt-0.5 text-[11px] text-muted-foreground">
                    Updated {new Date(selected.updated_at).toLocaleString()}
                    {version ? ` · v${version.version_number}` : ""}
                  </p>
                  <div className="mt-3 flex flex-wrap items-end gap-2">
                    <label className="min-w-[12rem] flex-1">
                      <span className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                        Tags
                      </span>
                      <Input
                        value={tagsDraft}
                        onChange={(e) => setTagsDraft(e.target.value)}
                        placeholder="code, visual-design"
                        className="h-8 bg-card text-xs"
                      />
                    </label>
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={savingTags}
                      onClick={() => void saveTags()}
                    >
                      {savingTags ? (
                        <Loader2 className="mr-1.5 h-3 w-3 animate-spin" />
                      ) : null}
                      Save tags
                    </Button>
                  </div>
                </div>

                <ScrollArea className="min-h-[10rem] flex-1 px-4 py-3">
                  {versionLoading ? (
                    <div className="flex justify-center py-8 text-muted-foreground">
                      <Loader2 className="h-4 w-4 animate-spin" />
                    </div>
                  ) : cleanText ? (
                    <pre className="pb-mono whitespace-pre-wrap text-[12px] leading-relaxed text-foreground/90">
                      {cleanText}
                    </pre>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      No built prompt stored for this entry yet.
                    </p>
                  )}
                </ScrollArea>

                <div className="flex flex-wrap gap-2 border-t border-border px-4 py-3">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={!cleanText}
                    onClick={() => void copyClean()}
                  >
                    <Copy className="mr-1.5 h-3.5 w-3.5" />
                    Copy clean
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!cleanText}
                    onClick={exportFile}
                  >
                    <Download className="mr-1.5 h-3.5 w-3.5" />
                    Export .md
                  </Button>
                  {onSelectPrompt && (
                    <Button size="sm" onClick={openInBuilder}>
                      Open in builder
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    className="ml-auto text-red-400/90 hover:text-red-300"
                    onClick={() => void remove(selected)}
                  >
                    <Trash2 className="mr-1.5 h-3.5 w-3.5" />
                    Delete
                  </Button>
                </div>
              </>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function TagChip({
  label,
  active,
  onClick,
}: {
  label: string;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "rounded px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider transition-colors",
        active
          ? "bg-primary/20 text-primary"
          : "bg-muted text-muted-foreground hover:text-foreground",
      )}
    >
      {label}
    </button>
  );
}
