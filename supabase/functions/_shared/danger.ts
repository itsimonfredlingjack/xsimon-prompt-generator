// Server-side classifier for "dangerous" tool calls.
// Returns null when the call is safe; otherwise a verdict the chat function
// uses to gate execution behind explicit user approval.

export type Severity = "high" | "medium";
export type DangerVerdict = { severity: Severity; reason: string };

const SHELL_TOOL_RE = /(^|_)(run_command|exec|shell|terminal|bash|cmd|spawn)($|_)/i;
const WRITE_TOOL_RE = /(write_file|propose_edit|edit_file|patch|create_file|overwrite)/i;
const DEPLOY_TOOL_RE = /(deploy|publish|release|rollout|ship)/i;
const DB_DESTRUCTIVE_TOOL_RE = /(drop_table|truncate|delete_row|drop_schema|drop_database|wipe)/i;

const SHELL_DESTRUCTIVE = [
  { re: /\brm\s+(-[rRfF]+\s+)?(\/|~|\.|\*)/, reason: "Destructive 'rm' against path" },
  { re: /\brm\s+-[rRfF]/, reason: "Recursive/forced rm" },
  { re: /\bsudo\s+rm\b/, reason: "Privileged rm" },
  { re: /\bmkfs\b/, reason: "Filesystem format" },
  { re: /\bdd\s+if=/, reason: "Raw dd write" },
  { re: /:\s*>\s*\S+/, reason: "Shell file truncation (':> file')" },
  { re: /\bgit\s+push\s+.*--force\b|--force-with-lease|-f\b/, reason: "Force push" },
  { re: /\bchmod\s+-R\s+777/, reason: "World-writable recursive chmod" },
  { re: /\bshutdown\b|\breboot\b|\bhalt\b/, reason: "System power command" },
  { re: /\bcurl\s+[^|]*\|\s*(sh|bash)\b/, reason: "Piping remote script to shell" },
];

const CRITICAL_PATH_RE = /(^|\/)(\.env|\.git\/|package\.json|package-lock\.json|bun\.lockb|supabase\/migrations\/|supabase\/config\.toml)(\b|$)/;
const OUTSIDE_WORKSPACE_RE = /^(\/|~|\.\.\/)/;

function pickString(input: unknown, keys: string[]): string {
  if (!input || typeof input !== "object") return "";
  const o = input as Record<string, unknown>;
  for (const k of keys) {
    const v = o[k];
    if (typeof v === "string") return v;
    if (Array.isArray(v)) return v.filter((x) => typeof x === "string").join(" ");
  }
  return "";
}

export function classifyToolCall(name: string, input: unknown): DangerVerdict | null {
  // 1. Shell-like tool with destructive command
  if (SHELL_TOOL_RE.test(name)) {
    const cmd = pickString(input, ["command", "cmd", "args", "script", "shell"]);
    for (const rule of SHELL_DESTRUCTIVE) {
      if (rule.re.test(cmd)) {
        return { severity: "high", reason: rule.reason };
      }
    }
  }

  // 2. Write/edit to critical path
  if (WRITE_TOOL_RE.test(name)) {
    const path = pickString(input, ["path", "file", "filename", "target"]);
    if (path && CRITICAL_PATH_RE.test(path)) {
      return { severity: "high", reason: `Overwrite of protected file: ${path}` };
    }
    if (path && OUTSIDE_WORKSPACE_RE.test(path)) {
      return { severity: "medium", reason: `Write outside workspace: ${path}` };
    }
  }

  // 3. Deploy / publish
  if (DEPLOY_TOOL_RE.test(name)) {
    return { severity: "high", reason: `Deployment / release action: ${name}` };
  }

  // 4. DB-destructive named tool
  if (DB_DESTRUCTIVE_TOOL_RE.test(name)) {
    return { severity: "high", reason: `Destructive DB action: ${name}` };
  }

  // 5. Raw SQL with destructive keywords
  const sql = pickString(input, ["sql", "query", "statement"]);
  if (sql) {
    const s = sql.trim().toUpperCase();
    if (/\bDROP\s+(TABLE|SCHEMA|DATABASE)\b/.test(s)) {
      return { severity: "high", reason: "SQL DROP statement" };
    }
    if (/\bTRUNCATE\b/.test(s)) {
      return { severity: "high", reason: "SQL TRUNCATE statement" };
    }
    if (/\bDELETE\s+FROM\b/.test(s) && !/\bWHERE\b/.test(s)) {
      return { severity: "high", reason: "Unscoped DELETE FROM (no WHERE)" };
    }
    if (/\bUPDATE\s+\S+\s+SET\b/.test(s) && !/\bWHERE\b/.test(s)) {
      return { severity: "high", reason: "Unscoped UPDATE (no WHERE)" };
    }
  }

  // 6. db_query: anything other than SELECT/WITH is dangerous
  if (name === "db_query") {
    const q = pickString(input, ["sql", "query"]).trim().toLowerCase();
    if (q && !/^(select|with)\s/i.test(q)) {
      return { severity: "high", reason: "Non-SELECT SQL via db_query" };
    }
  }

  // 7. call_custom_api: destructive HTTP methods need approval
  if (name === "call_custom_api") {
    const method = pickString(input, ["method"]).toUpperCase();
    if (["DELETE", "PUT", "PATCH"].includes(method)) {
      return { severity: "medium", reason: `Destructive HTTP ${method} via custom API` };
    }
  }

  return null;
}

// Stable signature for "approve & don't ask again". Hashes the relevant
// command/path content per tool family so equivalent re-issues match.
export function commandSignature(toolName: string, input: unknown): string {
  let basis = "";
  if (SHELL_TOOL_RE.test(toolName)) {
    basis = pickString(input, ["command", "cmd", "args", "script"]).trim();
  } else if (WRITE_TOOL_RE.test(toolName)) {
    basis = pickString(input, ["path", "file", "filename", "target"]).trim();
  } else {
    basis = pickString(input, ["sql", "query", "statement"]).trim() || toolName;
  }
  // simple normalize: collapse whitespace
  return `${toolName}::${basis.replace(/\s+/g, " ").slice(0, 500)}`;
}
