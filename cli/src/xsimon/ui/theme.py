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
    # Contained surfaces. These carry `bg:` where colour depth allows, but are
    # never the sole carrier of meaning: at DEPTH_4_BIT prompt_toolkit collapses
    # a subtle tint to plain black, and at DEPTH_1_BIT strips colour entirely.
    # Structure (rail glyph + indent) must survive without them.
    code_surface: str = ""
    code_number: str = ""
    code_function: str = ""
    code_builtin: str = ""
    code_operator: str = ""
    # Prose markdown. `md.heading` and `md.strong` must carry weight rather than
    # hue: their source markers (`###`, `**`) are dropped, so an SGR attribute is
    # the only thing left to distinguish them at DEPTH_1_BIT. `code.inline` keeps
    # its backticks precisely because it has no such attribute to fall back on.
    md_heading: str = "bold"
    md_strong: str = "bold"
    code_inline: str = ""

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
            "code.surface": self.code_surface,
            "code.number": self.code_number,
            "code.function": self.code_function,
            "code.builtin": self.code_builtin,
            "code.operator": self.code_operator,
            "code.inline": self.code_inline,
            "md.heading": self.md_heading,
            "md.strong": self.md_strong,
            "footer": self.footer,
            "masthead": self.masthead,
            "selected": self.selected,
            # Legacy aliases used by layout.
            #
            # There must never be a bare `status` rule here. prompt_toolkit
            # resolves style classes hierarchically, so a rule for `status`
            # applies to `status.success` / `.warning` / `.error` as well — and
            # this alias pointed at `footer`, which is "reverse". Every ✓ / ◆ / ✗
            # row in the transcript therefore rendered as a reversed slab of
            # solid colour. Same hazard for any future bare `code`, `text`,
            # `diff`, `border`, `surface` or `md` key.
            "composer": self.brand,
            "frame": self.border_normal,
        }


# Electric cyan brand · restrained violet active · amber caution · coral fail.
#
# Ranked by relative luminance, brightest first — this ordering *is* the design:
#
#   md.heading  0.96   organises the answer
#   text.primary 0.66  the answer itself
#   status.warning     needs a decision      ─┐ exceptions keep saturated colour
#   text.secondary     supporting detail      │ because they are the only things
#   status.error       something went wrong  ─┘ worth interrupting a read for
#   status.success 0.30  expected outcome — recedes; the ✓ glyph carries it
#   text.muted   0.17   chrome
#
# Success used to sit at 0.55 in saturated green, brighter than supporting text
# and nearly level with prose, so a screen of receipts out-shouted the answer
# they were about. Quiet-by-default is the whole point: colour is for what needs
# looking at, not for confirming that the expected thing happened.
XSIMON_THEME = ThemeTokens(
    brand="bold #22d3ee",
    accent="#a78bfa",
    text_primary="#d4d4d8",
    text_secondary="#a1a1aa",
    text_muted="#71717a",
    surface_user="#164e63",
    surface_active="#2e1065",
    # The rail is load-bearing structure, not chrome — it has to stay visible
    # now that the prose around it is brighter.
    border_normal="#52525b",
    border_focus="#22d3ee",
    status_success="#7a9c85",
    status_warning="#fbbf24",
    status_error="#f87171",
    # Changed rows carry a band background; renderers pad them to a shared
    # width so the tint forms a rectangle. The [+]/[-] badge remains the
    # colour-independent signal.
    diff_added="#4ade80 bg:#0f2417",
    diff_removed="#f87171 bg:#2a1416",
    diff_context="#a1a1aa",
    # Every code.* token carries the surface background so a framed block is a
    # continuous band. Keeping bg in the theme (rather than composing a second
    # class at render time) means fragments keep plain class names.
    code_keyword="#c084fc bg:#16171f",
    code_string="#86efac bg:#16171f",
    code_comment="#71717a italic bg:#16171f",
    footer="reverse",
    masthead="#22d3ee",
    selected="bold underline",
    code_surface="bg:#16171f",
    code_number="#fbbf24 bg:#16171f",
    code_function="#22d3ee bg:#16171f",
    code_builtin="#7dd3fc bg:#16171f",
    code_operator="#a1a1aa bg:#16171f",
    md_heading="bold #fafafa",
    md_strong="bold #e4e4e7",
    # No tint: the backticks are kept, so a surface behind them marks the span
    # twice and a long path becomes a slab.
    #
    # Desaturated, not dimmed. Inline code is *texture inside a sentence* — a
    # filename or a symbol the sentence is about — not emphasis. At sat 0.95
    # against prose at 0.05 a paragraph with twenty spans read as a Christmas
    # tree even though its luminance was already below the body text. Saturation
    # is what shouts; luminance only decides how loud.
    code_inline="#9cc4d4",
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
    # Same ranking in ANSI terms: text_primary is the terminal's own default
    # (the brightest thing the user configured), success recedes to the
    # recessive tone, and only the exceptions spend a hue.
    status_success="ansibrightblack",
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
    # No tint: ANSI backgrounds are opaque blocks, not subtle surfaces.
    # The rail carries the structure here.
    code_surface="",
    code_number="ansiyellow",
    code_function="ansicyan",
    code_builtin="ansibrightcyan",
    code_operator="ansibrightblack",
    md_heading="bold",
    md_strong="bold",
    code_inline="ansicyan",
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
    # Mono has one attribute to spend, so it goes to the exceptions. Bolding a
    # success made the expected case the loudest thing on a colourless terminal.
    status_success="",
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
    # Mono has no colour at all; the code block reads as a block purely from
    # the rail glyph and indent.
    code_surface="",
    code_number="",
    code_function="bold",
    code_builtin="",
    code_operator="",
    md_heading="bold",
    md_strong="bold",
    code_inline="",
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


# Terminals that render 24-bit colour but do not always export COLORTERM.
#
# prompt_toolkit defaults a vt100 output to DEPTH_8_BIT and only inspects TERM
# for the *dumb* and *linux* cases, so on any of these the theme's hex values
# get snapped to the 256-colour cube before they reach the screen. That
# quantization is not neutral: it compressed the gap between `text.secondary`
# and `status.success` from 0.064 to 0.016 of relative luminance, which is
# precisely the distinction the emphasis hierarchy is built on.
_TRUECOLOR_TERMS = frozenset(
    {
        "alacritty",
        "contour",
        "foot",
        "foot-extra",
        "ghostty",
        "iterm2",
        "kitty",
        "wezterm",
        "xterm-ghostty",
        "xterm-kitty",
    }
)


def supports_truecolor(*, environ: dict[str, str] | None = None) -> bool:
    """True when the terminal can render 24-bit colour exactly."""
    env = environ if environ is not None else os.environ
    if env.get("COLORTERM", "").lower() in {"truecolor", "24bit"}:
        return True
    term = (env.get("TERM") or "").strip().lower()
    return term in _TRUECOLOR_TERMS or term.endswith("-direct")


def color_depth_label(*, color: bool = True, environ: dict[str, str] | None = None) -> str:
    env = environ if environ is not None else os.environ
    if not color or env.get("NO_COLOR") is not None:
        return "mono"
    # Best-effort without probing the terminal every redraw
    if supports_truecolor(environ=env):
        return "truecolor"
    term = (env.get("TERM") or "").lower()
    if "256" in term:
        return "256"
    return "16"
