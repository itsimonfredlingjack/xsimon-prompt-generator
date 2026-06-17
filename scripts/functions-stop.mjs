import { execSync } from "node:child_process";

const PORTS = [54321, 54331, 54332, 54333, 54334, 54335, 54336, 54337];

function killOnPortsWindows() {
  const out = execSync("netstat -ano -p tcp", { encoding: "utf8" });
  const pids = new Set();
  for (const line of out.split(/\r?\n/)) {
    if (!line.includes("LISTENING")) continue;
    for (const port of PORTS) {
      if (line.includes(`:${port} `) || line.endsWith(`:${port}`)) {
        const pid = Number(line.trim().split(/\s+/).at(-1));
        if (pid > 0) pids.add(pid);
      }
    }
  }
  for (const pid of pids) {
    try {
      execSync(`taskkill /PID ${pid} /F`, { stdio: "ignore" });
      console.log(`Stopped PID ${pid}`);
    } catch {
      // already gone
    }
  }
  if (pids.size === 0) console.log("No local functions processes found.");
}

killOnPortsWindows();