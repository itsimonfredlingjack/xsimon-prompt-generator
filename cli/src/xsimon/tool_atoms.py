"""High-value tool atoms for compaction and observation collapse.

Prefer paths, exit codes, commands, and error lines over raw stdout under
memory pressure (section 7 / Claude Code-style compressor bias).
"""

from __future__ import annotations

import json
import re
from typing import Any

# Nonzero / failure-ish statuses we treat as high-value
_FAIL_STATUSES = frozenset(
    {
        "FAILED",
        "ERROR",
        "DENIED",
        "CANCELLED",
        "TIMED_OUT",
        "BLOCKED",
        "PARTIAL",
        "FAILURE",
    }
)

_PATH_KEYS = ("path", "target", "file", "filepath")
_CMD_KEYS = ("command", "argv", "cmd")


def extract_tool_atoms(content: Any) -> dict[str, Any]:
    """Parse a tool-role payload into compact high-value fields.

    Returns keys (all optional except tool/status defaults):
      tool, path, command, status, exit_code, error, high_value, note
    """
    atoms: dict[str, Any] = {
        "tool": "tool",
        "path": "",
        "command": "",
        "status": "UNKNOWN",
        "exit_code": None,
        "error": "",
        "high_value": False,
        "note": "",
        "content_hash": "",
    }
    if content is None:
        return atoms

    data: Any = content
    if isinstance(content, str):
        text = content.strip()
        if not text:
            return atoms
        # Already-collapsed observation
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, TypeError, ValueError):
            # Plain / receipt text — scrape exit= and path-ish tokens
            atoms["note"] = text[:200]
            m = re.search(r"exit[=\s:]+(-?\d+)", text, re.I)
            if m:
                try:
                    atoms["exit_code"] = int(m.group(1))
                except ValueError:
                    pass
            pm = re.search(r"(?:path|file)[=:\s]+(\S+)", text, re.I)
            if pm:
                atoms["path"] = pm.group(1)[:200]
            atoms["high_value"] = _is_high_value(atoms)
            return atoms

    if not isinstance(data, dict):
        atoms["note"] = str(data)[:200]
        return atoms

    # Nested observation dict from prior collapse
    if data.get("truncated_raw") and data.get("observation"):
        obs = str(data["observation"])
        nested = extract_tool_atoms(obs if obs.startswith("{") else json.dumps({"summary": obs}))
        # Prefer scraped observation line as note if nested thin
        if not nested.get("command") and not nested.get("path"):
            nested["note"] = obs[:200]
            # re-scrape exit from observation line
            m = re.search(r"exit[=\s:]+(-?\d+)", obs, re.I)
            if m and nested.get("exit_code") is None:
                try:
                    nested["exit_code"] = int(m.group(1))
                except ValueError:
                    pass
        nested["high_value"] = _is_high_value(nested)
        return nested

    atoms["tool"] = str(data.get("tool") or data.get("name") or "tool")[:64]
    atoms["status"] = str(data.get("status") or atoms["status"])[:64]
    atoms["content_hash"] = str(
        data.get("content_hash") or data.get("hash") or ""
    )[:32]

    for key in _PATH_KEYS:
        if data.get(key):
            atoms["path"] = str(data[key])[:240]
            break
    # list_files / grep may expose paths array
    if not atoms["path"] and isinstance(data.get("paths"), list) and data["paths"]:
        first = data["paths"][0]
        if isinstance(first, dict):
            atoms["path"] = str(first.get("path") or first)[:240]
        else:
            atoms["path"] = str(first)[:240]
        if len(data["paths"]) > 1:
            atoms["path"] = f"{atoms['path']} (+{len(data['paths']) - 1})"

    for key in _CMD_KEYS:
        if key not in data or data[key] in (None, ""):
            continue
        cmd = data[key]
        if isinstance(cmd, list):
            atoms["command"] = " ".join(str(x) for x in cmd)[:160]
        else:
            atoms["command"] = str(cmd).replace("\n", " ")[:160]
        break

    if "exit_code" in data and data["exit_code"] is not None:
        try:
            atoms["exit_code"] = int(data["exit_code"])
        except (TypeError, ValueError):
            atoms["exit_code"] = data["exit_code"]

    atoms["error"] = _first_error_line(data)

    if data.get("summary") and not atoms["command"]:
        atoms["note"] = str(data["summary"])[:200]
    elif data.get("summary") and not atoms["error"]:
        # keep summary snippet only if it looks like failure context
        s = str(data["summary"])
        if any(x in s.upper() for x in ("FAIL", "ERROR", "EXIT=1", "DENIED")):
            atoms["note"] = s[:160]

    atoms["high_value"] = _is_high_value(atoms)
    return atoms


