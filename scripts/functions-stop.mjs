import { execSync } from "node:child_process";

const patterns = [
  "backend/src/server.ts",
  "scripts/backend-dev-server.mjs",
  "scripts/functions-dev-server.mjs",
  "supabase/functions",
];

for (const p of patterns) {
  try {
    execSync(`pkill -f ${JSON.stringify(p)} || true`, { stdio: "inherit", shell: "/bin/bash" });
  } catch {
    /* ignore */
  }
}
console.log("Stopped local backend processes (if any).");
