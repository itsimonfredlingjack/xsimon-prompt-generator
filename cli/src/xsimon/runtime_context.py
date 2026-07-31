"""Runtime context header, observation collapse, and run_log helpers (section 5).

Harness-owned — never free-form model STATE fiction.
"""

from __future__ import annotations

import json
import time
from typing import Any

from xsimon.events import EventLedger
from xsimon.tool_atoms import extract_tool_atoms, format_tool_observation

# Collapse long tool payloads every N tool rounds or when content exceeds this
DEFAULT_COLLAPSE_EVERY_N = 5
DEFAULT_MAX_TOOL_CHARS = 900
DEFAULT_KEEP_RECENT_TOOLS = 2
DEFAULT_RECENT_SHELL = 3
# High-value failures (nonzero exit / errors) get a slightly higher keep threshold
# so the error line is less likely to be collapsed away mid-turn.
DEFAULT_HIGH_VALUE_MAX_CHARS = 1400


def build_runtime_context_block(
    *,
    workspace: str,
    profile: str = "coding",
    ledger: EventLedger | None = None,
    max_shell: int = DEFAULT_RECENT_SHELL,
    extra_lines: list[str] | None = None,
) -> str:
    """Short always-on block: cwd/workspace, profile, last shell receipts."""
    lines = [
        "## Runtime context",
        f"- workspace: {workspace}",
        f"- profile: {profile}",
    ]
    recent = recent_shell_lines(ledger, limit=max_shell) if ledger is not None else []
    if recent:
        lines.append("- recent shell:")
        for r in recent:
            lines.append(f"  - {r}")
    else:
        lines.append("- recent shell: (none yet)")
    if extra_lines:
        for el in extra_lines:
            if el:
                lines.append(f"- {el}")
    return "\n".join(lines) + "\n"


def recent_shell_lines(
    ledger: EventLedger | None,
    *,
    limit: int = DEFAULT_RECENT_SHELL,
) -> list[str]:
    """One-line summaries of recent shell/validation outcomes from the ledger."""
    if ledger is None or limit <= 0:
        return []
    found: list[str] = []
    interesting = {
        "validation.completed",
        "command.failed",
        "command.timed_out",
        "command.completed",
        "tool.completed",
        "tool.failed",
    }
    for ev in reversed(list(ledger.all())):
        kind = ev.kind
        if kind not in interesting:
            continue
        data = ev.data or {}
        if kind in {"tool.completed", "tool.failed"} and data.get("tool") not in {
            None,
            "shell",
            "",
        }:
            if data.get("tool") != "shell":
                continue

        cmd = data.get("command") or data.get("argv") or data.get("summary") or ""
        if isinstance(cmd, list):
            cmd = " ".join(str(x) for x in cmd)
        cmd = str(cmd).replace("\n", " ")[:120]
        code = data.get("exit_code")
        if code is None and "exit=" in str(data.get("summary") or ""):
            s = str(data.get("summary") or "")
            try:
                part = s.split("exit=", 1)[1].split()[0]
                code = int(part.rstrip(","))
            except (IndexError, ValueError):
                code = "?"
        if not cmd and code is None:
            continue
        line = f"exit={code if code is not None else '?'} · {cmd or '(cmd)'}"
        found.append(line)
        if len(found) >= limit:
            break
    found.reverse()
    return found


def collapse_old_tool_messages(
    messages: list[dict[str, Any]],
    *,
    keep_recent: int = DEFAULT_KEEP_RECENT_TOOLS,
    max_chars: int = DEFAULT_MAX_TOOL_CHARS,
    high_value_max_chars: int = DEFAULT_HIGH_VALUE_MAX_CHARS,
    force: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """Replace long older tool-role payloads with tight observation JSON.

    Always keeps the last ``keep_recent`` tool messages intact.
    Collapsed observations prefer path / exit / command / error over stdout.
    High-value failures tolerate a slightly larger payload before collapse.
    Returns (new_messages, n_collapsed).
    """
    tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    if not tool_indices:
        return messages, 0

    protect = set(tool_indices[-keep_recent:]) if keep_recent > 0 else set()
    out = [dict(m) for m in messages]
    collapsed = 0
    for i in tool_indices:
        content = str(out[i].get("content") or "")
        atoms = extract_tool_atoms(content)
        limit = high_value_max_chars if atoms.get("high_value") else max_chars
        if i in protect and not force:
            # Still collapse protected if extremely long
            if len(content) <= max(limit, max_chars) * 3:
                continue
        if len(content) <= limit:
            continue
        obs = _observation_from_tool_content(content)
        out[i]["content"] = json.dumps(
            {
                "observation": obs,
                "truncated_raw": True,
                "original_chars": len(content),
                "atoms": {
                    k: atoms.get(k)
                    for k in ("tool", "path", "command", "status", "exit_code", "error")
                    if atoms.get(k) not in (None, "", "UNKNOWN", "tool")
                },
            },
            ensure_ascii=False,
        )
        collapsed += 1
    return out, collapsed


def should_collapse_by_turns(
    tool_calls_executed: int, *, every_n: int = DEFAULT_COLLAPSE_EVERY_N
) -> bool:
    if every_n <= 0:
        return False
    return tool_calls_executed > 0 and tool_calls_executed % every_n == 0


def _observation_from_tool_content(content: str) -> str:
    """Atom-biased one-line observation from tool JSON or text."""
    content = (content or "").strip()
    if not content:
        return "(empty)"
    try:
        data = json.loads(content)
        if isinstance(data, dict) and data.get("observation") and data.get("truncated_raw"):
            return str(data["observation"])[:400]
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    return format_tool_observation(extract_tool_atoms(content))


def append_run_log(
    capsule: dict[str, Any] | None,
    *,
    goal: str,
    tool_calls: int,
    verified: bool,
    rounds: int = 0,
    reason: str = "",
    max_entries: int = 20,
) -> dict[str, Any]:
    """Append a compact goal→actions→verification entry to the state capsule."""
    cap = dict(capsule or {})
    log = list(cap.get("run_log") or [])
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "goal": (goal or "")[:300],
        "tools": tool_calls,
        "rounds": rounds,
        "verified": verified,
        "reason": (reason or "")[:80],
    }
    log.append(entry)
    if len(log) > max_entries:
        log = log[-max_entries:]
    cap["run_log"] = log
    cap["last_run"] = entry
    return cap


def inject_runtime_context_into_system(
    messages: list[dict[str, Any]],
    block: str,
) -> list[dict[str, Any]]:
    """Append or replace Runtime context section on the first system message."""
    if not block.strip():
        return messages
    out = [dict(m) for m in messages]
    marker = "## Runtime context"
    for i, m in enumerate(out):
        if m.get("role") != "system":
            continue
        content = str(m.get("content") or "")
        if marker in content:
            # Replace existing block from marker to end or next ##
            pre, _, rest = content.partition(marker)
            # drop old block until next top-level ## or end
            lines = rest.splitlines()
            # first line is header leftover
            j = 1
            while j < len(lines):
                if lines[j].startswith("## ") and not lines[j].startswith("## Runtime"):
                    break
                j += 1
            tail = "\n".join(lines[j:]).lstrip("\n")
            content = pre.rstrip() + "\n\n" + block.strip() + ("\n\n" + tail if tail else "\n")
        else:
            content = content.rstrip() + "\n\n" + block.strip() + "\n"
        out[i]["content"] = content
        return out
    # No system message — prepend
    return [{"role": "system", "content": block}] + out
