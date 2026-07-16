"""Keyboard shortcut definitions for the interactive workspace."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ShortcutAction(StrEnum):
    CANCEL = "cancel"
    HELP = "help"
    MODE_TOGGLE = "mode_toggle"
    DIFF = "diff"
    UNDO = "undo"
    QUIT = "quit"
    PALETTE = "palette"
    SUBMIT = "submit"
    NEWLINE = "newline"


@dataclass(frozen=True, slots=True)
class Shortcut:
    action: ShortcutAction
    keys: str
    description: str


# Documented bindings (prompt_toolkit names).
SHORTCUTS: tuple[Shortcut, ...] = (
    Shortcut(ShortcutAction.CANCEL, "c-c", "Cancel active work / idle exit"),
    Shortcut(ShortcutAction.PALETTE, "c-x", "Shortcut prefix"),
    Shortcut(ShortcutAction.HELP, "c-x h", "Show help"),
    Shortcut(ShortcutAction.MODE_TOGGLE, "c-x m", "Toggle agent/chat mode"),
    Shortcut(ShortcutAction.DIFF, "c-x d", "Show latest diff"),
    Shortcut(ShortcutAction.UNDO, "c-x u", "Undo latest mutation"),
    Shortcut(ShortcutAction.QUIT, "c-x q", "Quit while idle"),
    Shortcut(ShortcutAction.SUBMIT, "enter", "Submit message"),
    Shortcut(ShortcutAction.NEWLINE, "escape enter", "Insert newline"),
)


def shortcut_help_text() -> str:
    lines = ["Shortcuts:"]
    for s in SHORTCUTS:
        lines.append(f"  {s.keys:16} {s.description}")
    return "\n".join(lines)
