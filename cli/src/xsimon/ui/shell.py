"""Application shell: brand lockup, home/idle workspace, compact working chrome.

Presentation-only. No semantic authority. Does not introduce a second render loop.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from xsimon import __version__
from xsimon.ui.cells import CellKind
from xsimon.ui.mascot import (
    INTER_COLUMN_GAP,
    MascotLayoutMode,
    MascotState,
    MascotVariant,
    compact_identity_lines,
    layout_home,
)
from xsimon.ui.masthead import compact_workspace, shorten_model_name
from xsimon.ui.state import UIState
from xsimon.ui.symbols import brand_mark, face_mark, get_symbols

# Starter prompts shown on the home screen (local UI only — not model input).
HOME_STARTERS: tuple[str, ...] = (
    "Explain this repository",
    "Find where model configuration is loaded",
    "Inspect the current changes",
    "Run focused tests",
)

HOME_TIP = (
    "xsimon reads before making claims and shows every change as a diff before applying it."
)

# Affordance prefix for starters — never a signal-status symbol.
STARTER_PREFIX_UNICODE = "›"
STARTER_PREFIX_ASCII = ">"


def is_home_state(state: UIState) -> bool:
    """True when the console should show the designed idle/home workspace.

    System notices alone do not leave home — only real conversation work does.
    """
    if state.transcript_open:
        return False
    if state.awaiting_confirmation or state.busy:
        return False
    if state.active_cell is not None:
        kind = state.active_cell.kind
        if kind not in {CellKind.SYSTEM_NOTICE}:
            return False
    for cell in state.committed_cells:
        if cell.kind is CellKind.SYSTEM_NOTICE:
            continue
        if cell.kind is CellKind.ERROR and _is_trivial_error(cell.body or cell.summary):
            continue
        return False
    return True


def _is_trivial_error(text: str) -> bool:
    t = (text or "").lower()
    return t in {"", "ready", "◇ ready", "o ready"}


def format_brand_lockup(
    *,
    version: str | None = None,
    tagline: str = "Local coding agent",
    unicode: bool = True,
    compact: bool = False,
) -> str:
    face = face_mark(unicode=unicode)
    ver = version or __version__
    if compact:
        return f"{face}  xsimon"
    return f"{face}  xsimon {ver}\n       {tagline}"


def format_top_chrome(
    *,
    online: bool = True,
    unicode: bool = True,
    width: int = 80,
    active_nav: str = "WORKSPACE",
) -> str:
    """Permanent product chrome — only labels for implemented surfaces."""
    sym = get_symbols(unicode=unicode)
    local = f"{sym.ready} LOCAL" if online else f"{sym.failed} OFFLINE"
    nav = "WORKSPACE"
    left = f"  xsimon / {nav}"
    if width < 40:
        return f"{left}  {local}".strip()
    pad = max(1, width - len(left) - len(local) - 2)
    return f"{left}{' ' * pad}{local}"


def format_home_workspace(
    *,
    model: str = "",
    runtime: str = "llama.cpp",
    workspace: str | Path | None = None,
    branch: str = "",
    mode: str = "agent",
    online: bool = True,
    version: str | None = None,
    width: int = 80,
    unicode: bool = True,
    density: str = "comfortable",
    context_label: str = "",
    mascot_state: MascotState | str = MascotState.IDLE,
    mascot_variant: MascotVariant | str | None = None,
) -> str:
    """Designed idle/home state with Tethered Relay mascot (presentation only)."""
    ver = version or __version__
    mark = brand_mark(unicode=unicode)
    model_s = shorten_model_name(model) if model else "model undiscovered"
    ws = compact_workspace(workspace)
    density_compact = density == "compact"
    starter_px = STARTER_PREFIX_UNICODE if unicode else STARTER_PREFIX_ASCII
    if isinstance(mascot_state, str):
        try:
            mascot_state = MascotState(mascot_state)
        except ValueError:
            mascot_state = MascotState.IDLE
    if mascot_variant is None:
        variant = MascotVariant.UNICODE if unicode else MascotVariant.ASCII
    elif isinstance(mascot_variant, str):
        variant = MascotVariant(mascot_variant)
    else:
        variant = mascot_variant

    lines: list[str] = []

    # Top chrome — sole home of LOCAL/OFFLINE chip
    lines.append(format_top_chrome(online=online, unicode=unicode, width=width))
    lines.append("")

    # Identity text block (measured for side-by-side with Tethered Relay)
    model_line = f"  {model_s} · {runtime}"
    if density_compact or width < 40:
        # Very narrow / compact density: no full body
        id_lines = compact_identity_lines(
            version=ver,
            tagline=f"Local coding agent · {mode}",
            model_line=f"{model_s} · {runtime}",
            unicode=unicode,
        )
        for L in id_lines:
            lines.append(f"  {L}" if not L.startswith(" ") else L)
    else:
        lockup = [
            f"  {mark}",
            f"  xsimon {ver}",
            "  Local coding agent",
            "",
            model_line,
            "  Hardened workspace execution",
        ]
        layout = layout_home(
            lockup,
            terminal_width=width,
            variant=variant,
            state=mascot_state,  # type: ignore[arg-type]
            gap=INTER_COLUMN_GAP,
        )
        if layout.mode is MascotLayoutMode.OMIT:
            for L in compact_identity_lines(
                version=ver,
                tagline="Local coding agent",
                model_line=f"{model_s} · {runtime}",
                unicode=unicode,
            ):
                lines.append(f"  {L}")
        else:
            lines.extend(layout.lines)

    # Extra air before workspace cluster
    lines.append("")
    lines.append("")

    lines.append("  WORKSPACE")
    branch_bit = f"  {branch}" if branch else ""
    ws_line = f"  {ws}{branch_bit}"
    if context_label and width >= 64:
        pad = max(2, width - len(ws_line) - len(context_label) - 2)
        ws_line = f"{ws_line}{' ' * pad}{context_label}"
    lines.append(ws_line)

    if not density_compact and width >= 48:
        lines.append("")
        lines.append("  START A TASK")
        for starter in HOME_STARTERS:
            lines.append(f"  {starter_px} {starter}")
        lines.append("")
        lines.append("  TIP")
        tip = HOME_TIP
        max_body = max(24, width - 4)
        if len(tip) <= max_body:
            lines.append(f"  {tip}")
        else:
            cut = tip.rfind(" ", 0, max_body)
            if cut < 20:
                cut = max_body
            lines.append(f"  {tip[:cut].rstrip()}")
            rest = tip[cut:].strip()
            if rest:
                lines.append(f"  {rest}")

    return "\n".join(lines)


def format_operator_status(
    *,
    model: str = "",
    workspace: str | Path | None = None,
    branch: str = "",
    online: bool = True,
    mode: str = "agent",
    context_label: str = "",
    approval: str = "ask",
    session_state: str = "",
    width: int = 80,
    unicode: bool = True,
    profile: str = "coding",
) -> str:
    """Thin operator truth line: LOCAL · model · ctx · repo · branch · approval · state.

    Presentation only — never semantic authority.
    """
    model_s = shorten_model_name(model) if model else "model?"
    ws = compact_workspace(workspace)
    local = "LOCAL" if online else "OFFLINE"
    if str(profile).lower() == "operator":
        local = "OPERATOR · HOST"
        if not online:
            local = "OPERATOR · OFFLINE"
    parts: list[str] = [local, model_s]
    if context_label:
        parts.append(context_label if context_label.startswith("ctx") else f"ctx {context_label}")
    # Prefer short repo name
    repo = Path(ws).name if ws not in {"", "~"} else ws
    parts.append(repo)
    if branch:
        parts.append(branch)
    if approval:
        parts.append(f"approval {approval}")
    if session_state:
        parts.append(session_state)
    elif mode:
        parts.append(mode)
    line = " · ".join(parts)
    if width < 48:
        short = " · ".join([local, model_s, mode or "agent"])
        return short[:width] if width > 0 else short
    if len(line) > width:
        # Drop approval then session_state
        core = " · ".join(
            p
            for p in [local, model_s, context_label or None, repo, branch or None, mode]
            if p
        )
        if len(core) > width:
            core = " · ".join(p for p in [local, model_s, repo, mode] if p)
        return core[:width]
    return line


def format_working_header(
    *,
    model: str = "",
    workspace: str | Path | None = None,
    branch: str = "",
    online: bool = True,
    mode: str = "agent",
    width: int = 80,
    unicode: bool = True,
    context_label: str = "",
    approval: str = "ask",
    session_state: str = "",
    profile: str = "coding",
) -> str:
    """Compact identity chrome once conversation work has started.

    Full Tethered Relay body stays on home only. Working uses compact sensor
    plus a dense operator status line (Helix/Codex-style truth surface).
    """
    face = face_mark(unicode=unicode)
    left = f"  {face}─ xsimon" if unicode else f"  {face}- xsimon"
    sym = get_symbols(unicode=unicode)
    if str(profile).lower() == "operator":
        local = (
            f"{sym.failed} OPERATOR · HOST"
            if not online
            else f"{sym.decision} OPERATOR · HOST"
        )
    else:
        local = f"{sym.ready} LOCAL" if online else f"{sym.failed} OFFLINE"
    if width < 48:
        return f"{left}  {local}"

    status = format_operator_status(
        model=model,
        workspace=workspace,
        branch=branch,
        online=online,
        mode=mode,
        context_label=context_label,
        approval=approval if str(profile).lower() != "operator" else "auto*",
        session_state=session_state,
        width=max(20, width - len(left) - 3),
        unicode=unicode,
        profile=profile,
    )
    # Prefer status as the primary truth; keep brand mark on the left
    if width >= 64:
        # Two-line: brand+LOCAL, then operator status
        right_parts = [local]
        if branch and width >= 80:
            right_parts.append(branch)
        right = " · ".join(right_parts)
        pad = max(1, width - len(left) - len(right) - 2)
        line1 = f"{left}{' ' * pad}{right}"
        return f"{line1}\n{status}"
    pad = max(1, width - len(left) - len(local) - 2)
    return f"{left}{' ' * pad}{local}\n{status}"


def format_workspace_bar(
    *,
    workspace: str | Path | None = None,
    branch: str = "",
    context_label: str = "",
    mode: str = "agent",
    width: int = 80,
    unicode: bool = True,
    approval: str = "",
) -> str:
    """Persistent context strip above the composer (home and working)."""
    ws = compact_workspace(workspace)
    left = ws
    if branch:
        left = f"{ws}  [{branch}]"
    right_parts: list[str] = []
    if context_label:
        right_parts.append(context_label)
    if approval:
        right_parts.append(f"approval {approval}")
    right_parts.append(mode)
    right = " · ".join(right_parts)
    if width < 40:
        return left
    pad = max(1, width - len(left) - len(right) - 2)
    return f"{left}{' ' * pad}{right}"


def format_shell_footer(
    state: UIState,
    *,
    unicode: bool = True,
    home: bool = False,
) -> str:
    """Command-language footer — product chrome, not debug metrics."""
    if state.awaiting_confirmation and state.confirmation_choices:
        return f"{state.confirmation_choices}    {state.status.value}"

    if home:
        left = "/ commands · ? help · Ctrl+X actions"
    else:
        left = "Ctrl+C cancel · Ctrl+X actions · Ctrl+T transcript"

    parts = [state.mode]
    st = state.status.value
    if state.status.name != "IDLE" or not home:
        if home:
            parts.append("idle")
        else:
            parts.append(st.lower() if st else "idle")
    else:
        parts.append("idle")

    meta = state.status_meta
    if meta.get("round") is not None:
        mx = meta.get("max_rounds")
        if mx is not None:
            parts.append(f"round {meta['round']}/{mx}")
        else:
            parts.append(f"round {meta['round']}")
    if meta.get("ctx"):
        parts.append(str(meta["ctx"]))

    right = " · ".join(parts)
    return f"{left}    {right}"


def format_composer_placeholder(*, home: bool, awaiting: bool, busy: bool) -> str:
    if awaiting:
        return "approve / deny / cancel"
    if busy:
        return "working… Ctrl+C to cancel"
    if home:
        return "Ask xsimon to inspect, change, or validate something…"
    return "Steer xsimon or enter the next task…"


def _home_line_style(line: str, _i: int) -> str:
    """Semantic styles for home-shell lines (presentation only)."""
    s = line.strip()
    if not s:
        return ""
    if "LOCAL" in s and "OFFLINE" not in s:
        return "class:status.success"
    if "OFFLINE" in s:
        return "class:status.error"
    if s.startswith("xsimon /") or "xsimon /" in s:
        return "class:brand"
    # Brand lockup / mascot rows often include the signal mark or "xsimon"
    if "xsimon" in s.lower() and ("Local coding" in s or s.startswith("xsimon") or "▰" in s or "o-o" in s):
        return "class:brand"
    if s in {"WORKSPACE", "START A TASK", "TIP"}:
        return "class:text.muted"
    if s.startswith("›") or s.startswith(">"):
        return "class:accent"
    if s.startswith("TIP") or s == "TIP":
        return "class:text.muted"
    # Mascot body / art — secondary so it does not shout
    if any(ch in s for ch in "▄█▀╱╲◇◆│┐└╴╝╚\\|/#"):
        return "class:accent"
    return "class:text.primary"


def format_home_workspace_fragments(**kwargs: Any) -> list[tuple[str, str]]:
    """Colored home shell for interactive mode."""
    from xsimon.ui.renderables import style_plain_lines

    text = format_home_workspace(**kwargs)
    return style_plain_lines(text, line_style=_home_line_style)


def format_working_header_fragments(**kwargs: Any) -> list[tuple[str, str]]:
    """Colored working header + operator status."""
    from xsimon.ui.renderables import style_plain_lines

    text = format_working_header(**kwargs)
    online = bool(kwargs.get("online", True))

    def _style(line: str, i: int) -> str:
        if i == 0:
            return "class:brand"
        if "OFFLINE" in line or (not online and "LOCAL" not in line and "OPERATOR" not in line):
            return "class:status.error"
        if "OPERATOR" in line or "HOST" in line:
            return "class:status.warning"
        if "awaiting" in line.lower() or "approval" in line.lower():
            return "class:status.warning"
        if "LOCAL" in line:
            return "class:status.success"
        return "class:text.secondary"

    return style_plain_lines(text, line_style=_style)


def format_workspace_bar_fragments(**kwargs: Any) -> list[tuple[str, str]]:
    from xsimon.ui.renderables import style_plain_lines

    text = format_workspace_bar(**kwargs)
    return style_plain_lines(text, default_style="class:text.secondary")


def format_shell_footer_fragments(
    state: UIState,
    *,
    unicode: bool = True,
    home: bool = False,
) -> list[tuple[str, str]]:
    from xsimon.ui.renderables import style_plain_lines

    text = format_shell_footer(state, unicode=unicode, home=home)
    if state.awaiting_confirmation:
        return style_plain_lines(text, default_style="class:status.warning")
    return style_plain_lines(text, default_style="class:footer")


def detect_git_branch(workspace: str | Path | None) -> str:
    """Best-effort local branch label for chrome only. Never fails the UI."""
    if not workspace:
        return ""
    try:
        root = Path(workspace)
        git = root / ".git"
        if git.is_file():
            text = git.read_text(encoding="utf-8", errors="replace").strip()
            if text.startswith("gitdir:"):
                git = Path(text.split(":", 1)[1].strip())
                if not git.is_absolute():
                    git = (root / git).resolve()
            else:
                return ""
        head = git / "HEAD"
        if not head.is_file():
            return ""
        content = head.read_text(encoding="utf-8", errors="replace").strip()
        if content.startswith("ref: refs/heads/"):
            return content[len("ref: refs/heads/") :]
        return content[:7] if len(content) >= 7 else content
    except Exception:
        return ""
