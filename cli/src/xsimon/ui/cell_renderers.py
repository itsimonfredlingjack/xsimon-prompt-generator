"""Renderer dispatch for Signal Console cells (Phase 2).

Selects a semantic renderer from :class:`~xsimon.ui.presentation.PresentationKind`.
Rendering output is derived presentation state — never stored on cells.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from xsimon.ui.cells import Cell, CellStatus
from xsimon.ui.codeframe import frame_fragments, should_frame
from xsimon.ui.presentation import (
    CellPresentation,
    PresentationKind,
    read_cell_presentation,
)
from xsimon.ui.renderables import StyleFrag
from xsimon.ui.symbols import SignalSymbols, get_symbols
from xsimon.ui.syntax import (
    finalize_markdown_fragments,
    highlight_code_fragments,
    render_assistant_streaming,
    sanitize_text,
)
from xsimon.ui.wrap import display_width, indent_lines, usable_width, wrap_prose


def _ts(cell: Cell, *, show: bool) -> str:
    if not show:
        return ""
    try:
        return time.strftime("%H:%M", time.localtime(cell.created_at))
    except Exception:
        return ""


def _frag_lines(parts: list[tuple[str, str]]) -> list[StyleFrag]:
    if not parts:
        return [("", "")]
    out: list[StyleFrag] = []
    for i, (style, line) in enumerate(parts):
        if i:
            out.append(("", "\n"))
        out.append((style, line))
    return out


def _diff_detail_parts(detail: str, *, width: int = 0) -> list[tuple[str, str]]:
    """Style diff rows, banding changed lines to a shared content width.

    The ``[+]`` / ``[-]`` badges stay: at low colour depth the band collapses to
    a flat black and the badge becomes the only thing distinguishing an addition
    from a removal.
    """
    changed = {"class:diff.added", "class:diff.removed"}
    rows: list[tuple[str, str]] = []
    for dl in detail.splitlines():
        # A unified diff marks every row in column 0 — `+`, `-`, or a space for
        # context. Dropping exactly one character puts all three kinds of body
        # on the same column; keeping the context row's leading space (as this
        # used to) left it one column right of the changes it sits between.
        body = dl[1:] if dl[:1] in {"+", "-", " "} else dl
        if dl.startswith("+") and not dl.startswith("+++"):
            rows.append(("class:diff.added", f"[+] {body}"))
        elif dl.startswith("-") and not dl.startswith("---"):
            rows.append(("class:diff.removed", f"[-] {body}"))
        else:
            # The badge occupies the gutter the code frame gives its rail, so
            # diff bodies and framed code share one content column.
            rows.append(("class:diff.context", f"    {body}".rstrip()))
    # Shrink-to-content: pad only the changed rows, and only out to the widest
    # of them, so the band is a rectangle without running to the terminal edge.
    banded = [t for s, t in rows if s in changed]
    if not banded:
        return rows
    content = max(display_width(t) for t in banded)
    if width > 0:
        content = min(content, usable_width(width))
    return [
        (s, t + " " * max(0, content - display_width(t))) if s in changed else (s, t)
        for s, t in rows
    ]


@dataclass(frozen=True, slots=True)
class RenderContext:
    unicode: bool = True
    density: str = "comfortable"
    selected: bool = False
    finalize_syntax: bool = True
    show_timestamps: bool = True
    # 0 = no wrapping (plain renderers and tests); interactive passes the
    # measured terminal width so prose wraps on word boundaries.
    width: int = 0


def _sel(ctx: RenderContext) -> str:
    return " ›" if ctx.selected else ""


# One header grammar for every cell kind: «mark noun · subject · evidence».
#
# Before this existed each renderer built its own line and they drifted into
# five different shapes — some with a glyph, some without, some spelling out a
# status the glyph had already given ("✓ command · completed"). The grammar is a
# function rather than a convention so a new renderer cannot quietly invent a
# sixth shape.
#
# The mark carries the status. A status *word* is only added when the glyph
# cannot say it: ✗ covers failed / cancelled / stale alike, so those need the
# word, while ✓ fully covers success and "completed" is noise beside it.
# Only pure status echoes belong here. "applied" and "reverted" say what
# happened to the file, which the mark does not — they are evidence, not noise.
_IMPLIED_BY_SUCCESS = frozenset(
    {"ok", "okay", "success", "successful", "completed", "complete", "done"}
)


def _status_mark(status: CellStatus, sym: SignalSymbols) -> tuple[str, str]:
    """(glyph, style) for a cell status — the single status vocabulary."""
    if status is CellStatus.ACTIVE:
        return sym.active, "class:accent"
    if status is CellStatus.SUCCESS:
        return sym.verified, "class:status.success"
    if status is CellStatus.DENIED:
        return sym.decision, "class:status.warning"
    if status in (CellStatus.CANCELLED, CellStatus.FAILED, CellStatus.STALE):
        return sym.failed, "class:status.error"
    return sym.step, "class:text.secondary"


def _evidence(word: str, status: CellStatus) -> str:
    """Drop an outcome word the success mark has already delivered."""
    w = (word or "").strip()
    if status is CellStatus.SUCCESS and w.lower() in _IMPLIED_BY_SUCCESS:
        return ""
    return w


def _header(
    status: CellStatus, noun: str, *parts: str, ctx: RenderContext
) -> tuple[str, str]:
    """Build one header line as (style, text)."""
    sym = get_symbols(unicode=ctx.unicode)
    glyph, style = _status_mark(status, sym)
    bits = " · ".join([noun, *[p.strip() for p in parts if p and p.strip()]])
    return style, f"{glyph} {bits}{_sel(ctx)}"


# One content column for both speakers: labels break out to the left margin,
# bodies align under a shared indent.
BODY_INDENT = "  "


def _body_budget(width: int) -> int:
    return usable_width(width, BODY_INDENT)


def render_user_task(cell: Cell, pres: CellPresentation, ctx: RenderContext) -> list[StyleFrag]:
    # Soft weight by design: no box rails (contrast with tool timeline / approvals).
    ts = _ts(cell, show=ctx.show_timestamps)
    head = "you"
    if ts:
        head += f" · {ts}"
    head += _sel(ctx)
    lines: list[tuple[str, str]] = [("class:text.muted", head)]
    body = sanitize_text(cell.body or "")
    # Body carries the shared indent, so wrap against the remaining columns.
    body = wrap_prose(body, _body_budget(ctx.width))
    for bl in body.splitlines() or [""]:
        lines.append(("class:text.primary", f"{BODY_INDENT}{bl}"))
    return _frag_lines(lines)


def _paint_prose_primary(frags: list[StyleFrag]) -> list[StyleFrag]:
    """Unstyled runs become text.primary; token styles pass through."""
    out: list[StyleFrag] = []
    for style, text in frags:
        if not text:
            continue
        if style:
            out.append((style, text))
        else:
            out.append(("class:text.primary", text))
    return out


def indent_fragments(frags: list[StyleFrag], indent: str = "  ") -> list[StyleFrag]:
    """Prefix each visual line with *indent* without flattening styles.

    Blank lines are left bare: indenting one turns the indent into trailing
    whitespace, invisible on screen and noise in the flattened text.
    """
    if not frags or not indent:
        return frags
    out: list[StyleFrag] = []
    pending = True  # at the start of a line, indent not yet emitted
    for style, text in frags:
        if not text:
            continue
        for i, part in enumerate(text.split("\n")):
            if i:
                out.append(("", "\n"))
                pending = True
            if not part:
                continue
            if pending:
                out.append(("", indent))
                pending = False
            out.append((style, part))
    return out


def _rstrip_trailing_newline(frags: list[StyleFrag]) -> list[StyleFrag]:
    """Match historical splitlines() join (no terminal trailing newline)."""
    if not frags:
        return frags
    out = list(frags)
    style, text = out[-1]
    if text.endswith("\n"):
        text = text[:-1]
        if text:
            out[-1] = (style, text)
        else:
            out.pop()
    return out


def render_assistant_text(
    cell: Cell, pres: CellPresentation, ctx: RenderContext
) -> list[StyleFrag]:
    sym = get_symbols(unicode=ctx.unicode)
    body = cell.body or ""
    if cell.status is CellStatus.ACTIVE:
        body = render_assistant_streaming(
            body, width=ctx.width, unicode=ctx.unicode, indent=BODY_INDENT
        )
        if body:
            lines: list[tuple[str, str]] = [
                ("class:brand", f"xsimon  streaming{_sel(ctx)}")
            ]
            for bl in body.splitlines() or [""]:
                lines.append(("class:text.primary", bl))
            return _frag_lines(lines)
        return _frag_lines(
            [("class:accent", f"{sym.active} xsimon  thinking…{_sel(ctx)}")]
        )

    if cell.status is CellStatus.CANCELLED:
        head = ("class:status.error", f"{sym.failed} xsimon{_sel(ctx)}")
    else:
        head = ("class:brand", f"xsimon{_sel(ctx)}")

    out: list[StyleFrag] = [head]
    if ctx.finalize_syntax:
        # Keep token styles: do not finalize to a string then re-paint primary.
        body_frags = finalize_markdown_fragments(
            body, width=ctx.width, unicode=ctx.unicode, indent=BODY_INDENT
        )
    else:
        body_frags = (
            [
                (
                    "",
                    indent_lines(
                        wrap_prose(
                            sanitize_text(body), _body_budget(ctx.width)
                        ),
                        BODY_INDENT,
                    ),
                )
            ]
            if body
            else []
        )
    body_frags = _paint_prose_primary(_rstrip_trailing_newline(body_frags))
    if body_frags:
        out.append(("", "\n"))
        out.extend(body_frags)
    if cell.status is CellStatus.CANCELLED:
        out.append(("", "\n"))
        out.append(("class:status.error", f"{sym.failed} cancelled"))
    return out or [("", "")]


def render_code(cell: Cell, pres: CellPresentation, ctx: RenderContext) -> list[StyleFrag]:
    sym = get_symbols(unicode=ctx.unicode)
    lang = pres.language or "code"
    path_bit = f" · {pres.path}" if pres.path else ""
    out: list[StyleFrag] = [
        # A header carries a mark, not a rail; this cell reports no status.
        ("class:accent", f"{sym.ready} code · {lang}{path_bit}{_sel(ctx)}"),
    ]
    body = sanitize_text(cell.body or "")
    if not body:
        return out
    if ctx.finalize_syntax and cell.status is not CellStatus.ACTIVE:
        if "```" in body:
            body_frags = finalize_markdown_fragments(
                body, width=ctx.width, unicode=ctx.unicode
            )
            body_frags = _paint_prose_primary(_rstrip_trailing_newline(body_frags))
        else:
            code = highlight_code_fragments(body, pres.language or "")
            if should_frame(ctx.width):
                # Already framed: the rail supplies the indent.
                body_frags = frame_fragments(
                    _rstrip_trailing_newline(code),
                    language=pres.language or "",
                    width=ctx.width,
                    unicode=ctx.unicode,
                )
            else:
                body_frags = indent_fragments(
                    _paint_prose_primary(_rstrip_trailing_newline(code))
                )
    else:
        body_frags = indent_fragments(
            _paint_prose_primary(_rstrip_trailing_newline([("", body)]))
        )
    out.append(("", "\n"))
    out.extend(body_frags)
    return out


def _step_detail(tool: str, label: str) -> str:
    """Strip redundant tool-name prefixes from a step label for display."""
    detail = (label or "").strip()
    tool = (tool or "").strip()
    if not detail:
        return ""
    if tool and detail == tool:
        return ""
    if tool and detail.startswith(tool):
        rest = detail[len(tool) :].lstrip(" ·:-")
        return rest
    return detail


def _tool_count_phrase(n: int) -> str:
    if n <= 0:
        return "tools"
    if n == 1:
        return "1 tool"
    return f"{n} tools"


def _summary_adds_info(summary: str, steps: list, *, n_tools: int) -> bool:
    """True when a group summary is not already covered by steps or the header."""
    s = (summary or "").strip()
    if not s:
        return False
    if any(s in str(step.get("label") or "") for step in steps):
        return False
    lower = s.lower()
    if lower in {
        _tool_count_phrase(n_tools).lower(),
        f"{n_tools} tools",
        f"{n_tools} tool",
        "ok",
        "done",
        "success",
        "completed",
    }:
        return False
    return True


def render_tool_step(cell: Cell, pres: CellPresentation, ctx: RenderContext) -> list[StyleFrag]:
    """Generic multi-tool group — quiet count header, no redundant ok labels.

    Specialized single-tool cells (grep / file list / file content) use other
    renderers; this path is only PresentationKind.TOOL_STEP.
    """
    sym = get_symbols(unicode=ctx.unicode)
    compact = ctx.density == "compact"
    title = cell.title or pres.label or "Working"
    steps = cell.steps or []
    n_tools = len(steps)
    count = _tool_count_phrase(n_tools)

    # Terminal status must not collapse to success: cancelled/denied/stale are
    # failure-class signals; only SUCCESS uses the verified mark.
    if cell.status is CellStatus.DENIED:
        outcome = "denied"
    elif cell.status is CellStatus.CANCELLED:
        outcome = "cancelled"
    elif cell.status is CellStatus.STALE:
        outcome = "stale"
    elif cell.status not in (CellStatus.ACTIVE, CellStatus.SUCCESS):
        outcome = "failed"
    else:
        outcome = ""
    # A group with no steps has no count worth reporting and used to render as a
    # bare "tools" — a whole cell that said nothing. Promote the title to the
    # subject and let the details be the evidence, matching how the single-tool
    # renderers (grep / read_file / list_files) already read.
    detail_rows = [d.strip() for d in (cell.details or "").strip().splitlines() if d.strip()]
    if steps:
        lines: list[tuple[str, str]] = [
            _header(cell.status, count, title, outcome, ctx=ctx)
        ]
    elif len(detail_rows) == 1:
        lines = [_header(cell.status, title, detail_rows[0], outcome, ctx=ctx)]
        detail_rows = []
    else:
        lines = [_header(cell.status, title, outcome, ctx=ctx)]
    if not steps:
        for dl in detail_rows[:3]:
            lines.append(("class:text.secondary", f"  {dl}"))
    cell_cancelled = cell.status is CellStatus.CANCELLED
    # Summary footer owns the terminal rail when present (avoid double ╰─).
    summary_footer = ""
    if (
        cell.summary
        and cell.status is not CellStatus.ACTIVE
        and not compact
        and _summary_adds_info(cell.summary, steps, n_tools=n_tools)
    ):
        summary_footer = cell.summary

    for step in steps:
        st = str(step.get("status") or "")
        tool = str(step.get("tool") or pres.provenance or "")
        label = str(step.get("label") or tool or "")
        detail = _step_detail(tool, label)
        show_status = True
        # Incomplete steps on a cancelled group render as cancelled, not success
        if st in {"cancelled", "canceled"} or (
            cell_cancelled and st in {"", "running", "active", "pending"}
        ):
            st_label = "cancel"
            prefix = sym.failed
            row_style = "class:status.error"
        # Every row carries the same containment glyph. Status lives in the
        # status column and its colour, never in the gutter — mixing marks and
        # rails in one column is what made the tool block read as a different
        # kind of thing from the code block it sits under.
        prefix = sym.block_rail
        if st == "failed":
            st_label = "fail"
            row_style = "class:status.error"
        elif st == "denied":
            st_label = "denied"
            row_style = "class:status.warning"
        elif st == "stale":
            st_label = "stale"
            row_style = "class:status.error"
        elif st == "success":
            st_label = ""
            show_status = False
            row_style = "class:status.success"
        elif st in {"running", "active", "pending"} or (
            cell.status is CellStatus.ACTIVE and st in {"", "running", "active", "pending"}
        ):
            st_label = "running" if st in {"running", "active", ""} else (st or "…")
            row_style = "class:accent"
        else:
            st_label = st or "·"
            row_style = "class:text.secondary"

        tool_col = f"{tool:<10}" if tool else ""
        if show_status and st_label:
            if tool and detail:
                row = f"{prefix} {tool_col} {st_label:<7} {detail}"
            elif tool:
                row = f"{prefix} {tool_col} {st_label}"
            elif detail:
                row = f"{prefix} {st_label:<7} {detail}"
            else:
                row = f"{prefix} {st_label}"
        else:
            # Quiet success rows: fixed tool column + detail (two-space gutter)
            if tool and detail:
                row = f"{prefix} {tool_col}  {detail}"
            elif tool:
                row = f"{prefix} {tool}".rstrip()
            elif detail:
                row = f"{prefix} {detail}"
            else:
                row = prefix
        lines.append((row_style, row))
        if cell.expanded and step.get("summary"):
            lines.append(("class:text.muted", f"    {step['summary']}"))
    if summary_footer:
        lines.append(("class:text.secondary", f"{sym.block_rail} {summary_footer}"))
    return _frag_lines(lines)


def render_search_results(
    cell: Cell, pres: CellPresentation, ctx: RenderContext
) -> list[StyleFrag]:
    from xsimon.ui.grep_results import format_count_label, read_grep_observation

    sym = get_symbols(unicode=ctx.unicode)
    obs = read_grep_observation(cell)
    sel = _sel(ctx)
    compact = ctx.density == "compact"

    # Data unavailable
    if obs.failed and obs.error == "grep data unavailable":
        return _frag_lines([("class:text.muted", f"grep · data unavailable{sel}")])

    # Failure
    if obs.failed:
        lines: list[tuple[str, str]] = [
            ("class:status.error", f"{sym.failed} grep · failed{sel}"),
        ]
        if obs.error:
            lines.append(("class:status.error", f"  {obs.error}"))
        return _frag_lines(lines)

    # Header
    count_label = format_count_label(obs)
    if obs.pattern:
        header = f'{sym.verified} grep · "{obs.pattern}" · {count_label}{sel}'
    else:
        header = f'{sym.verified} grep · {count_label}{sel}'
    lines: list[tuple[str, str]] = [("class:status.success", header)]

    # No matches
    if obs.is_empty:
        return _frag_lines(lines)

    # Scope
    scope = (obs.scope or ".").strip() or "."
    scope_label = "~" if scope == "." else scope
    mode_label = "filename matches" if obs.search_mode == "filename" else "matches"
    lines.append(("class:text.secondary", f"  {mode_label} · {scope_label}"))

    # Collapse
    large = len(obs.matches) > 6
    if not cell.expanded and (obs.truncated or large):
        lines.append(("class:text.muted", "  collapsed · Ctrl+X E to expand"))
        return _frag_lines(lines)

    # Filename mode
    if obs.search_mode == "filename":
        rail = "│ " if ctx.unicode else "| "
        for m in obs.matches:
            lines.append(("class:text.primary", f"  {rail}{m['path']}"))
        return _frag_lines(lines)

    # Content mode — group by file
    seen_paths: list[str] = []
    grouped: dict[str, list[dict]] = {}
    for m in obs.matches:
        p = m["path"]
        if p not in grouped:
            seen_paths.append(p)
            grouped[p] = []
        grouped[p].append(m)

    max_ln = 0
    for m in obs.matches:
        ln = m.get("line")
        if ln is not None:
            max_ln = max(max_ln, ln)
    ln_width = len(str(max_ln)) if max_ln > 0 else 1
    rail = "│" if ctx.unicode else "|"
    cap = 200
    total = 0

    for fi, path in enumerate(seen_paths):
        if total >= cap:
            break
        if fi > 0 and not compact:
            lines.append(("", ""))
        lines.append(("class:text.secondary", f"  {path}"))
        for match in grouped[path]:
            if total >= cap:
                break
            ln = match.get("line")
            text = match.get("text", "")
            if ln is not None:
                row = f"    {ln:>{ln_width}} {rail} {text}"
            else:
                row = f"    {text}"
            lines.append(("class:text.primary", row))
            total += 1

    if total >= cap and len(obs.matches) > cap:
        remaining = len(obs.matches) - cap
        lines.append(("class:text.muted", f"  … {remaining:,} more matches"))

    return _frag_lines(lines)


def render_file_list(cell: Cell, pres: CellPresentation, ctx: RenderContext) -> list[StyleFrag]:
    from xsimon.ui.file_list import (
        compact_scope,
        format_count_label,
        format_tree_lines,
        read_file_list_observation,
        should_show_collapsed_hint,
        visible_entries,
    )

    sym = get_symbols(unicode=ctx.unicode)
    obs = read_file_list_observation(cell)
    sel = _sel(ctx)
    lines: list[tuple[str, str]] = []

    if obs.failed:
        lines.append(
            ("class:status.error", f"{sym.failed} list_files · failed{sel}")
        )
        if obs.error:
            lines.append(("class:status.error", f"  {obs.error}"))
        return _frag_lines(lines)

    count_label = format_count_label(obs)
    lines.append(
        ("class:status.success", f"{sym.verified} list_files · {count_label}{sel}")
    )

    if obs.is_empty:
        return _frag_lines(lines)

    scope = compact_scope(obs.scope or pres.path or ".")
    lines.append(("class:text.secondary", f"  files · {scope}"))

    if should_show_collapsed_hint(cell, obs):
        lines.append(("class:text.muted", "  collapsed · Ctrl+X E to expand"))
        return _frag_lines(lines)

    entries = visible_entries(cell, obs, expanded=cell.expanded)
    for row in format_tree_lines(entries, unicode=ctx.unicode):
        lines.append(("class:text.primary", f"  {row}"))
    return _frag_lines(lines)


def render_file_content(cell: Cell, pres: CellPresentation, ctx: RenderContext) -> list[StyleFrag]:
    from xsimon.ui.file_content import (
        format_file_label,
        format_file_lines,
        read_file_content_observation,
    )

    sym = get_symbols(unicode=ctx.unicode)
    obs = read_file_content_observation(cell)
    path = obs.path or pres.path or cell.title or "file"
    sel = _sel(ctx)
    lines: list[tuple[str, str]] = []

    if obs.failed:
        if obs.binary:
            lines.append(("class:text.muted", f"  read_file · {path}{sel}"))
            lines.append(("class:text.muted", "  binary content not displayed"))
        else:
            lines.append(("class:status.error", f"{sym.failed} read_file · {path}{sel}"))
            if obs.error:
                lines.append(("class:status.error", f"  {obs.error}"))
        return _frag_lines(lines)

    label = format_file_label(obs)
    range_bit = f" · {label}" if label else ""
    lines.append(("class:status.success", f"{sym.verified} read_file · {path}{range_bit}{sel}"))

    if obs.is_empty:
        lines.append(("class:text.secondary", "  empty file"))
        return _frag_lines(lines)

    if obs.total_lines == 0 and not obs.content:
        lines.append(("class:text.muted", "  file content data unavailable"))
        return _frag_lines(lines)

    if not obs.content:
        lines.append(("class:text.secondary", f"  {cell.summary or label}"))
        return _frag_lines(lines)

    # Collapse for large results
    content_lines = obs.content.splitlines()
    if (obs.truncated or obs.needs_expand) and not cell.expanded:
        lines.append(("class:text.muted", "  collapsed · Ctrl+X E to expand"))
        return _frag_lines(lines)

    # Expanded / small content
    max_lines = 200
    display_lines = content_lines[:max_lines]
    truncated_display = len(content_lines) > max_lines

    for row in format_file_lines(
        display_lines,
        start_line=obs.start_line or 1,
        unicode=ctx.unicode,
    ):
        lines.append(("class:text.primary", f"  {row}"))

    if truncated_display:
        lines.append(("class:text.muted", f"  … {len(content_lines) - max_lines} more lines"))

    return _frag_lines(lines)


def _command_outcome_label(cell: Cell, pres: CellPresentation) -> str:
    """Evidence for a command header — never a word the mark already carried.

    ``✓`` says "completed", so spelling it out costs a column and tells the
    reader nothing new. ``✗`` is shared by failed / cancelled / stale, so those
    keep their word; the exit code alone would not say which one happened.
    """
    summary = (cell.summary or "").strip()
    status = cell.status
    exit_code = pres.exit_code
    if status is CellStatus.SUCCESS:
        if exit_code is not None:
            return f"exit {exit_code}"
        return _evidence(summary, status)
    if status is CellStatus.DENIED:
        if "block" in summary.lower():
            return "blocked"
        return "denied"
    if status is CellStatus.CANCELLED:
        return "cancelled"
    # failed (includes timed out)
    if "timed" in summary.lower() or summary == "timed out":
        return "timed out"
    if exit_code is not None:
        return f"failed · exit {exit_code}"
    if summary and not summary.startswith("command."):
        return summary
    return "failed"


def render_diff(cell: Cell, pres: CellPresentation, ctx: RenderContext) -> list[StyleFrag]:
    sym = get_symbols(unicode=ctx.unicode)
    if cell.kind.value == "edit_result":
        title = cell.title or pres.path or "edit"
        outcome = _evidence(
            cell.summary or pres.status or cell.status.value, cell.status
        )
        lines: list[tuple[str, str]] = [
            _header(cell.status, "edit", title, outcome, ctx=ctx)
        ]
        detail = cell.details or cell.body or ""
        if cell.expanded and detail:
            # Prefer signal-grammar diff lines when content looks like a patch
            if any(
                ln.startswith(("+", "-", "@@", "---", "+++"))
                for ln in detail.splitlines()[:20]
            ):
                lines.extend(_diff_detail_parts(detail, width=ctx.width))
            else:
                for bl in detail.splitlines() or [""]:
                    lines.append(("class:text.primary", bl))
        elif not cell.expanded and detail and cell.expandable:
            lines.append(("class:text.muted", "  collapsed · Ctrl+X E to expand"))
        return _frag_lines(lines)

    lines = [
        ("class:status.warning", f"{sym.decision} proposed edit{_sel(ctx)}"),
    ]
    if pres.path or cell.title:
        path = pres.path or cell.title
        # Strip "Edit · " prefix if present for cleaner path line
        if path.startswith("Edit · "):
            path = path[7:]
        lines.append(("class:text.secondary", f"  file        {path}"))
    meta = cell.meta or {}
    # Fingerprint is correlation chrome — keep in comfortable, drop in compact.
    if meta.get("fingerprint") and ctx.density != "compact":
        lines.append(("class:text.secondary", f"  fingerprint {meta['fingerprint']}"))
    if meta.get("safety") and ctx.density != "compact":
        lines.append(("class:text.secondary", f"  safety      {meta['safety']}"))
    detail = cell.details or cell.body or ""
    if detail:
        if not cell.expanded and cell.expandable and detail.count("\n") > 12:
            lines.append(("class:text.muted", "  collapsed · Ctrl+X E to expand"))
        else:
            lines.extend(_diff_detail_parts(detail, width=ctx.width))
    return _frag_lines(lines)


def render_command(cell: Cell, pres: CellPresentation, ctx: RenderContext) -> list[StyleFrag]:
    sym = get_symbols(unicode=ctx.unicode)
    compact = ctx.density == "compact"
    lines: list[tuple[str, str]] = [
        ("class:status.warning", f"{sym.decision} proposed command{_sel(ctx)}"),
    ]
    cmd = pres.command or cell.title
    if cmd:
        lines.append(("class:text.secondary", f"  command     {cmd}"))
    meta = cell.meta or {}
    if meta.get("argv"):
        lines.append(("class:text.secondary", f"  argv        {meta['argv']}"))
    if meta.get("cwd") and not compact:
        lines.append(("class:text.secondary", f"  cwd         {meta['cwd']}"))
    if meta.get("timeout") and not compact:
        lines.append(("class:text.secondary", f"  timeout     {meta['timeout']}"))
    if meta.get("fingerprint") and not compact:
        lines.append(("class:text.secondary", f"  fingerprint {meta['fingerprint']}"))
    if cell.details and (cell.expanded or not compact):
        for bl in cell.details[:4000].splitlines() or [""]:
            lines.append(("class:text.primary", bl))
    elif cell.summary:
        lines.append(("class:text.secondary", f"  {cell.summary}"))
    return _frag_lines(lines)


def render_command_output(
    cell: Cell, pres: CellPresentation, ctx: RenderContext
) -> list[StyleFrag]:
    cmd = pres.command or cell.title or "command"
    if cell.status is CellStatus.ACTIVE:
        # Subject before evidence: what ran is what the eye is looking for.
        lines: list[tuple[str, str]] = [
            _header(cell.status, "command", cmd, "running", ctx=ctx)
        ]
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
        return _frag_lines(lines)

    outcome = _command_outcome_label(cell, pres)
    lines = [_header(cell.status, "command", cmd, outcome, ctx=ctx)]
    has_output = bool((cell.stdout or "").strip() or (cell.stderr or "").strip())
    if cell.expanded:
        if cell.stdout:
            lines.append(("class:text.muted", "--- stdout ---"))
            for bl in cell.stdout[:8000].splitlines() or [""]:
                lines.append(("class:text.primary", bl))
        if cell.stderr:
            lines.append(("class:status.error", "--- stderr ---"))
            for bl in cell.stderr[:4000].splitlines() or [""]:
                lines.append(("class:status.error", bl))
    elif has_output and cell.expandable:
        lines.append(("class:text.muted", "  collapsed · Ctrl+X E to expand"))
    return _frag_lines(lines)


def render_approval(cell: Cell, pres: CellPresentation, ctx: RenderContext) -> list[StyleFrag]:
    sym = get_symbols(unicode=ctx.unicode)
    if cell.status is CellStatus.DENIED:
        head_style = "class:status.warning"
        head = f"{sym.decision} approval · denied{_sel(ctx)}"
    elif cell.status is CellStatus.CANCELLED:
        head_style = "class:status.error"
        head = f"{sym.failed} approval · cancelled{_sel(ctx)}"
    elif cell.status is CellStatus.SUCCESS:
        head_style = "class:status.success"
        head = f"{sym.verified} approval · approved{_sel(ctx)}"
    else:
        head_style = "class:status.warning"
        head = f"{sym.decision} approval{_sel(ctx)}"
    lines: list[tuple[str, str]] = [(head_style, head)]
    meta = cell.meta or {}
    if meta.get("fingerprint") and ctx.density != "compact":
        lines.append(("class:text.secondary", f"  fingerprint {meta['fingerprint']}"))
    path = pres.path or meta.get("path") or ""
    if path:
        lines.append(("class:text.secondary", f"  path        {path}"))
    if cell.body or cell.details:
        for bl in (cell.body or cell.details or "").splitlines() or [""]:
            lines.append(("class:text.primary", f"  {bl}"))
    return _frag_lines(lines)


def render_verification(cell: Cell, pres: CellPresentation, ctx: RenderContext) -> list[StyleFrag]:
    if cell.kind.value == "completion":
        # "✓ complete" followed by a "done" summary said the same thing twice.
        lines: list[tuple[str, str]] = [
            _header(
                CellStatus.SUCCESS,
                "complete",
                _evidence(cell.summary or "", CellStatus.SUCCESS),
                ctx=ctx,
            )
        ]
        if cell.body and cell.body != cell.summary:
            for bl in cell.body.splitlines() or [""]:
                lines.append(("class:text.primary", f"  {bl}"))
        meta = cell.meta or {}
        if meta.get("undo_id"):
            lines.append(("class:text.muted", f"  undo id  {meta['undo_id']}"))
        if meta.get("files_changed") is not None:
            lines.append(("class:text.muted", f"  files    {meta['files_changed']}"))
        return _frag_lines(lines)

    lines = [
        _header(
            cell.status,
            "validated",
            _evidence(cell.summary or "", cell.status),
            ctx=ctx,
        )
    ]
    detail = cell.details or cell.body or ""
    meta = cell.meta or {}
    if not detail and meta.get("detail"):
        detail = str(meta.get("detail") or "")
    if detail:
        lines.append(("class:text.secondary", f"  detail   {detail}"))
    return _frag_lines(lines)


def render_warning(cell: Cell, pres: CellPresentation, ctx: RenderContext) -> list[StyleFrag]:
    sym = get_symbols(unicode=ctx.unicode)
    return _frag_lines(
        [
            (
                "class:text.muted",
                f"{sym.ready} {cell.body or cell.summary or cell.title}{_sel(ctx)}",
            )
        ]
    )


def render_error(cell: Cell, pres: CellPresentation, ctx: RenderContext) -> list[StyleFrag]:
    sym = get_symbols(unicode=ctx.unicode)
    return _frag_lines(
        [
            ("class:status.error", f"{sym.failed} failed{_sel(ctx)}"),
            ("class:status.error", f"  {cell.body or cell.summary or 'error'}"),
        ]
    )


RendererFn = Callable[[Cell, CellPresentation, RenderContext], list[StyleFrag]]

RENDERER_REGISTRY: dict[PresentationKind, RendererFn] = {
    PresentationKind.USER_TASK: render_user_task,
    PresentationKind.ASSISTANT_TEXT: render_assistant_text,
    PresentationKind.CODE: render_code,
    PresentationKind.TOOL_STEP: render_tool_step,
    PresentationKind.FILE_LIST: render_file_list,
    PresentationKind.FILE_CONTENT: render_file_content,
    PresentationKind.DIFF: render_diff,
    PresentationKind.COMMAND: render_command,
    PresentationKind.COMMAND_OUTPUT: render_command_output,
    PresentationKind.APPROVAL: render_approval,
    PresentationKind.VERIFICATION: render_verification,
    PresentationKind.WARNING: render_warning,
    PresentationKind.ERROR: render_error,
    PresentationKind.SYSTEM_NOTICE: render_warning,
    PresentationKind.SEARCH_RESULTS: render_search_results,
}


def resolve_renderer(kind: PresentationKind) -> RendererFn:
    """Deterministic renderer lookup; assistant text is the fallback."""
    return RENDERER_REGISTRY.get(kind, render_assistant_text)


def render_cell_fragments(
    cell: Cell,
    *,
    unicode: bool = True,
    density: str = "comfortable",
    selected: bool = False,
    finalize_syntax: bool = True,
    color: bool = True,
    show_timestamps: bool = True,
    width: int = 0,
    presentation: CellPresentation | None = None,
) -> list[StyleFrag]:
    """Render one cell via semantic presentation dispatch."""
    _ = color
    pres = presentation or read_cell_presentation(cell)
    ctx = RenderContext(
        unicode=unicode,
        density=density,
        selected=selected,
        finalize_syntax=finalize_syntax,
        show_timestamps=show_timestamps,
        width=width,
    )
    renderer = resolve_renderer(pres.kind)
    return renderer(cell, pres, ctx)
