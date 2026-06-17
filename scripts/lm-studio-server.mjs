import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";

const home = process.env.USERPROFILE ?? process.env.HOME ?? "";
const candidates = [
  process.env.LMS_BIN,
  join(home, ".lmstudio", "bin", "lms.exe"),
  join(home, ".lmstudio", "bin", "lms"),
  "lms",
].filter(Boolean);

const lms = candidates.find((c) => c === "lms" || existsSync(c)) ?? "lms";
const child = spawn(lms, ["server", "start", "-p", "1234", "--cors"], {
  stdio: "inherit",
  shell: lms === "lms",
});

child.on("exit", (code) => process.exit(code ?? 0));