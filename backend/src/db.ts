/**
 * SQLite persistence for xsimon Prompt Generator (Ubuntu backend).
 * WAL mode, foreign keys, versioned migrations.
 */

import { Database } from "jsr:@db/sqlite@0.12";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { databaseDir, databasePath, LOCAL_USER_ID } from "./paths.ts";

const __dirname = dirname(fileURLToPath(import.meta.url));
const MIGRATIONS_DIR = join(__dirname, "..", "migrations");

export type Db = Database;

let dbInstance: Database | null = null;

function ensureDir(path: string) {
  try {
    Deno.mkdirSync(path, { recursive: true });
  } catch {
    /* exists */
  }
}

function listMigrationFiles(): Array<{ version: number; name: string; path: string }> {
  const entries: Array<{ version: number; name: string; path: string }> = [];
  for (const e of Deno.readDirSync(MIGRATIONS_DIR)) {
    if (!e.isFile || !e.name.endsWith(".sql")) continue;
    const m = e.name.match(/^(\d+)_(.+)\.sql$/);
    if (!m) continue;
    entries.push({
      version: Number(m[1]),
      name: m[2],
      path: join(MIGRATIONS_DIR, e.name),
    });
  }
  return entries.sort((a, b) => a.version - b.version);
}

export function openDatabase(path = databasePath()): Database {
  ensureDir(dirname(path));
  const db = new Database(path);
  db.exec("PRAGMA foreign_keys = ON;");
  db.exec("PRAGMA journal_mode = WAL;");
  db.exec("PRAGMA synchronous = NORMAL;");
  return db;
}

export function migrate(db: Database): number {
  db.exec(`
    CREATE TABLE IF NOT EXISTS schema_migrations (
      version INTEGER PRIMARY KEY,
      name TEXT NOT NULL,
      applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    );
  `);

  const applied = new Set(
    (db.prepare("SELECT version FROM schema_migrations").all() as Array<{ version: number }>).map(
      (r) => r.version,
    ),
  );

  let count = 0;
  for (const mig of listMigrationFiles()) {
    if (applied.has(mig.version)) continue;
    const sql = Deno.readTextFileSync(mig.path);
    db.exec("BEGIN;");
    try {
      db.exec(sql);
      db.prepare(
        "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
      ).run(mig.version, mig.name);
      db.exec("COMMIT;");
      count += 1;
    } catch (e) {
      db.exec("ROLLBACK;");
      throw e;
    }
  }
  return count;
}

export function seedLocalProfile(db: Database): void {
  const row = db.prepare("SELECT id FROM profiles WHERE user_id = ?").get(LOCAL_USER_ID);
  if (row) return;
  const id = crypto.randomUUID();
  db.prepare(
    `INSERT INTO profiles (id, user_id, full_name, job_title)
     VALUES (?, ?, ?, ?)`,
  ).run(id, LOCAL_USER_ID, "Local User", "Operator");
}

export function getDb(): Database {
  if (!dbInstance) {
    ensureDir(databaseDir());
    dbInstance = openDatabase();
    migrate(dbInstance);
    seedLocalProfile(dbInstance);
  }
  return dbInstance;
}

export function closeDb(): void {
  if (dbInstance) {
    dbInstance.close();
    dbInstance = null;
  }
}

/** Helper: parse JSON columns and coerce SQLite 0/1 to boolean. */
export function decodeRow(row: Record<string, unknown>, jsonCols: string[] = [], boolCols: string[] = []): Record<string, unknown> {
  const out: Record<string, unknown> = { ...row };
  for (const c of jsonCols) {
    if (typeof out[c] === "string") {
      try {
        out[c] = JSON.parse(out[c] as string);
      } catch {
        /* keep string */
      }
    }
  }
  for (const c of boolCols) {
    if (typeof out[c] === "number") out[c] = out[c] === 1;
  }
  return out;
}

export function nowIso(): string {
  return new Date().toISOString();
}

export function newId(): string {
  return crypto.randomUUID();
}
