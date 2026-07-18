"""Semantic style tokens and built-in themes for Signal Console."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum


class ThemeId(StrEnum):
    XSIMON = "xsimon"
    SYSTEM = "system"
    MONO = "mono"


VALID_THEMES = frozenset(t.value for t in ThemeId)


@dataclass(frozen=True, slots=True)
class ThemeTokens:
    """Semantic style class names → prompt_toolkit style strings."""

    brand: str
    accent: str
    text_primary: str
    text_secondary: str
    text_muted: str
    surface_user: str
    surface_active: str
    border_normal: str
    border_focus: str
    status_success: str
    status_warning: str
    status_error: str
    diff_added: str
    diff_removed: str
    diff_context: str
    code_keyword: str
    code_string: str
    code_comment: str
    footer: str
    masthead: str
    selected: str

    def to_style_dict(self) -> dict[str, str]:
        return {
            "brand": self.brand,
            "accent": self.accent,
            "text.primary": self.text_primary,
            "text.secondary": self.text_secondary,
            "text.muted": self.text_muted,
            "surface.user": self.surface_user,
            "surface.active": self.surface_active,
            "border.normal": self.border_normal,
            "border.focus": self.border_focus,
            "status.success": self.status_success,
            "status.warning": self.status_warning,
            "status.error": self.status_error,
            "diff.added": self.diff_added,
            "diff.removed": self.diff_removed,
            "diff.context": self.diff_context,
            "code.keyword": self.code_keyword,
            "code.string": self.code_string,
            "code.comment": self.code_comment,
            "footer": self.footer,
            "masthead": self.masthead,
            "selected": self.selected,
            # Legacy aliases used by layout
            "status": self.footer,
            "composer": self.brand,
            "frame": self.border_normal,
        }


# Electric cyan brand · restrained violet active · green verified · amber caution · coral fail
XSIMON_THEME = ThemeTokens(
    brand="bold #22d3ee",
    accent="#a78bfa",
    text_primary="",
    text_secondary="#a1a1aa",
    text_muted="#71717a",
    surface_user="#164e63",
    surface_active="#2e1065",
    border_normal="#3f3f46",
    border_focus="#22d3ee",
    status_success="#4ade80",
    status_warning="#fbbf24",
    status_error="#f87171",
    diff_added="#4ade80",
    diff_removed="#f87171",
    diff_context="#a1a1aa",
    code_keyword="#c084fc",
    code_string="#86efac",
    code_comment="#71717a italic",
    footer="reverse",
    masthead="#22d3ee",
    selected="bold underline",
)

SYSTEM_THEME = ThemeTokens(
    brand="bold ansicyan",
    accent="ansimagenta",
    text_primary="",
    text_secondary="ansibrightblack",
    text_muted="ansibrightblack",
    surface_user="",
    surface_active="",
    border_normal="ansibrightblack",
    border_focus="ansicyan",
    status_success="ansigreen",
    status_warning="ansiyellow",
    status_error="ansired",
    diff_added="ansigreen",
    diff_removed="ansired",
    diff_context="ansibrightblack",
    code_keyword="ansimagenta",
    code_string="ansigreen",
    code_comment="ansibrightblack",
    footer="reverse",
    masthead="ansicyan",
    selected="bold underline",
)

MONO_THEME = ThemeTokens(
    brand="bold",
    accent="",
    text_primary="",
    text_secondary="",
    text_muted="",
    surface_user="",
    surface_active="",
    border_normal="",
    border_focus="bold",
    status_success="bold",
    status_warning="bold",
    status_error="bold",
    diff_added="",
    diff_removed="",
    diff_context="",
    code_keyword="bold",
    code_string="",
    code_comment="italic",
    footer="reverse",
    masthead="bold",
    selected="bold underline",
)

_THEMES: Mapping[str, ThemeTokens] = {
    ThemeId.XSIMON.value: XSIMON_THEME,
    ThemeId.SYSTEM.value: SYSTEM_THEME,
    ThemeId.MONO.value: MONO_THEME,
}


def resolve_theme(
    name: str = "xsimon",
    *,
    color: bool = True,
    environ: dict[str, str] | None = None,
) -> tuple[str, ThemeTokens]:
    env = environ if environ is not None else os.environ
    no_color = env.get("NO_COLOR") is not None
    if not color or no_color:
        return ThemeId.MONO.value, MONO_THEME
    key = (name or "xsimon").strip().lower()
    if key not in _THEMES:
        key = ThemeId.XSIMON.value
    return key, _THEMES[key]


def list_themes() -> list[str]:
    return sorted(_THEMES.keys())


def color_depth_label(*, color: bool = True, environ: dict[str, str] | None = None) -> str:
    env = environ if environ is not None else os.environ
    if not color or env.get("NO_COLOR") is not None:
        return "mono"
    # Best-effort without probing the terminal every redraw
    if env.get("COLORTERM", "").lower() in {"truecolor", "24bit"}:
        return "truecolor"
    term = (env.get("TERM") or "").lower()
    if "256" in term:
        return "256"
    return "16"
