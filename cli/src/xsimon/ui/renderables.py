"""Signal Console rendering helpers — plain text / style fragments (no stored ANSI)."""

from __future__ import annotations

import os
import re
import time
from typing import Any

from xsimon.ui.cells import RENDERER_VERSION, Cell, CellKind, CellStatus
from xsimon.ui.state import ItemKind, ScrollItem, UIState
from xsimon.ui.symbols import get_symbols
from xsimon.ui.syntax import (
    finalize_markdown_display,
    highlight_diff_lines,
    render_assistant_streaming,
    sanitize_text,
)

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
    """Footer-oriented status summary (no cache metrics)."""
    from xsimon.ui.state import StatusState

    sym = get_symbols(unicode=unicode)
    st = state.status
    mark = sym.ready

    if st is StatusState.AWAITING_APPROVAL:
        mark = sym.decision
    elif st in {StatusState.FAILED, StatusState.OFFLINE}:
        mark = sym.failed
    elif st is StatusState.IDLE:
        mark = sym.ready
    elif st is StatusState.CANCELLING:
        mark = sym.failed
    else:
        mark = sym.active

    parts = [f"{mark} {st.value}"]
    meta = state.status_meta
    if meta.get("round") is not None:
        mx = meta.get("max_rounds")
        if mx is not None:
            parts.append(f"round {meta['round']}/{mx}")
        else:
            parts.append(f"round {meta['round']}")
    if meta.get("tools") is not None:
        parts.append(f"tools {meta['tools']}")
    if meta.get("ctx"):
        parts.append(str(meta["ctx"]))
    if meta.get("elapsed") is not None:
        try:
            parts.append(f"{float(meta['elapsed']):.1f}s")
        except (TypeError, ValueError):
            pass
    mode = state.mode
    right_parts = [mode]
    if meta.get("sandbox"):
        right_parts.append(str(meta["sandbox"]))
    right = " · ".join(right_parts)
    left = " · ".join(parts)
    if right:
        return f"{left}    {right}"
    return left


def format_footer(state: UIState, *, unicode: bool = True) -> str:
    """Legacy footer; interactive shell prefers format_shell_footer."""
    from xsimon.ui.shell import format_shell_footer, is_home_state

    return format_shell_footer(state, unicode=unicode, home=is_home_state(state))


def _ts(cell: Cell, *, show: bool) -> str:
    if not show:
        return ""
    try:
        return time.strftime("%H:%M", time.localtime(cell.created_at))
    except Exception:
        return ""


# prompt_toolkit FormattedText fragment: (style_class, text)
StyleFrag = tuple[str, str]


def fragments_to_text(fragments: list[StyleFrag]) -> str:
    """Join fragment text (styles ignored) — parity with plain renderers."""
    return "".join(text for _style, text in fragments)


def _frag_lines(parts: list[tuple[str, str]]) -> list[StyleFrag]:
    """Build fragments from (style, line_without_newline) pairs, joined by \\n."""
    if not parts:
        return [("", "")]
    out: list[StyleFrag] = []
    for i, (style, line) in enumerate(parts):
        if i:
            out.append(("", "\n"))
        out.append((style, line))
    return out


def _diff_detail_parts(detail: str) -> list[tuple[str, str]]:
    parts: list[tuple[str, str]] = []
    for dl in detail.splitlines():
        if dl.startswith("+") and not dl.startswith("+++"):
            parts.append(("class:diff.added", f"  [+] {dl[1:]}"))
        elif dl.startswith("-") and not dl.startswith("---"):
            parts.append(("class:diff.removed", f"  [-] {dl[1:]}"))
        else:
            parts.append(("class:diff.context", f"      {dl}"))
    return parts


