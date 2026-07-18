"""Concise Signal Console masthead (two-line, width-adaptive)."""

from __future__ import annotations

import os
from pathlib import Path

from xsimon import __version__
from xsimon.ui.symbols import get_symbols


def shorten_model_name(model: str, *, max_len: int = 28) -> str:
    if not model:
        return "model?"
    m = model.strip()
    # Drop common path/file suffixes
    base = Path(m).name if ("/" in m or m.endswith(".gguf")) else m
    base = base.removesuffix(".gguf").removesuffix(".GGUF")
    # Collapse underscored long IDs
    if len(base) > max_len:
        base = base[: max_len - 1] + "…"
    return base


def compact_workspace(path: str | Path | None, *, home: str | None = None) -> str:
    if path is None:
        return "~"
    p = str(path)
    home = home if home is not None else os.path.expanduser("~")
    if home and p.startswith(home):
        p = "~" + p[len(home) :]
    # Prefer last two path components when long
    parts = Path(p).parts
    if len(parts) > 3 and not p.startswith("~"):
        p = str(Path(*parts[-2:]))
    elif len(p) > 36:
        p = "…" + p[-34:]
    return p


def format_masthead(
    *,
    model: str = "",
    runtime: str = "llama.cpp",
    workspace: str | Path | None = None,
    mode: str = "agent",
    online: bool = True,
    version: str | None = None,
    width: int = 80,
    unicode: bool = True,
) -> str:
    """Two-line full masthead, or single-line narrow fallback."""
    sym = get_symbols(unicode=unicode)
    ver = version or __version__
    model_s = shorten_model_name(model)
    ws = compact_workspace(workspace)
    local = f"{sym.ready} LOCAL" if online else f"{sym.failed} OFFLINE"
    line1_left = f"xsimon {ver}"
    line1 = f"{line1_left}{' ' * max(1, width - len(line1_left) - len(local))}{local}"
    line2 = f"{model_s} · {runtime} · {ws} · {mode}"

    if width < 48:
        return f"xsimon · {model_s} · {mode}"
    if width < 64:
        return f"{line1_left}  {local}\n{model_s} · {mode}"
    # Trim line1 if still too wide
    if len(line1) > width:
        line1 = f"{line1_left}  {local}"
    if len(line2) > width:
        line2 = f"{model_s} · {ws} · {mode}"
        if len(line2) > width:
            line2 = f"{model_s} · {mode}"
    return f"{line1}\n{line2}"
