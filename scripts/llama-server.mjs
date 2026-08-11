#!/usr/bin/env node
/**
 * llama-server runs on the Ubuntu host (not started from Fedora).
 * This script only checks reachability of the OpenAI-compatible /v1 endpoint
 * through whatever tunnel/local bind you already have.
 */
import { spawn } from "node:child_process";

const base = (process.env.LLAMA_SERVER_BASE_URL || "http://127.0.0.1:8000/v1").replace(
  /\/$/,
  "",
);
const url = `${base}/models`;

console.log(`Checking llama-server at ${url} …`);
const child = spawn("curl", ["-sf", url], { stdio: "inherit" });
child.on("exit", (code) => {
  if (code === 0) {
    console.log("llama-server reachable.");
  } else {
    console.error(
      "llama-server not reachable from this machine. It should already be running on Ubuntu at :8000.",
    );
  }
  process.exit(code ?? 1);
});