def format_cell_fragments(
    cell: Cell,
    *,
    unicode: bool = True,
    density: str = "comfortable",
    selected: bool = False,
    finalize_syntax: bool = True,
    color: bool = True,  # reserved; styles applied by prompt_toolkit theme
    show_timestamps: bool = True,
) -> list[StyleFrag]:
    """Render one cell as semantic style fragments (no stored ANSI).

    Style class names match ``ThemeTokens.to_style_dict`` keys with ``class:``
    prefix. Plain text via :func:`fragments_to_text` matches :func:`format_cell`.
    """
    _ = color  # theme mono/color decided by Application Style, not here
    sym = get_symbols(unicode=unicode)
    compact = density == "compact"
    sel = " ›" if selected else ""
    lines: list[tuple[str, str]] = []  # (style, line)

    if cell.kind is CellKind.USER_TASK:
        ts = _ts(cell, show=show_timestamps)
        head = "user  task"
        if ts:
            head += f" · {ts}"
        head += sel
        lines.append(("class:text.muted", head))
        body = sanitize_text(cell.body or "")
        for bl in body.splitlines() or [""]:
            lines.append(("class:text.primary", f"  {bl}"))
        return _frag_lines(lines)

    if cell.kind is CellKind.ASSISTANT_RESPONSE:
        body = cell.body or ""
        if cell.status is CellStatus.ACTIVE:
            body = render_assistant_streaming(body)
            if body:
                lines.append(("class:brand", f"xsimon  streaming{sel}"))
                for bl in body.splitlines() or [""]:
                    lines.append(("class:text.primary", bl))
            else:
                lines.append(
                    ("class:accent", f"{sym.active} xsimon  thinking…{sel}")
                )
        else:
            if finalize_syntax:
                body = finalize_markdown_display(body, color=False)
            body = sanitize_text(body)
            if cell.status is CellStatus.CANCELLED:
                lines.append(("class:status.error", f"{sym.failed} xsimon{sel}"))
            else:
                lines.append(("class:brand", f"xsimon{sel}"))
            if body:
                for bl in body.splitlines() or [""]:
                    lines.append(("class:text.primary", bl))
            if cell.status is CellStatus.CANCELLED:
                lines.append(("class:status.error", f"{sym.failed} cancelled"))
        return _frag_lines(lines)

    if cell.kind is CellKind.TOOL_GROUP:
        title = cell.title or "Working"
        if cell.status is CellStatus.ACTIVE:
            head = f"{sym.active} tool timeline · {title}{sel}"
            head_style = "class:accent"
        elif cell.status is CellStatus.FAILED:
            head = f"{sym.failed} tool timeline · {title}{sel}"
            head_style = "class:status.error"
        else:
            head = f"{sym.verified} tool timeline · {title}{sel}"
            head_style = "class:status.success"
        lines.append((head_style, head))
        steps = cell.steps or []
        for i, step in enumerate(steps):
            st = step.get("status", "")
            tool = step.get("tool") or ""
            label = step.get("label") or tool or ""
            if st == "failed":
                st_label = "fail"
                prefix = sym.failed
                row_style = "class:status.error"
            elif st == "success":
                st_label = "ok"
                row_style = "class:status.success"
                if (
                    i == len(steps) - 1
                    and cell.status is not CellStatus.ACTIVE
                    and not compact
                ):
                    prefix = sym.rail_end
                else:
                    prefix = sym.step
            elif st in {"running", "active", "pending"} or cell.status is CellStatus.ACTIVE:
                st_label = "running" if st in {"running", "active"} else (st or "…")
                prefix = sym.active if st in {"running", "active", ""} else sym.step
                row_style = "class:accent"
            else:
                st_label = st or "·"
                prefix = sym.step
                row_style = "class:text.secondary"
            if tool and tool not in label:
                row = f"{prefix} {tool:<10} {st_label:<7} {label}"
            else:
                row = f"{prefix} {label}"
                if st_label and st_label not in label:
                    row = f"{prefix} {st_label:<7} {label}"
            lines.append((row_style, row))
            if cell.expanded and step.get("summary"):
                lines.append(("class:text.muted", f"    {step['summary']}"))
        if (
            cell.summary
            and cell.status is not CellStatus.ACTIVE
            and cell.steps
            and not compact
        ):
            last_summary = cell.summary
            if not any(last_summary in str(s.get("label", "")) for s in steps):
                lines.append(("class:text.secondary", f"{sym.rail_end} {last_summary}"))
        elif cell.summary and cell.status is not CellStatus.ACTIVE and not cell.steps:
            lines.append(("class:text.secondary", f"{sym.rail_end} {cell.summary}"))
        return _frag_lines(lines)

    if cell.kind is CellKind.EDIT_PREVIEW:
        lines.append(("class:status.warning", f"{sym.decision} proposed edit{sel}"))
        if cell.title:
            lines.append(("class:text.secondary", f"  file        {cell.title}"))
        meta = cell.meta or {}
        if meta.get("fingerprint"):
            lines.append(
                ("class:text.secondary", f"  fingerprint {meta['fingerprint']}")
            )
        if meta.get("safety"):
            lines.append(("class:text.secondary", f"  safety      {meta['safety']}"))
        detail = cell.details or cell.body or ""
        if detail:
            lines.extend(_diff_detail_parts(detail))
        return _frag_lines(lines)
    if cell.kind is CellKind.EDIT_RESULT:
        if cell.status is CellStatus.SUCCESS:
            mark, st_style = sym.verified, "class:status.success"
        else:
            mark, st_style = sym.failed, "class:status.error"
        lines.append(
            (
                st_style,
                f"{mark} edit result · {cell.title} · {cell.summary or cell.status.value}{sel}",
            )
        )
        if cell.expanded and (cell.details or cell.body):
            for bl in (cell.details or cell.body or "").splitlines() or [""]:
                lines.append(("class:text.primary", bl))
        return _frag_lines(lines)

    if cell.kind is CellKind.COMMAND_PREVIEW:
        lines.append(
            ("class:status.warning", f"{sym.decision} proposed command{sel}")
        )
        if cell.title:
            lines.append(("class:text.secondary", f"  title       {cell.title}"))
        meta = cell.meta or {}
        if meta.get("argv"):
            lines.append(("class:text.secondary", f"  argv        {meta['argv']}"))
        if meta.get("cwd"):
            lines.append(("class:text.secondary", f"  cwd         {meta['cwd']}"))
        if meta.get("timeout"):
            lines.append(
                ("class:text.secondary", f"  timeout     {meta['timeout']}")
            )
        if meta.get("fingerprint"):
            lines.append(
                ("class:text.secondary", f"  fingerprint {meta['fingerprint']}")
            )
        if cell.details and (cell.expanded or not compact):
            for bl in cell.details[:4000].splitlines() or [""]:
                lines.append(("class:text.primary", bl))
        elif cell.summary:
            lines.append(("class:text.secondary", f"  {cell.summary}"))
        return _frag_lines(lines)

    if cell.kind is CellKind.COMMAND_RUN:
        if cell.status is CellStatus.ACTIVE:
            lines.append(
                (
                    "class:accent",
                    f"{sym.active} command · running · {cell.title}{sel}",
                )
            )
            if cell.stdout:
                out = cell.stdout
                if len(out) > 2000:
                    out = out[:800] + "\n…\n" + out[-800:]
                for bl in out.rstrip("\n").splitlines() or [""]:
                    lines.append(("class:text.primary", bl))
            if cell.stderr:
                err = cell.stderr
                if len(err) > 1000:
                    err = err[:400] + "\n…\n" + err[-400:]
                lines.append(("class:status.error", "--- stderr ---"))
                for bl in err.rstrip("\n").splitlines() or [""]:
                    lines.append(("class:status.error", bl))
        else:
            if cell.status is CellStatus.SUCCESS:
                mark, st_style = sym.verified, "class:status.success"
            elif cell.status is CellStatus.DENIED:
                mark, st_style = sym.decision, "class:status.warning"
            else:
                mark, st_style = sym.failed, "class:status.error"
            lines.append(
                (
                    st_style,
                    f"{mark} command · {cell.summary or cell.status.value} · {cell.title}{sel}",
                )
            )
            if cell.expanded:
                if cell.stdout:
                    lines.append(("class:text.muted", "--- stdout ---"))
                    for bl in cell.stdout[:8000].splitlines() or [""]:
                        lines.append(("class:text.primary", bl))
                if cell.stderr:
                    lines.append(("class:status.error", "--- stderr ---"))
                    for bl in cell.stderr[:4000].splitlines() or [""]:
                        lines.append(("class:status.error", bl))
        return _frag_lines(lines)

    if cell.kind is CellKind.CONFIRMATION:
        lines.append(("class:status.warning", f"{sym.decision} approval{sel}"))
        meta = cell.meta or {}
        if meta.get("fingerprint"):
            lines.append(
                ("class:text.secondary", f"  fingerprint {meta['fingerprint']}")
            )
        if cell.body or cell.details:
            for bl in (cell.body or cell.details or "").splitlines() or [""]:
                lines.append(("class:text.primary", bl))
        return _frag_lines(lines)

    if cell.kind is CellKind.VALIDATION_RESULT:
        if cell.status is CellStatus.SUCCESS:
            mark, st_style = sym.verified, "class:status.success"
        else:
            mark, st_style = sym.failed, "class:status.error"
        lines.append((st_style, f"{mark} validation receipt{sel}"))
        if cell.summary:
            lines.append(("class:text.secondary", f"  outcome  {cell.summary}"))
        if cell.details or cell.body:
            lines.append(
                ("class:text.secondary", f"  detail   {cell.details or cell.body}")
            )
        return _frag_lines(lines)

    if cell.kind is CellKind.ERROR:
        lines.append(("class:status.error", f"{sym.failed} failure receipt{sel}"))
        lines.append(
            ("class:status.error", f"  {cell.body or cell.summary or 'error'}")
        )
        return _frag_lines(lines)

    if cell.kind is CellKind.COMPLETION:
        lines.append(
            ("class:status.success", f"{sym.verified} completion receipt{sel}")
        )
        if cell.summary:
            lines.append(("class:text.secondary", f"  {cell.summary}"))
        if cell.body and cell.body != cell.summary:
            for bl in cell.body.splitlines() or [""]:
                lines.append(("class:text.primary", bl))
        meta = cell.meta or {}
        if meta.get("undo_id"):
            lines.append(("class:text.muted", f"  undo id  {meta['undo_id']}"))
        if meta.get("files_changed") is not None:
            lines.append(
                ("class:text.muted", f"  files    {meta['files_changed']}")
            )
        return _frag_lines(lines)

    # system notice
    return _frag_lines(
        [
            (
                "class:text.muted",
                f"{sym.ready} {cell.body or cell.summary or cell.title}{sel}",
            )
        ]
    )


