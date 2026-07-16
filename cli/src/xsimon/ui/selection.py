"""UI mode selection and terminal capability checks."""

from __future__ import annotations

import os
import sys
from enum import StrEnum
from typing import TextIO


class UiMode(StrEnum):
    AUTO = "auto"
    INTERACTIVE = "interactive"
    PLAIN = "plain"


VALID_UI_MODES = frozenset({m.value for m in UiMode})


def terminal_capable(
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    environ: dict[str, str] | None = None,
) -> bool:
    """Return True when interactive workspace rendering is appropriate."""
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    env = environ if environ is not None else os.environ
    try:
        if not stdin.isatty() or not stdout.isatty():
            return False
    except Exception:
        return False
    term = (env.get("TERM") or "").strip().lower()
    if term in {"", "dumb", "unknown"}:
        return False
    # Cursor-addressable terminals generally set TERM; avoid forcing alt-screen
    # into pipes/CI even if isatty is spoofed.
    if env.get("CI", "").lower() in {"1", "true", "yes"}:
        return False
    return True


def resolve_ui_mode(
    requested: str | UiMode = UiMode.AUTO,
    *,
    oneshot: bool = False,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    environ: dict[str, str] | None = None,
) -> UiMode:
    """Resolve effective UI mode.

    One-shot prompts default to plain unless interactive is forced.
    """
    mode = UiMode(requested) if not isinstance(requested, UiMode) else requested
    if oneshot and mode is UiMode.AUTO:
        return UiMode.PLAIN
    if mode is UiMode.PLAIN:
        return UiMode.PLAIN
    if mode is UiMode.INTERACTIVE:
        # Preserve the request so the caller can attempt interactive UI and
        # emit a clear warning before any plain fallback.
        return UiMode.INTERACTIVE
    # auto
    if terminal_capable(stdin=stdin, stdout=stdout, environ=environ):
        return UiMode.INTERACTIVE
    return UiMode.PLAIN
