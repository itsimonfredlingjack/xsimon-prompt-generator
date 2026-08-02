import { assertEquals } from "jsr:@std/assert@1";
import {
  abortGeneration,
  abortThreadGenerations,
  activeGenerationCount,
  clearGenerations,
  registerGeneration,
} from "../src/abort-registry.ts";

Deno.test("register and abort generation by id", () => {
  clearGenerations();
  const g = registerGeneration("thread-a");
  assertEquals(activeGenerationCount(), 1);
  assertEquals(g.controller.signal.aborted, false);
  const ok = abortGeneration(g.id);
  assertEquals(ok, true);
  assertEquals(g.controller.signal.aborted, true);
  assertEquals(activeGenerationCount(), 0);
});

Deno.test("abort by thread id", () => {
  clearGenerations();
  const a = registerGeneration("t1");
  const b = registerGeneration("t1");
  registerGeneration("t2");
  const n = abortThreadGenerations("t1");
  assertEquals(n, 2);
  assertEquals(a.controller.signal.aborted, true);
  assertEquals(b.controller.signal.aborted, true);
  assertEquals(activeGenerationCount(), 1);
  clearGenerations();
});

Deno.test("parent signal aborts generation", async () => {
  clearGenerations();
  const parent = new AbortController();
  const g = registerGeneration("t", parent.signal);
  parent.abort();
  // microtask for listener
  await Promise.resolve();
  assertEquals(g.controller.signal.aborted, true);
  clearGenerations();
});