def format_cell(
    cell: Cell,
    *,
    unicode: bool = True,
    density: str = "comfortable",
    selected: bool = False,
    finalize_syntax: bool = True,
    color: bool = True,
    show_timestamps: bool = True,
) -> str:
    """Render one cell to plain text (presentation only)."""
    return fragments_to_text(
        format_cell_fragments(
            cell,
            unicode=unicode,
            density=density,
            selected=selected,
            finalize_syntax=finalize_syntax,
            color=color,
            show_timestamps=show_timestamps,
        )
    )

def format_scroll_item(item: ScrollItem, *, unicode: bool = True) -> str:
    """Legacy scroll item formatter (compatibility)."""
    if item.kind is ItemKind.USER:
        mark = _sym(unicode, "╭─ YOU", "[YOU]")
        return f"{mark}\n{item.body}"
    if item.kind is ItemKind.ASSISTANT:
        mark = _sym(unicode, "✓", "+")
        prefix = f"{mark} xsimon"
        if item.status == "cancelled":
            prefix += " (cancelled)"
        return f"{prefix}\n{item.body}" if item.body else prefix
    if item.kind is ItemKind.TOOL:
        if item.status == "success":
            mark = _sym(unicode, "✓", "+")
        elif item.status in {"failed", "denied"}:
            mark = _sym(unicode, "!", "!")
        else:
            mark = _sym(unicode, "✦", "*")
        line = f"{mark} {item.title}"
        if item.body:
            line += f" · {item.body}"
        return line
    if item.kind is ItemKind.MUTATION:
        mark = _sym(unicode, "◆", ">")
        return f"{mark} {item.title} · {item.body or item.status}"
    if item.kind is ItemKind.COMMAND:
        if item.status == "success":
            mark = _sym(unicode, "✓", "+")
        elif item.status == "cancelled":
            mark = _sym(unicode, "!", "!")
        elif item.status in {"failed", "denied"}:
            mark = _sym(unicode, "!", "!")
        else:
            mark = _sym(unicode, "✦", "*")
        return f"{mark} {item.title} · {item.body}"
    if item.kind is ItemKind.ERROR:
        return f"! error: {item.body or item.title}"
    return item.body or item.title


