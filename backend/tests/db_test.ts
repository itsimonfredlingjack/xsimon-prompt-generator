import { assertEquals, assertExists } from "jsr:@std/assert@1";
import { join } from "node:path";
import { openDatabase, migrate, seedLocalProfile, decodeRow, newId, nowIso } from "../src/db.ts";
import { LOCAL_USER_ID } from "../src/paths.ts";

Deno.test("migrations create schema and profile", () => {
  const tmp = Deno.makeTempDirSync();
  const path = join(tmp, "test.db");
  const db = openDatabase(path);
  const n = migrate(db);
  assertEquals(n >= 1, true);
  seedLocalProfile(db);

  const profile = db.prepare("SELECT * FROM profiles WHERE user_id = ?").get(LOCAL_USER_ID);
  assertExists(profile);

  // Second migrate is no-op
  const n2 = migrate(db);
  assertEquals(n2, 0);

  const threadId = newId();
  db.prepare(
    `INSERT INTO chat_threads (id, user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)`,
  ).run(threadId, LOCAL_USER_ID, "Test", nowIso(), nowIso());

  db.prepare(
    `INSERT INTO chat_messages (id, thread_id, user_id, role, parts, created_at)
     VALUES (?, ?, ?, 'user', ?, ?)`,
  ).run(newId(), threadId, LOCAL_USER_ID, JSON.stringify([{ type: "text", text: "hi" }]), nowIso());

  const msgs = db
    .prepare(`SELECT * FROM chat_messages WHERE thread_id = ?`)
    .all(threadId) as Record<string, unknown>[];
  assertEquals(msgs.length, 1);
  const decoded = decodeRow(msgs[0], ["parts"]);
  assertEquals(Array.isArray(decoded.parts), true);

  db.close();
  Deno.removeSync(tmp, { recursive: true });
});

Deno.test("foreign keys cascade delete messages", () => {
  const tmp = Deno.makeTempDirSync();
  const path = join(tmp, "fk.db");
  const db = openDatabase(path);
  migrate(db);

  const threadId = newId();
  db.prepare(
    `INSERT INTO chat_threads (id, user_id, title) VALUES (?, ?, ?)`,
  ).run(threadId, LOCAL_USER_ID, "T");
  db.prepare(
    `INSERT INTO chat_messages (id, thread_id, user_id, role, parts) VALUES (?, ?, ?, 'user', '[]')`,
  ).run(newId(), threadId, LOCAL_USER_ID);

  db.prepare(`DELETE FROM chat_threads WHERE id = ?`).run(threadId);
  const left = db.prepare(`SELECT COUNT(*) AS c FROM chat_messages WHERE thread_id = ?`).get(
    threadId,
  ) as { c: number };
  assertEquals(left.c, 0);

  db.close();
  Deno.removeSync(tmp, { recursive: true });
});
