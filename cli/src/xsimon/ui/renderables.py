"""Presentation-neutral → plain-text rendering helpers (no stored ANSI)."""

from __future__ import annotations

import os
import re
from typing import Any

from xsimon.ui.state import ItemKind, ScrollItem, UIState

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\].*?\x07|\x1b[PX^_].*?\x1b\\")


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def use_color(*, environ: dict[str, str] | None = None) -> bool:
    env = environ if environ is not None else os.environ
    if env.get("NO_COLOR") is not None:
        return False
    if env.get("FORCE_COLOR", "").lower() in {"1", "true", "yes"}:
        return True
    return True


def use_unicode(*, environ: dict[str, str] | None = None, enabled: bool = True) -> bool:
    if not enabled:
        return False
    env = environ if environ is not None else os.environ
    if env.get("XSIMON_ASCII", "").lower() in {"1", "true", "yes"}:
        return False
    return True


def _sym(unicode: bool, fancy: str, plain: str) -> str:
    return fancy if unicode else plain


def status_line(state: UIState, *, unicode: bool = True) -> str:
    parts = [state.status.value]
    meta = state.status_meta
    if meta.get("round") is not None:
        mx = meta.get("max_rounds")
        if mx is not None:
            parts.append(f"round {meta['round']}/{mx}")
        else:
            parts.append(f"round {meta['round']}")
    if meta.get("tools") is not None:
        parts.append(f"tools {meta['tools']}")
    if meta.get("elapsed") is not None:
        try:
            parts.append(f"{float(meta['elapsed']):.1f}s")
        except (TypeError, ValueError):
            pass
    mode = state.mode
    model = state.model_label or ""
    right = " · ".join(p for p in [model, mode] if p)
    left = " · ".join(parts)
    if right:
        return f"{left}    {right}"
    return left


def format_scroll_item(item: ScrollItem, *, unicode: bool = True) -> str:
    if item.kind is ItemKind.USER:
        mark = _sym(unicode, "┌ User", "[User]")
        return f"{mark}\n{item.body}"
    if item.kind is ItemKind.ASSISTANT:
        mark = _sym(unicode, "◈", "*")
        prefix = f"{mark} Assistant"
        if item.status == "cancelled":
            prefix += " (cancelled)"
        return f"{prefix}\n{item.body}" if item.body else prefix
    if item.kind is ItemKind.TOOL:
        if item.status == "success":
            mark = _sym(unicode, "✓", "+")
        elif item.status in {"failed", "denied"}:
            mark = _sym(unicode, "✗", "x")
        else:
            mark = _sym(unicode, "●", "*")
        line = f"{mark} {item.title}"
        if item.body:
            line += f" · {item.body}"
        return line
    if item.kind is ItemKind.MUTATION:
        mark = _sym(unicode, "◆", "#")
        return f"{mark} {item.title} · {item.body or item.status}"
    if item.kind is ItemKind.COMMAND:
        if item.status == "success":
            mark = _sym(unicode, "✓", "+")
        elif item.status == "cancelled":
            mark = _sym(unicode, "⊘", "!")
        elif item.status in {"failed", "denied"}:
            mark = _sym(unicode, "✗", "x")
        else:
            mark = _sym(unicode, "▶", ">")
        return f"{mark} {item.title} · {item.body}"
    if item.kind is ItemKind.ERROR:
        return f"error: {item.body or item.title}"
    return item.body or item.title


def format_live(state: UIState, *, unicode: bool = True) -> str | None:
    live = state.live
    if live is None:
        return None
    mark = _sym(unicode, "◈", "*")
    lines = [f"{mark} {live.title}"]
    if live.body and live.kind in {"mutation", "command", "assistant"}:
        # Cap live body for display
        body = live.body
        if len(body) > 4000:
            body = body[:2000] + "\n…\n" + body[-1500:]
        lines.append(body)
    if live.stdout:
        lines.append("--- stdout ---")
        out = live.stdout
        if len(out) > 2000:
            out = out[:800] + "\n…\n" + out[-800:]
        lines.append(out.rstrip("\n"))
    if live.stderr:
        lines.append("--- stderr ---")
        err = live.stderr
        if len(err) > 1000:
            err = err[:400] + "\n…\n" + err[-400:]
        lines.append(err.rstrip("\n"))
    return "\n".join(lines)


def format_diff_view(
    *,
    operation: str,
    path: str,
    before_hash: str | None,
    after_hash: str | None,
    diff: str,
    approval_state: str = "",
) -> str:
    """First-class diff presentation without relying solely on color."""
    lines = [
        f"operation: {operation}",
        f"path:      {path}",
        f"before:    {before_hash or '(new file)'}",
        f"after:     {after_hash or '(n/a)'}",
    ]
    if approval_state:
        lines.append(f"state:     {approval_state}")
    lines.append("--- diff ---")
    for line in (diff or "").splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            lines.append(f"[+] {line[1:]}")
        elif line.startswith("-") and not line.startswith("---"):
            lines.append(f"[-] {line[1:]}")
        else:
            lines.append(f"    {line}")
    lines.append("--- end diff ---")
    return "\n".join(lines)


def format_command_view(
    *,
    argv: list[str] | tuple[str, ...],
    cwd: str,
    timeout: int | float,
    classification: str,
    permission_state: str = "",
    stdout: str = "",
    stderr: str = "",
    exit_code: int | None = None,
    elapsed: float | None = None,
    truncated: bool = False,
    validation: str = "",
    phase: str = "preview",
    sandbox_lines: list[str] | None = None,
    sandboxed: bool | None = None,
    sandbox_backend: str = "",
) -> str:
    lines = [
        f"argv:     {list(argv)!r}",
        f"cwd:      {cwd}",
        f"timeout:  {timeout}s",
        f"class:    {classification}",
        f"phase:    {phase}",
    ]
    if permission_state:
        lines.append(f"permission: {permission_state}")
    if sandbox_lines:
        lines.extend(sandbox_lines)
    elif sandboxed is not None:
        if sandboxed:
            lines.append(f"sandbox:  yes ({sandbox_backend or 'backend'})")
        else:
            lines.append(f"sandbox:  no ({sandbox_backend or 'host'})")
    if exit_code is not None:
        lines.append(f"exit:     {exit_code}")
    if elapsed is not None:
        lines.append(f"elapsed:  {elapsed:.2f}s")
    if truncated:
        lines.append("output:   truncated")
    if validation:
        lines.append(f"validation: {validation}")
    if stdout:
        lines.append("--- stdout ---")
        lines.append(stdout.rstrip("\n"))
    if stderr:
        lines.append("--- stderr ---")
        lines.append(stderr.rstrip("\n"))
    return "\n".join(lines)


def shortcuts_help(*, unicode: bool = True) -> str:
    return """Keyboard shortcuts:
  Ctrl+C        cancel active model/tool/command, or exit when idle
  Ctrl+X then H help (this text)
  Ctrl+X then M toggle agent/chat mode (idle only)
  Ctrl+X then D show latest mutation diff
  Ctrl+X then U undo latest eligible mutation
  Ctrl+X then Q quit while idle

Slash commands:
  /help   /health   /diff   /undo   /mode [agent|chat]   /quit
"""


def format_status_banner(state: UIState, **_extra: Any) -> str:
    return status_line(state)
