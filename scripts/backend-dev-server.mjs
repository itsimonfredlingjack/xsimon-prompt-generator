/**
 * Start the local xsimon Prompt Generator backend (Deno + SQLite).
 * Replaces the multi-process Supabase functions proxy.
 */
import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { request as httpRequest } from "node:http";
import { homedir } from "node:os";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = join(__dirname, "..");
const backendDir = join(root, "backend");
const envFile = join(backendDir, ".env.local");
const PORT = Number(process.env.PORT || 54322);

function resolveDeno() {
  const home = process.env.HOME ?? homedir();
  const candidates = [
    process.env.DENO_BIN,
    join(home, ".local", "bin", "deno"),
    join(home, ".deno", "bin", "deno"),
    "deno",
  ].filter(Boolean);
  for (const c of candidates) {
    if (c === "deno" || existsSync(c)) return c;
  }
  return "npx";
}

function probe() {
  return new Promise((resolve) => {
    const req = httpRequest(
      `http://127.0.0.1:${PORT}/health`,
      { method: "GET", timeout: 2000 },
      (res) => {
        res.resume();
        resolve(res.statusCode === 200);
      },
    );
    req.on("error", () => resolve(false));
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
    req.end();
  });
}

if (await probe()) {
  console.log(`Backend already running at http://127.0.0.1:${PORT}`);
  process.exit(0);
}

const denoBin = resolveDeno();
const entry = join(backendDir, "src", "server.ts");
const config = join(backendDir, "deno.json");
const args =
  denoBin === "npx"
    ? ["--yes", "deno@2", "run", "-A", "--node-modules-dir=auto", `--config=${config}`, entry]
    : ["run", "-A", "--node-modules-dir=auto", `--config=${config}`, entry];

if (existsSync(envFile)) {
  // Deno loads via --env-file when available; also pass path via env
  if (denoBin !== "npx") {
    args.splice(1, 0, `--env-file=${envFile}`);
  } else {
    args.splice(4, 0, `--env-file=${envFile}`);
  }
}

console.log(`Starting xsimon-prompt-generator backend with ${denoBin}...`);
const child = spawn(denoBin, args, {
  cwd: backendDir,
  env: { ...process.env, PORT: String(PORT) },
  stdio: "inherit",
  shell: denoBin === "npx",
});

const shutdown = () => {
  child.kill("SIGTERM");
  process.exit(0);
};
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);

child.on("exit", (code) => process.exit(code ?? 1));
