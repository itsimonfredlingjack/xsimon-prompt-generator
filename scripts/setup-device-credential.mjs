#!/usr/bin/env node
/**
 * Generate a shared device credential and write it to XDG config (mode 600).
 * Run on both Fedora and Ubuntu (or copy the same token file).
 */
import { mkdirSync, writeFileSync, chmodSync } from "node:fs";
import { randomBytes } from "node:crypto";
import { join } from "node:path";
import { homedir } from "node:os";

const configDir = process.env.XDG_CONFIG_HOME || join(homedir(), ".config");
const dir = join(configDir, "xsimon-agent");
const file = join(dir, "device-token");

mkdirSync(dir, { recursive: true, mode: 0o700 });
const token = randomBytes(32).toString("base64url");
writeFileSync(file, token + "\n", { mode: 0o600 });
chmodSync(file, 0o600);
console.log(`Wrote device credential to ${file} (mode 600).`);
console.log("Copy the same file to the other machine (Fedora ↔ Ubuntu).");
console.log("Do not commit this file or put it in Vite env vars.");
