/**
 * Track active chat generations so UI cancel aborts upstream Gemma work.
 */

export type ActiveGeneration = {
  id: string;
  controller: AbortController;
  startedAt: number;
  threadId: string;
};

const active = new Map<string, ActiveGeneration>();

export function registerGeneration(threadId: string, parentSignal?: AbortSignal): ActiveGeneration {
  const id = crypto.randomUUID();
  const controller = new AbortController();
  if (parentSignal) {
    if (parentSignal.aborted) {
      controller.abort(parentSignal.reason);
    } else {
      parentSignal.addEventListener(
        "abort",
        () => controller.abort(parentSignal.reason),
        { once: true },
      );
    }
  }
  const rec: ActiveGeneration = {
    id,
    controller,
    startedAt: Date.now(),
    threadId,
  };
  active.set(id, rec);
  return rec;
}

export function unregisterGeneration(id: string): void {
  active.delete(id);
}

export function abortGeneration(id: string): boolean {
  const rec = active.get(id);
  if (!rec) return false;
  rec.controller.abort(new Error("cancelled by client"));
  active.delete(id);
  return true;
}

/** Abort all generations for a thread (UI stop without generation id). */
export function abortThreadGenerations(threadId: string): number {
  let n = 0;
  for (const [id, rec] of active) {
    if (rec.threadId === threadId) {
      rec.controller.abort(new Error("cancelled by client"));
      active.delete(id);
      n += 1;
    }
  }
  return n;
}

export function activeGenerationCount(): number {
  return active.size;
}

/** Test helper */
export function clearGenerations(): void {
  for (const rec of active.values()) {
    rec.controller.abort();
  }
  active.clear();
}
