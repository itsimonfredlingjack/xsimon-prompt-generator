import { api, apiBaseUrl, authenticatedFetch } from "@/lib/api";
import { functionsUrl } from "@/lib/functions";
import { authHeaders } from "@/lib/device-token";
import type {
  BackendStatus,
  PromptRecord,
  PromptVersion,
  RefineResult,
  SectionKey,
  PromptIntent,
  PromptSections,
} from "@/lib/prompt-types";

export async function fetchBackendStatus(): Promise<BackendStatus> {
  return api.get<BackendStatus>("status");
}

export async function listPrompts(): Promise<PromptRecord[]> {
  const rows = await api.get<PromptRecord[]>("prompts", {
    order: "updated_at.desc",
  });
  return (rows ?? []).map(normalizePrompt);
}

export async function listPromptVersions(promptId: string): Promise<PromptVersion[]> {
  return api.get<PromptVersion[]>("prompt_versions", {
    "prompt_id.eq": promptId,
    order: "version_number.desc",
  });
}

export async function getPromptVersion(id: string): Promise<PromptVersion | null> {
  const rows = await api.get<PromptVersion[]>("prompt_versions", {
    "id.eq": id,
    limit: "1",
  });
  return rows?.[0] ?? null;
}

export async function patchPrompt(
  id: string,
  body: Partial<Pick<PromptRecord, "title" | "status" | "current_version_id" | "tags">>,
): Promise<PromptRecord> {
  const row = await api.patch<PromptRecord>(`prompts/${id}`, body);
  return normalizePrompt(row);
}

export async function deletePrompt(id: string): Promise<void> {
  await api.delete(`prompts/${id}`);
}

function normalizePrompt(row: PromptRecord): PromptRecord {
  const tags = Array.isArray(row.tags)
    ? row.tags.map(String)
    : typeof row.tags === "string"
      ? (() => {
          try {
            const parsed = JSON.parse(row.tags as unknown as string);
            return Array.isArray(parsed) ? parsed.map(String) : [];
          } catch {
            return [];
          }
        })()
      : [];
  return { ...row, tags };
}

export async function saveSectionVersion(opts: {
  promptId: string;
  versionNumber: number;
  rawInput: string;
  builtPrompt: string;
  sections: PromptSections;
  metadata?: Record<string, unknown>;
}): Promise<PromptVersion> {
  return api.post<PromptVersion>("prompt_versions", {
    prompt_id: opts.promptId,
    version_number: opts.versionNumber,
    raw_input: opts.rawInput,
    built_prompt: opts.builtPrompt,
    sections: opts.sections,
    metadata: opts.metadata ?? {},
  });
}

export type RefineRequest = {
  rawInput: string;
  promptId?: string;
  title?: string;
  pass?: "intent" | "compose" | "enrich" | "full";
  enrich?: boolean;
  intent?: PromptIntent;
  sections?: PromptSections;
  onlySection?: SectionKey;
};

export async function refinePrompt(
  body: RefineRequest,
  opts: { signal?: AbortSignal } = {},
): Promise<{ data: RefineResult | null; generationId: string | null; error: Error | null }> {
  const headers = await authHeaders({ "Content-Type": "application/json" });
  let res: Response;
  try {
    res = await authenticatedFetch(functionsUrl("prompt-refine"), {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      signal: opts.signal,
    });
  } catch (e) {
    if ((e as Error)?.name === "AbortError") {
      return { data: null, generationId: null, error: new Error("cancelled") };
    }
    const msg = e instanceof Error ? e.message : String(e);
    return { data: null, generationId: null, error: new Error(msg) };
  }

  const generationId = res.headers.get("X-Xsimon-Generation-Id");
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg =
      typeof data === "object" && data && "error" in data
        ? String((data as { error: unknown }).error)
        : `HTTP ${res.status}`;
    return { data: null, generationId, error: new Error(msg) };
  }
  return { data: data as RefineResult, generationId, error: null };
}

export async function cancelGeneration(opts: {
  generationId?: string;
  promptId?: string;
}): Promise<void> {
  const headers = await authHeaders({ "Content-Type": "application/json" });
  await authenticatedFetch(`${apiBaseUrl()}/api/v1/chat/cancel`, {
    method: "POST",
    headers,
    body: JSON.stringify({
      generationId: opts.generationId,
      threadId: opts.promptId,
    }),
  }).catch(() => undefined);
}