def format_live_fragments(
    state: UIState, *, unicode: bool = True
) -> list[StyleFrag] | None:
    if state.active_cell is not None:
        return format_cell_fragments(
            state.active_cell,
            unicode=unicode,
            density=state.density,
            finalize_syntax=False,
            show_timestamps=state.show_timestamps,
        )
    live = state.live
    if live is None:
        return None
    sym = get_symbols(unicode=unicode)
    lines: list[tuple[str, str]] = [
        ("class:accent", f"{sym.active} {live.title}")
    ]
    if live.body and live.kind in {"mutation", "command", "assistant"}:
        body = live.body
        if len(body) > 4000:
            body = body[:2000] + "\n…\n" + body[-1500:]
        for bl in body.splitlines() or [""]:
            lines.append(("class:text.primary", bl))
    if live.stdout:
        lines.append(("class:text.muted", "--- stdout ---"))
        out = live.stdout
        if len(out) > 2000:
            out = out[:800] + "\n…\n" + out[-800:]
        for bl in out.rstrip("\n").splitlines() or [""]:
            lines.append(("class:text.primary", bl))
    if live.stderr:
        lines.append(("class:status.error", "--- stderr ---"))
        err = live.stderr
        if len(err) > 1000:
            err = err[:400] + "\n…\n" + err[-400:]
        for bl in err.rstrip("\n").splitlines() or [""]:
            lines.append(("class:status.error", bl))
    return _frag_lines(lines)


