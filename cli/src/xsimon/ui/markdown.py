"""Prose-level markdown shaping for assistant text (Phase 9).

Fenced code belongs to :mod:`xsimon.ui.codeframe`; this module owns everything
else a model actually emits — ATX headings, bullet and ordered lists,
``**strong**`` spans and ``inline code``. Before it existed the markers reached
the terminal verbatim, so a heading read as the literal text ``### Plan``.

Two rules shape the design.

**A marker is dropped only when something else can carry its meaning.** ``###``
and ``**`` are noise once the text is bold, and bold is an SGR attribute that
survives ``DEPTH_1_BIT`` — so they go. Inline code has no such attribute: its
tint collapses to flat black at ``DEPTH_4_BIT`` and vanishes entirely at
``DEPTH_1_BIT``. Its backticks therefore stay, and only the span between them is
painted. Dropping them would render ``the `id` field`` and ``the id field``
identically on a colourless terminal, which is the one thing
``SIGNAL_CONSOLE``'s degradation contract forbids.

**Streaming and finalized renders must agree character for character.** Both go
through :func:`prose_spans`; the finalized path keeps the styles and the
streaming path joins the text. Parity is structural rather than a convention
someone has to remember. The cost is that a half-typed ``**bo`` reflows its own
line when the closing ``**`` arrives — confined to the line being written, and
the same behaviour every other streaming markdown renderer has.

Single ``*``/``_`` emphasis is deliberately not handled: ``_`` occurs inside
ordinary identifiers (``some_var_name``) and stripping it would corrupt prose
that was never markup.
"""

from __future__ import annotations

import re

from xsimon.ui.symbols import get_symbols
from xsimon.ui.wrap import MIN_WRAP_WIDTH, display_width, usable_width

StyleFrag = tuple[str, str]

_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_BULLET_RE = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_ORDERED_RE = re.compile(r"^(\s*)(\d{1,3}[.)])\s+(.*)$")
# Strong before code so `**a**` inside prose wins; a span must not be empty and
# must not start or end on whitespace, which keeps `2 * x * y` out of the match.
_INLINE_RE = re.compile(r"\*\*(\S|\S.*?\S)\*\*|`([^`\n]+)`")


def _leading_space(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _inline_spans(text: str, base: str) -> list[StyleFrag]:
    """Split *text* into styled spans, dropping strong markers, keeping ticks."""
    if not text:
        return []
    out: list[StyleFrag] = []
    pos = 0
    for m in _INLINE_RE.finditer(text):
        if m.start() > pos:
            out.append((base, text[pos : m.start()]))
        if m.group(1) is not None:
            # Markers dropped: `md.strong` is bold, which survives 1-bit colour.
            out.append(("class:md.strong", m.group(1)))
        else:
            # Ticks kept: the tint is the only other signal and it can vanish.
            out.append(("class:code.inline", f"`{m.group(2)}`"))
        pos = m.end()
    if pos < len(text):
        out.append((base, text[pos:]))
    return [f for f in out if f[1]]


def _line_spans(line: str, *, unicode: bool) -> tuple[list[StyleFrag], list[StyleFrag], str]:
    """Split one source line into (prefix, body, hanging-indent).

    The prefix is emitted verbatim on the first visual row and is never
    word-wrapped; continuation rows get the hanging indent instead, so a wrapped
    list item stays aligned under its own text rather than under its bullet.
    """
    m = _HEADING_RE.match(line)
    if m:
        return [], _inline_spans(m.group(2), "class:md.heading"), ""

    m = _BULLET_RE.match(line)
    if m:
        lead, rest = m.group(1), m.group(2)
        marker = f"{lead}{get_symbols(unicode=unicode).bullet} "
        return (
            [("class:text.muted", marker)],
            _inline_spans(rest, ""),
            " " * display_width(marker),
        )

    m = _ORDERED_RE.match(line)
    if m:
        lead, num, rest = m.group(1), m.group(2), m.group(3)
        marker = f"{lead}{num} "
        return (
            [("class:text.muted", marker)],
            _inline_spans(rest, ""),
            " " * display_width(marker),
        )

    lead = _leading_space(line)
    if lead:
        return [("", lead)], _inline_spans(line[len(lead) :], ""), lead
    return [], _inline_spans(line, ""), ""


def _hard_split(word: str, limit: int) -> list[str]:
    """Break a single word too long for the line, on cell boundaries."""
    parts: list[str] = []
    while display_width(word) > limit:
        cut = len(word)
        while cut > 1 and display_width(word[:cut]) > limit:
            cut -= 1
        parts.append(word[:cut])
        word = word[cut:]
    if word:
        parts.append(word)
    return parts


def _wrap_line(
    prefix: list[StyleFrag], body: list[StyleFrag], width: int, hang: str
) -> list[list[StyleFrag]]:
    """Word-wrap styled spans, preserving each span's style across the break."""
    prefix_w = display_width("".join(t for _, t in prefix))
    if width < MIN_WRAP_WIDTH or prefix_w + display_width(
        "".join(t for _, t in body)
    ) <= width:
        return [prefix + body]

    limit = max(1, width - max(prefix_w, display_width(hang)))
    tokens = [(s, w) for s, t in body for w in t.split(" ") if w]

    rows: list[list[StyleFrag]] = []
    current: list[StyleFrag] = []
    used = 0
    for style, word in tokens:
        for piece in _hard_split(word, limit):
            piece_w = display_width(piece)
            if current and used + 1 + piece_w > limit:
                rows.append(current)
                current, used = [], 0
            if current:
                # The separator takes the surrounding style only when both sides
                # agree, so an inline-code tint never bleeds into plain prose.
                current.append((style if current[-1][0] == style else "", " "))
                used += 1
            current.append((style, piece))
            used += piece_w
    if current or not rows:
        rows.append(current)

    out = [prefix + rows[0]]
    for row in rows[1:]:
        out.append([("", hang), *row] if hang else row)
    return out


def prose_spans(
    text: str, *, width: int = 0, indent: str = "", unicode: bool = True
) -> list[StyleFrag]:
    """Shape markdown prose into wrapped, styled, indented fragments.

    ``width <= 0`` disables wrapping (plain renderers and tests). Blank lines
    stay bare so the indent never becomes trailing whitespace.
    """
    if not text:
        return []
    budget = usable_width(width, indent) if width > 0 else 0
    out: list[StyleFrag] = []
    for i, line in enumerate(text.split("\n")):
        if i:
            out.append(("", "\n"))
        if not line.strip():
            continue
        prefix, body, hang = _line_spans(line, unicode=unicode)
        for j, row in enumerate(_wrap_line(prefix, body, budget, hang)):
            if j:
                out.append(("", "\n"))
            if indent:
                out.append(("", indent))
            out.extend(row)
    return [f for f in out if f[1]]


def prose_plain(
    text: str, *, width: int = 0, indent: str = "", unicode: bool = True
) -> str:
    """Text of :func:`prose_spans` — the streaming path's half of the parity."""
    return "".join(
        t for _, t in prose_spans(text, width=width, indent=indent, unicode=unicode)
    )
