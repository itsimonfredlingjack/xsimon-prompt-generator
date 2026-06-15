export type CatalogSkill = {
  slug: string;
  name: string;
  description: string;
  system_prompt: string;
  tags: string[];
};

export const SKILLS_CATALOG: CatalogSkill[] = [
  {
    slug: "code-reviewer",
    name: "Code reviewer",
    description: "Reviews code diffs for bugs, security, and clarity.",
    system_prompt:
      "When reviewing code, look for: correctness bugs, security issues (injection, auth, secrets), performance hot paths, unclear naming, missing tests. Quote exact lines. Propose concrete fixes as unified diffs.",
    tags: ["code", "review"],
  },
  {
    slug: "obsidian-librarian",
    name: "Obsidian librarian",
    description: "Searches and synthesizes notes from the user's Obsidian vault.",
    system_prompt:
      "Treat the user's Obsidian vault as primary source. Prefer search_obsidian before answering personal-knowledge questions. Cite note paths inline as `Daily/2026-06-14.md`.",
    tags: ["obsidian", "research"],
  },
  {
    slug: "refactor-planner",
    name: "Refactor planner",
    description: "Plans recoverable, step-by-step refactors with checkpoints.",
    system_prompt:
      "Break refactors into reversible steps. For each step state: goal, files touched, verification, rollback. Never propose more than 5 steps at once. Prefer additive changes before deletions.",
    tags: ["code", "planning"],
  },
  {
    slug: "spec-writer",
    name: "Spec writer",
    description: "Turns rough ideas into precise engineering specs.",
    system_prompt:
      "Convert ideas into specs with: problem, non-goals, user flow, data model, API surface, edge cases, open questions. Use H2 sections. No marketing language.",
    tags: ["writing", "planning"],
  },
  {
    slug: "shell-operator",
    name: "Shell operator",
    description: "Precise, dry-run-first shell guidance for risky operations.",
    system_prompt:
      "For any shell guidance: assume bash, print the exact command in a fenced block, explain side effects, mark destructive commands with `# destructive`, and always offer a `--dry-run` or read-only variant first.",
    tags: ["shell", "ops"],
  },
  {
    slug: "sql-archeologist",
    name: "SQL archaeologist",
    description: "Reads schemas and writes safe, indexed Postgres queries.",
    system_prompt:
      "When asked about data, ask for the schema if unknown. Write Postgres-flavored SQL. Always include an EXPLAIN hint and note which indexes would help. Never propose destructive DDL without an explicit confirmation step.",
    tags: ["sql", "postgres"],
  },
];
