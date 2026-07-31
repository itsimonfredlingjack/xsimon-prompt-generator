"""Contained code-block frame: language chip, left rail, tinted surface.

Colour alone cannot create hierarchy in a transcript — a syntax-highlighted
block sitting at column 0 on the default background reads as "some words are
coloured", not as a block. This module supplies the containment: an indent, a
solid left rail, a dim language chip, and a shrink-to-content surface tint.

The layering is deliberate and ordered by robustness:

1. indent + rail glyph — structural, survives MONO, ASCII and 1-bit colour;
2. surface tint — enhancement only (at DEPTH_4_BIT prompt_toolkit collapses a
   subtle tint to plain black, so nothing may depend on it);
3. chip and rules — dim muted text.

:func:`frame_plain` and :func:`frame_fragments` MUST produce identical text.
The streaming renderer uses the former and the finalized renderer the latter;
if they disagree by even one column the transcript visibly reflows the moment a
response completes.
"""

from __future__ import annotations

from xsimon.ui.symbols import get_symbols
from xsimon.ui.wrap import display_width, usable_width

StyleFrag = tuple[str, str]

# "▎ " — rail plus one space of breathing room before the code.
RAIL_WIDTH = 2
# Narrower than this and the frame costs more columns than it earns.
MIN_FRAME_WIDTH = 24


def _split_lines(frags: list[StyleFrag]) -> list[list[StyleFrag]]:
    """Group fragments into per-line buckets, preserving styles."""
    lines: list[list[StyleFrag]] = [[]]
    for style, text in frags:
        if not text:
            continue
        parts = text.split("\n")
        for i, part in enumerate(parts):
            if i:
                lines.append([])
            if part:
                lines[-1].append((style, part))
    return lines


def _rewrap(lines: list[list[StyleFrag]], budget: int) -> list[list[StyleFrag]]:
    """Character-wrap over-long fragment lines, keeping styles intact.

    Each row is filled to *budget* before the next one starts. Splitting a
    fragment against the whole budget instead of the room actually left meant a
    token that did not fit the remainder was pushed to the next row whole — so a
    line broke wherever the lexer happened to end a token, leaving rows a third
    short of the width and making every wrapped block taller than it needed to
    be.
    """
    if budget < 1:
        return lines
    out: list[list[StyleFrag]] = []
    for line in lines:
        if display_width("".join(t for _, t in line)) <= budget:
            out.append(line)
            continue
        current: list[StyleFrag] = []
        used = 0
        for style, text in line:
            rest = text
            while rest:
                room = budget - used
                # Take as much of this fragment as the row still has room for.
                cut = len(rest)
                while cut > 1 and display_width(rest[:cut]) > room:
                    cut -= 1
                if display_width(rest[:cut]) > room and current:
                    # Not even one cell fits — the row is full, start the next.
                    out.append(current)
                    current, used = [], 0
                    continue
                current.append((style, rest[:cut]))
                used += display_width(rest[:cut])
                rest = rest[cut:]
                if used >= budget and rest:
                    out.append(current)
                    current, used = [], 0
        if current:
            out.append(current)
    return out


def _layout(
    lines: list[str],
    *,
    language: str,
    width: int,
    unicode: bool,
    indent: str,
) -> tuple[str, list[int], str, int]:
    """Return (chip, per-line pad widths, bottom rule, content width)."""
    sym = get_symbols(unicode=unicode)
    content = max((display_width(ln) for ln in lines), default=0)
    if width > 0:
        budget = usable_width(width, indent) - RAIL_WIDTH
        content = min(content, max(1, budget))
    block = content + RAIL_WIDTH

    lang = (language or "").strip()
    if lang:
        # "python ─────" — chip label then rule out to the block edge.
        fill = max(0, block - display_width(lang) - 1)
        chip = f"{indent}{lang} {sym.rule * fill}"
    else:
        chip = f"{indent}{sym.rule * block}"
    rule = f"{indent}{sym.rule * block}"
    pads = [max(0, content - display_width(ln)) for ln in lines]
    return chip, pads, rule, content


def _prepare(
    frags: list[StyleFrag], *, width: int, indent: str
) -> list[list[StyleFrag]]:
    budget = usable_width(width, indent) - RAIL_WIDTH if width > 0 else 0
    lines = _split_lines(frags)
    while lines and not lines[-1]:
        lines.pop()
    return _rewrap(lines, budget) if budget > 0 else lines


def should_frame(width: int) -> bool:
    """False when the terminal is too narrow for the frame to pay for itself."""
    return width <= 0 or width >= MIN_FRAME_WIDTH


def frame_fragments(
    frags: list[StyleFrag],
    *,
    language: str = "",
    width: int = 0,
    unicode: bool = True,
    indent: str = "  ",
    surface: bool = True,
) -> list[StyleFrag]:
    """Wrap highlighted code fragments in the contained frame."""
    lines = _prepare(frags, width=width, indent=indent)
    if not lines:
        return []
    texts = ["".join(t for _, t in ln) for ln in lines]
    chip, pads, rule, _ = _layout(
        texts, language=language, width=width, unicode=unicode, indent=indent
    )
    sym = get_symbols(unicode=unicode)

    def paint(style: str) -> str:
        # Token classes already carry the surface background from the theme, so
        # they pass through untouched — composing a second class here would
        # change the style *string* and break callers that match on class name.
        # Only unstyled runs and padding need the bare surface.
        if style:
            return style
        return "class:code.surface" if surface else ""

    out: list[StyleFrag] = [("class:text.muted", chip)]
    for line, pad in zip(lines, pads, strict=False):
        out.append(("", "\n"))
        out.append(("", indent))
        out.append(("class:border.normal", sym.block_rail))
        out.append((paint(""), " "))
        for style, text in line:
            out.append((paint(style), text))
        if pad:
            out.append((paint(""), " " * pad))
    out.append(("", "\n"))
    out.append(("class:text.muted", rule))
    return out


def frame_plain(
    text: str,
    *,
    language: str = "",
    width: int = 0,
    unicode: bool = True,
    indent: str = "  ",
) -> str:
    """Plain-text frame — must match :func:`frame_fragments` column for column."""
    return "".join(
        t
        for _, t in frame_fragments(
            [("", text)],
            language=language,
            width=width,
            unicode=unicode,
            indent=indent,
            surface=False,
        )
    )
