/**
 * Local Supabase functions runner without Docker.
 * Spawns each edge function on its own port and proxies /functions/v1/* on 54321.
 */
import { spawn } from "node:child_process";
import { createServer, request as httpRequest } from "node:http";
import { readFileSync, existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = join(__dirname, "..");
const envFile = join(root, "supabase", "functions", ".env.local");
const functionsDir = join(root, "supabase", "functions");

const FUNCTIONS = [
  "chat",
  "memory-extract",
  "mcp-test",
  "plan-decision",
  "storage-watch",
  "tool-approval",
  "transcribe",
];

const PROXY_PORT = 54321;
const BASE_PORT = 54331;
const PROXY_URL = `http://127.0.0.1:${PROXY_PORT}/functions/v1/chat`;

function loadEnvFile(path) {
  if (!existsSync(path)) return {};
  const env = {};
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const idx = trimmed.indexOf("=");
    if (idx === -1) continue;
    const key = trimmed.slice(0, idx).trim();
    let value = trimmed.slice(idx + 1).trim();
    if (
      (value.startsWith('"') && value.endsWith('"')) ||
      (value.startsWith("'") && value.endsWith("'"))
    ) {
      value = value.slice(1, -1);
    }
    env[key] = value;
  }
  return env;
}

function resolveDeno() {
  const home = process.env.USERPROFILE ?? process.env.HOME ?? "";
  const candidates = [
    process.env.DENO_BIN,
    join(home, ".lmstudio", ".internal", "utils", "deno.exe"),
    join(home, ".deno", "bin", "deno.exe"),
    "deno",
  ].filter(Boolean);

  for (const c of candidates) {
    if (c === "deno" || existsSync(c)) return c;
  }
  return "npx";
}

function probeProxy() {
  return new Promise((resolve) => {
    const req = httpRequest(
      PROXY_URL,
      {
        method: "POST",
        timeout: 3000,
        headers: { "Content-Type": "application/json" },
      },
      (res) => {
        res.resume();
        // 401 = chat handler alive; 200 = OPTIONS-style success
        resolve(res.statusCode === 401 || res.statusCode === 200);
      },
    );
    req.write("{}");
    req.end();
    req.on("error", () => resolve(false));
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
  });
}

async function waitForProxy(maxMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < maxMs) {
    if (await probeProxy()) return true;
    await new Promise((r) => setTimeout(r, 500));
  }
  return false;
}

const sharedEnv = loadEnvFile(envFile);
const denoBin = resolveDeno();
const children = [];
let routes = [];

function startFunction(name, port) {
  const entry = join(functionsDir, name, "index.ts");
  const denoConfig = join(functionsDir, "deno.json");
  const args =
    denoBin === "npx"
      ? [
          "--yes",
          "deno@2",
          "run",
          "-A",
          "--node-modules-dir=auto",
          `--config=${denoConfig}`,
          `--env-file=${envFile}`,
          entry,
        ]
      : ["run", "-A", "--node-modules-dir=auto", `--config=${denoConfig}`, `--env-file=${envFile}`, entry];

  const child = spawn(denoBin, args, {
    cwd: root,
    env: { ...process.env, ...sharedEnv, PORT: String(port) },
    stdio: ["ignore", "pipe", "pipe"],
    shell: denoBin === "npx",
  });

  child.stdout.on("data", (buf) => process.stdout.write(`[${name}] ${buf}`));
  child.stderr.on("data", (buf) => process.stderr.write(`[${name}] ${buf}`));
  child.on("exit", (code) => console.error(`[${name}] exited with code ${code ?? "?"}`));

  children.push(child);
  return { name, port };
}

function shutdown() {
  for (const child of children) child.kill("SIGTERM");
  process.exit(0);
}
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);

if (await waitForProxy(3000)) {
  console.log(`Local functions already running at http://127.0.0.1:${PROXY_PORT}/functions/v1`);
  console.log("To restart: npm run functions:stop && npm run functions:serve");
  process.exit(0);
}

const server = createServer((req, res) => {
  const url = new URL(req.url ?? "/", `http://127.0.0.1:${PROXY_PORT}`);
  const match = url.pathname.match(/^\/functions\/v1\/([^/]+)\/?$/);
  if (!match) {
    res.writeHead(404, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ error: "Not found" }));
    return;
  }

  const fn = match[1];
  const route = routes.find((r) => r.name === fn);
  if (!route) {
    res.writeHead(404, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ error: `Unknown function: ${fn}` }));
    return;
  }

  const targetPath = url.pathname.replace(`/functions/v1/${fn}`, "") || "/";
  const target = `http://127.0.0.1:${route.port}${targetPath}${url.search}`;

  const upstream = httpRequest(
    target,
    {
      method: req.method,
      headers: {
        ...req.headers,
        host: `127.0.0.1:${route.port}`,
      },
    },
    (upstreamRes) => {
      res.writeHead(upstreamRes.statusCode ?? 502, upstreamRes.headers);
      upstreamRes.pipe(res);
    },
  );

  upstream.on("error", (err) => {
    res.writeHead(502, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ error: `Upstream ${fn} unavailable: ${err.message}` }));
  });
  req.pipe(upstream);
});

try {
  await new Promise((resolve, reject) => {
    server.listen(PROXY_PORT, "127.0.0.1", resolve);
    server.once("error", reject);
  });
} catch (err) {
  if (err.code === "EADDRINUSE") {
    console.log(`Port ${PROXY_PORT} in use — waiting for existing server...`);
    if (await waitForProxy(15000)) {
      console.log(`Local functions already running at http://127.0.0.1:${PROXY_PORT}/functions/v1`);
      console.log("To restart: npm run functions:stop && npm run functions:serve");
      process.exit(0);
    }
    console.error(`Port ${PROXY_PORT} is in use but the proxy is not responding.`);
    console.error("Run: npm run functions:stop");
    console.error("Then: npm run functions:serve");
    process.exit(1);
  }
  throw err;
}

routes = FUNCTIONS.map((name, i) => startFunction(name, BASE_PORT + i));

console.log(`Local functions proxy: http://127.0.0.1:${PROXY_PORT}/functions/v1`);
for (const r of routes) {
  console.log(`  ${r.name} -> http://127.0.0.1:${r.port}`);
}