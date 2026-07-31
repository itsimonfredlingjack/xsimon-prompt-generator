"""Word-aware prose wrapping with terminal-cell measurement (Phase 9).

Presentation-only. ``prompt_toolkit``'s ``Window(wrap_lines=True)`` breaks at the
character boundary, which splits words mid-token ("olika" → "olik" + "a"). Prose
is pre-wrapped here so the terminal never has to make that decision.

Code is deliberately NOT wrapped: re-flowing source changes its meaning, so long
code lines fall through to the terminal's own character wrap.
"""

from __future__ import annotations

try:  # pragma: no cover - exercised via wcwidth presence in the venv
    from wcwidth import wcswidth as _wcswidth
except ImportError:  # pragma: no cover - graceful degradation

    def _wcswidth(s: str) -> int:  # type: ignore[misc]
        return len(s)


# Minimum usable text column; below this we decline to wrap rather than emit
# one-character-per-line garbage in a very narrow terminal.
MIN_WRAP_WIDTH = 20

# Never write the terminal's final cell. Filling it makes the cursor auto-wrap
# on many terminals, which shows up as phantom blank lines or a one-column
# drift — and a padded background band fills every cell it is given.
EDGE_RESERVE = 1


def usable_width(width: int, indent: str = "") -> int:
    """Columns available for content, leaving the final cell untouched."""
    if width <= 0:
        return 0
    return max(1, width - display_width(indent) - EDGE_RESERVE)


def display_width(text: str) -> int:
    """Terminal cell width of *text* (CJK/emoji aware, never negative)."""
    if not text:
        return 0
    w = _wcswidth(text)
    if w < 0:  # unprintable control chars — fall back to length
        return len(text)
    return w


def _leading_space(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _wrap_one_line(line: str, width: int) -> list[str]:
    """Wrap a single source line, preserving its leading indent on wraps."""
    if display_width(line) <= width:
        return [line]

    indent = _leading_space(line)
    body = line[len(indent) :]
    # A pathological indent leaves no room for text; give up on this line.
    if display_width(indent) >= width - 4:
        return [line]

    limit = width - display_width(indent)
    out: list[str] = []
    current = ""
    for word in body.split(" "):
        if not current:
            candidate = word
        else:
            candidate = f"{current} {word}"
        if display_width(candidate) <= limit:
            current = candidate
            continue
        if current:
            out.append(indent + current)
        # A single word longer than the line: hard-split it rather than
        # letting the terminal do it at an arbitrary column.
        while display_width(word) > limit:
            cut = len(word)
            while cut > 1 and display_width(word[:cut]) > limit:
                cut -= 1
            out.append(indent + word[:cut])
            word = word[cut:]
        current = word
    if current or not out:
        out.append(indent + current)
    return out


def indent_lines(text: str, indent: str) -> str:
    """Prefix non-empty lines with *indent*, leaving blank lines bare.

    Blank lines stay bare so an indent never becomes trailing whitespace.
    """
    if not indent or not text:
        return text
    return "\n".join(f"{indent}{ln}" if ln else ln for ln in text.split("\n"))


def wrap_code(text: str, width: int) -> list[str]:
    """Character-wrap code lines to *width*, preserving order.

    Code is wrapped at the character boundary, never the word boundary: a line
    of source has no word-flow to respect, and breaking at spaces would imply
    structure that is not there. Callers repeat the gutter on continuation rows
    so the block stays visually contained.

    ``width <= 0`` returns the lines unchanged.
    """
    lines = text.split("\n")
    if width < 1:
        return lines
    out: list[str] = []
    for line in lines:
        if display_width(line) <= width:
            out.append(line)
            continue
        rest = line
        while display_width(rest) > width:
            cut = len(rest)
            while cut > 1 and display_width(rest[:cut]) > width:
                cut -= 1
            out.append(rest[:cut])
            rest = rest[cut:]
        if rest:
            out.append(rest)
    return out


def wrap_prose(text: str, width: int) -> str:
    """Word-wrap *text* to *width* columns, preserving existing line breaks.

    ``width <= 0`` disables wrapping entirely (the default for non-interactive
    renderers and for tests that assert on unwrapped output).
    """
    if not text or width < MIN_WRAP_WIDTH:
        return text
    lines: list[str] = []
    for line in text.split("\n"):
        if not line:
            lines.append(line)
            continue
        lines.extend(_wrap_one_line(line, width))
    return "\n".join(lines)