def _first_error_line(data: dict[str, Any]) -> str:
    """Prefer stderr, then failed body, then stdout last line that looks like error."""
    for key in ("stderr", "error", "message", "detail"):
        raw = data.get(key)
        if not raw:
            continue
        text = str(raw).strip()
        if not text:
            continue
        for line in text.splitlines():
            line = line.strip()
            if line:
                return line[:200]
    # stdout: only if exit failed or status failed
    exit_code = data.get("exit_code")
    status = str(data.get("status") or "").upper()
    failed = (isinstance(exit_code, int) and exit_code != 0) or status in _FAIL_STATUSES
    if not failed:
        return ""
    stdout = str(data.get("stdout") or data.get("body") or "").strip()
    if not stdout:
        return ""
    lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
    if not lines:
        return ""
    # Prefer last non-empty (often assertion) or first ERROR-looking
    for ln in lines:
        if re.search(r"(error|fail|traceback|exception|denied)", ln, re.I):
            return ln[:200]
    return lines[-1][:200]


def _is_high_value(atoms: dict[str, Any]) -> bool:
    if atoms.get("path"):
        return True
    if atoms.get("error"):
        return True
    code = atoms.get("exit_code")
    if isinstance(code, int) and code != 0:
        return True
    status = str(atoms.get("status") or "").upper()
    if status in _FAIL_STATUSES:
        return True
    if atoms.get("command"):
        return True
    return False


def format_tool_receipt(atoms: dict[str, Any]) -> str:
    """Multi-line compact receipt — paths/exit/cmd/error first, no raw stdout."""
    lines = ["[tool receipt]"]
    lines.append(f"tool={atoms.get('tool') or 'tool'}")
    path = atoms.get("path") or ""
    if path:
        lines.append(f"path={path}")
    cmd = atoms.get("command") or ""
    if cmd:
        lines.append(f"command={cmd}")
    lines.append(f"status={atoms.get('status') or 'UNKNOWN'}")
    if atoms.get("exit_code") is not None:
        lines.append(f"exit_code={atoms['exit_code']}")
    err = atoms.get("error") or ""
    if err:
        lines.append(f"error={err}")
    note = atoms.get("note") or ""
    if note and note not in {cmd, err, path}:
        lines.append(f"note={note[:160]}")
    ch = atoms.get("content_hash") or ""
    if ch:
        lines.append(f"content_hash={ch}")
    return "\n".join(lines)


def format_tool_observation(atoms: dict[str, Any]) -> str:
    """Single-line observation for collapsed tool messages."""
    parts: list[str] = []
    if atoms.get("exit_code") is not None:
        parts.append(f"exit={atoms['exit_code']}")
    status = str(atoms.get("status") or "")
    if status and status not in {"UNKNOWN", "SUCCESS", "success", "ok", "OK"}:
        parts.append(status)
    elif status in {"SUCCESS", "success"} and atoms.get("exit_code") is None:
        parts.append("ok")
    tool = atoms.get("tool") or ""
    if tool and tool != "tool":
        parts.append(tool)
    if atoms.get("path"):
        parts.append(f"path={atoms['path']}")
    if atoms.get("command"):
        parts.append(str(atoms["command"])[:120])
    if atoms.get("error"):
        parts.append(str(atoms["error"])[:160])
    elif atoms.get("note"):
        parts.append(str(atoms["note"])[:120])
    if not parts:
        return "(empty)"
    return " · ".join(parts)[:400]


def collect_atoms_from_messages(
    messages: list[dict[str, Any]],
    *,
    max_paths: int = 16,
    max_errors: int = 8,
    max_commands: int = 6,
) -> dict[str, list[str]]:
    """Scan tool messages for durable atoms (for summary enrichment)."""
    paths: list[str] = []
    errors: list[str] = []
    commands: list[str] = []
    seen_p: set[str] = set()
    seen_e: set[str] = set()
    seen_c: set[str] = set()

    for m in messages:
        if m.get("role") != "tool":
            continue
        atoms = extract_tool_atoms(m.get("content"))
        p = str(atoms.get("path") or "").strip()
        if p and p not in seen_p:
            seen_p.add(p)
            paths.append(p)
        e = str(atoms.get("error") or "").strip()
        if not e and isinstance(atoms.get("exit_code"), int) and atoms["exit_code"] != 0:
            detail = atoms.get("command") or atoms.get("tool") or ""
            e = f"exit={atoms['exit_code']} {detail}".strip()
        if e and e not in seen_e:
            seen_e.add(e)
            errors.append(e[:200])
        c = str(atoms.get("command") or "").strip()
        if c and c not in seen_c:
            seen_c.add(c)
            commands.append(c[:160])

    return {
        "paths": paths[-max_paths:],
        "errors": errors[-max_errors:],
        "commands": commands[-max_commands:],
    }
