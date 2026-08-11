/** XDG-style paths for the local xsimon Prompt Generator backend. */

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

/**
 * Device credential file (Ubuntu backend + Fedora desktop share the same relative path).
 * Own directory — not shared with xsimon-agent — so both apps can coexist.
 * Override with XSIMON_DEVICE_TOKEN_FILE if needed; avoid exporting it globally when
 * both apps run on the same machine.
 */
export function deviceTokenPath(): string {
  const override = Deno.env.get("XSIMON_DEVICE_TOKEN_FILE");
  if (override) return override;
  return join(xdgConfigHome(), "xsimon-prompt-generator", "device-token");
}

/** Durable SQLite database directory (isolated from xsimon-agent). */
export function databaseDir(): string {
  const override = Deno.env.get("XSIMON_DATA_DIR");
  if (override) return override;
  return join(xdgDataHome(), "xsimon-prompt-generator");
}

export function databasePath(): string {
  const override = Deno.env.get("XSIMON_DB_PATH");
  if (override) return override;
  return join(databaseDir(), "xsimon.db");
}

export const LOCAL_USER_ID = "local";