def format_live(state: UIState, *, unicode: bool = True) -> str | None:
    frags = format_live_fragments(state, unicode=unicode)
    if frags is None:
        return None
    return fragments_to_text(frags)


def format_committed_history_fragments(
    state: UIState,
    *,
    unicode: bool = True,
    width: int = 80,
    cache: Any | None = None,
    theme_id: str = "xsimon",
    color_depth: str = "16",
    metrics: Any | None = None,
) -> list[StyleFrag]:
    """Render committed cells as style fragments with optional cache."""
    from xsimon.ui.cache import CacheKey, RenderCache

    out: list[StyleFrag] = []
    rc: RenderCache | None = cache if isinstance(cache, RenderCache) else None
    for cell in state.committed_cells:
        selected = state.selected_cell_id == cell.cell_id
        key = CacheKey(
            cell_id=cell.cell_id,
            cell_revision=cell.revision,
            terminal_width=width,
            theme_id=theme_id or state.theme_id,
            density=state.density,
            color_depth=color_depth,
            expanded_state=cell.expanded,
            renderer_version=RENDERER_VERSION + "+frag",
        )
        frags = None
        if rc is not None and not selected:
            cached = rc.get(key)
            if isinstance(cached, list):
                frags = cached
                if metrics is not None:
                    metrics.committed_cache_hits += 1
            elif metrics is not None:
                metrics.committed_cache_misses += 1
        if frags is None:
            frags = format_cell_fragments(
                cell,
                unicode=unicode,
                density=state.density,
                selected=selected,
                finalize_syntax=True,
                show_timestamps=state.show_timestamps,
            )
            if rc is not None and not selected:
                rc.put(key, frags)
        if out:
            out.append(("", "\n\n"))
        out.extend(frags)
    return out


def format_committed_history(
    state: UIState,
    *,
    unicode: bool = True,
    width: int = 80,
    cache: Any | None = None,
    theme_id: str = "xsimon",
    color_depth: str = "16",
    metrics: Any | None = None,
) -> str:
    """Render committed cells with optional cache. Active cell rendered separately."""
    return fragments_to_text(
        format_committed_history_fragments(
            state,
            unicode=unicode,
            width=width,
            cache=cache,
            theme_id=theme_id,
            color_depth=color_depth,
            metrics=metrics,
        )
    )


def style_plain_lines(
    text: str,
    *,
    line_style: Any = None,
    default_style: str = "class:text.primary",
) -> list[StyleFrag]:
    """Apply per-line styles to a multi-line plain string.

    ``line_style`` is ``Callable[[str, int], str]`` returning a style class.
    """
    if not text:
        return [("", "")]
    lines = text.splitlines()
    parts: list[tuple[str, str]] = []
    for i, line in enumerate(lines):
        if line_style is not None:
            style = line_style(line, i)
        else:
            style = default_style
        parts.append((style or default_style, line))
    # Preserve a single trailing newline if present in source
    frags = _frag_lines(parts)
    if text.endswith("\n") and frags:
        frags.append(("", "\n"))
    return frags


def trim_fragments_lines(
    fragments: list[StyleFrag], *, drop_trailing_lines: int
) -> list[StyleFrag]:
    """Drop N trailing visual lines from a fragment list (scroll offset)."""
    if drop_trailing_lines <= 0 or not fragments:
        return fragments
    text = fragments_to_text(fragments)
    all_lines = text.splitlines()
    if not all_lines:
        return fragments
    cut = min(drop_trailing_lines, max(0, len(all_lines) - 1))
    if cut <= 0:
        return fragments
    kept = "\n".join(all_lines[:-cut])
    # Re-style kept text with default primary (offset path is rare)
    return style_plain_lines(kept, default_style="class:text.primary")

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
  Ctrl+C          cancel active model/tool/command, or exit when idle
  Ctrl+T          open/close transcript overlay
  Ctrl+X then H   help (this text)
  Ctrl+X then M   toggle agent/chat mode (idle only)
  Ctrl+X then D   show latest mutation diff
  Ctrl+X then U   undo latest eligible mutation
  Ctrl+X then E   expand/collapse selected cell
  Ctrl+X then J   select next expandable cell
  Ctrl+X then K   select previous expandable cell
  Ctrl+X then T   open/close transcript
  Ctrl+X then Q   quit while idle

Slash commands:
  /help   /health   /status   /diff   /undo
  /mode [agent|chat]   /theme [list|name]   /density compact|comfortable
  /quit
"""


def format_status_banner(state: UIState, **_extra: Any) -> str:
    return status_line(state)


def format_diff_fragments(diff: str) -> list[tuple[str, str]]:
    return highlight_diff_lines(diff)
