/** XDG-style paths for the local xsimon Agent backend. */

import { join } from "node:path";
import { homedir } from "node:os";

export function xdgConfigHome(): string {
  return Deno.env.get("XDG_CONFIG_HOME") ?? join(homedir(), ".config");
}

export function xdgDataHome(): string {
  return Deno.env.get("XDG_DATA_HOME") ?? join(homedir(), ".local", "share");
}

export function xdgStateHome(): string {
  return Deno.env.get("XDG_STATE_HOME") ?? join(homedir(), ".local", "state");
}

/** Device credential file (Ubuntu backend + Fedora desktop share the same relative path). */
export function deviceTokenPath(): string {
  const override = Deno.env.get("XSIMON_DEVICE_TOKEN_FILE");
  if (override) return override;
  return join(xdgConfigHome(), "xsimon-agent", "device-token");
}

/** Durable SQLite database directory. */
export function databaseDir(): string {
  const override = Deno.env.get("XSIMON_DATA_DIR");
  if (override) return override;
  return join(xdgDataHome(), "xsimon-agent");
}

export function databasePath(): string {
  const override = Deno.env.get("XSIMON_DB_PATH");
  if (override) return override;
  return join(databaseDir(), "xsimon.db");
}

export const LOCAL_USER_ID = "local";
