"""Safe syntax-aware rendering for completed content (Phase 9).

Uses Pygments when available. Never executes Markdown or model escape sequences.
Streaming tokens are NOT highlighted — only finalized blocks.
"""

from __future__ import annotations

import re

from xsimon.ui.markdown import prose_plain, prose_spans
from xsimon.ui.wrap import indent_lines

# Control chars except tab/newline
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FENCE_RE = re.compile(
    r"```([a-zA-Z0-9_+-]*)\n(.*?)```",
    re.DOTALL,
)


def sanitize_text(text: str) -> str:
    """Strip dangerous control characters from model/tool output for display."""
    if not text:
        return ""
    # Drop ANSI CSI/OSC already handled by strip_ansi in renderables; also strip C0
    return _CTRL_RE.sub("", text)


def has_pygments() -> bool:
    try:
        import pygments  # noqa: F401

        return True
    except ImportError:
        return False


def highlight_code(
    code: str,
    language: str = "",
    *,
    color: bool = True,
) -> str:
    """Return plain text with optional ANSI from Pygments Terminal formatter.

    Used for plain mode and diagnostics. Interactive path prefers
    ``highlight_code_tokens`` for prompt_toolkit styles.
    """
    code = sanitize_text(code)
    if not color or not has_pygments():
        return code
    try:
        from pygments import highlight
        from pygments.formatters import TerminalFormatter
        from pygments.lexers import get_lexer_by_name, guess_lexer
        from pygments.util import ClassNotFound

        try:
            lexer = get_lexer_by_name(language or "text")
        except ClassNotFound:
            try:
                lexer = guess_lexer(code)
            except ClassNotFound:
                return code
        return highlight(code, lexer, TerminalFormatter())
    except Exception:
        return code


def highlight_code_fragments(
    code: str,
    language: str = "",
) -> list[tuple[str, str]]:
    """Return prompt_toolkit-style (style, text) fragments for completed code."""
    code = sanitize_text(code)
    if not has_pygments():
        return [("", code)]
    try:
        from pygments import lex
        from pygments.lexers import TextLexer, get_lexer_by_name
        from pygments.token import Token
        from pygments.util import ClassNotFound

        try:
            lexer = get_lexer_by_name(language or "text")
        except ClassNotFound:
            lexer = TextLexer()

        # MOST SPECIFIC FIRST. Matching below is a first-match-wins linear scan
        # in which subtypes match their parent (`tok in t`), so a broad entry
        # placed early silently shadows every narrower one after it.
        style_map = {
            Token.Comment: "class:code.comment",
            Token.Name.Function: "class:code.function",
            Token.Name.Class: "class:code.function",
            Token.Name.Decorator: "class:code.function",
            Token.Name.Builtin: "class:code.builtin",
            Token.Name.Tag: "class:code.builtin",
            Token.Keyword: "class:code.keyword",
            Token.Operator: "class:code.operator",
            Token.Punctuation: "class:code.operator",
            Token.Number: "class:code.number",
            Token.String: "class:code.string",
        }
        fragments: list[tuple[str, str]] = []
        for tok, value in lex(code, lexer):
            if not value:
                continue
            style = ""
            for t, s in style_map.items():
                if tok in t or tok is t:
                    style = s
                    break
            fragments.append((style, value))
        return fragments or [("", code)]
    except Exception:
        return [("", code)]


def highlight_diff_lines(diff: str) -> list[tuple[str, str]]:
    """Style unified diff lines with semantic tokens (readable without color)."""
    fragments: list[tuple[str, str]] = []
    for line in sanitize_text(diff).splitlines(keepends=True):
        if line.startswith("+") and not line.startswith("+++"):
            fragments.append(("class:diff.added", line))
        elif line.startswith("-") and not line.startswith("---"):
            fragments.append(("class:diff.removed", line))
        elif line.startswith("@@"):
            fragments.append(("class:diff.context", line))
        else:
            fragments.append(("class:diff.context", line))
    if not fragments:
        return [("", "")]
    return fragments


def finalize_markdown_display(text: str, *, color: bool = True) -> str:
    """Cheap finalized assistant body: highlight closed fences only.

    String/ANSI path for plain mode and diagnostics. Interactive rendering uses
    :func:`finalize_markdown_fragments` so token styles are not flattened.
    """
    text = sanitize_text(text)
    if not color or not has_pygments():
        return text

    def _repl(m: re.Match[str]) -> str:
        lang = m.group(1) or ""
        body = m.group(2)
        return f"```{lang}\n{highlight_code(body, lang, color=color)}```"

    try:
        return _FENCE_RE.sub(_repl, text)
    except Exception:
        return text


def _prose_spans(
    text: str, width: int, indent: str, unicode: bool
) -> list[tuple[str, str]]:
    """Markdown-shaped prose fragments (headings, lists, strong, inline code)."""
    return prose_spans(text, width=width, indent=indent, unicode=unicode)


def _prose(text: str, width: int, indent: str, unicode: bool = True) -> str:
    """Text of :func:`_prose_spans`. Both paths must agree column for column."""
    return prose_plain(text, width=width, indent=indent, unicode=unicode)


def _prose_fallback(text: str, indent: str) -> list[tuple[str, str]]:
    """Last-resort rendering: indented plain text, no parsing at all.

    A fallback has to be strictly simpler than whatever it is catching for.
    These handlers used to re-run the markdown shaper — one of the things inside
    the ``try`` — so if that was what raised, the handler raised the same
    exception again and it escaped the guard that existed to stop it. Text still
    reaches the user here; only the shaping is given up.
    """
    return [("", indent_lines(sanitize_text(text), indent))]


def finalize_markdown_fragments(
    text: str, *, width: int = 0, unicode: bool = True, indent: str = ""
) -> list[tuple[str, str]]:
    """Finalize assistant markdown as prompt_toolkit style fragments.

    Closed fences are lexed via :func:`highlight_code_fragments` so
    ``class:code.keyword`` / ``code.string`` / ``code.comment`` survive into
    FormattedTextControl. Prose is unstyled (``""``) for the caller to paint as
    ``class:text.primary``. Never used while streaming.

    The ``` fence markers are markdown *source*: the block is already set apart
    by its syntax colors, so the glyphs are dropped rather than shown verbatim.
    Prose between fences is shaped by :mod:`xsimon.ui.markdown` on the same
    principle — headings and ``**strong**`` lose their markers to a weight.

    *width* > 0 word-wraps prose segments to that column. Code inside fences is
    never wrapped — re-flowing source would change it.
    """
    text = sanitize_text(text)
    if not text:
        return []
    if not has_pygments():
        return _prose_spans(text, width, indent, unicode)

    try:
        from xsimon.ui.codeframe import frame_fragments, should_frame

        framed = should_frame(width)
        fragments: list[tuple[str, str]] = []
        pos = 0
        for m in _FENCE_RE.finditer(text):
            if m.start() > pos:
                fragments.extend(
                    _prose_spans(text[pos : m.start()], width, indent, unicode)
                )
            lang = m.group(1) or ""
            body = m.group(2)
            code = highlight_code_fragments(body, lang)
            if framed:
                fragments.extend(
                    frame_fragments(
                        code,
                        language=lang,
                        width=width,
                        unicode=unicode,
                        indent=indent or "  ",
                    )
                )
            else:
                fragments.extend(code)
            pos = m.end()
        if pos < len(text):
            fragments.extend(_prose_spans(text[pos:], width, indent, unicode))
        return fragments or _prose_spans(text, width, indent, unicode)
    except Exception:
        return _prose_fallback(text, indent)


def incomplete_fence_open(text: str) -> bool:
    """True if an unclosed ``` fence is present (streaming)."""
    count = text.count("```")
    return count % 2 == 1


def strip_closed_fence_markers(
    text: str, *, width: int = 0, unicode: bool = True, indent: str = ""
) -> str:
    """Replace closed fences with their framed body, dropping the ``` markers.

    Streaming and finalized renders must agree character-for-character, or the
    transcript reflows the instant a response completes. A closed fence is
    final, so it can carry the full frame safely even mid-stream.
    """
    if "```" not in text:
        return _prose(text, width, indent, unicode)
    from xsimon.ui.codeframe import frame_plain, should_frame

    framed = should_frame(width)

    def _sub(m: re.Match[str]) -> str:
        if not framed:
            return m.group(2)
        return frame_plain(
            m.group(2),
            language=m.group(1) or "",
            width=width,
            unicode=unicode,
            indent=indent or "  ",
        )

    out: list[str] = []
    pos = 0
    for m in _FENCE_RE.finditer(text):
        if m.start() > pos:
            out.append(_prose(text[pos : m.start()], width, indent, unicode))
        out.append(_sub(m))
        pos = m.end()
    if pos < len(text):
        out.append(_prose(text[pos:], width, indent, unicode))
    return "".join(out)


def _rail_only(body: str, *, unicode: bool, indent: str = "  ") -> str:
    """Gutter an in-progress fence without the chip or closing rule.

    The frame shrinks to its content, so chip and rule widths would change
    every time a longer line streams in. The rail is fixed width: applying it
    alone keeps code at its final horizontal position while the block grows,
    and only the chip and rule appear when the fence closes.
    """
    from xsimon.ui.codeframe import RAIL_WIDTH  # noqa: F401  (documents the 2 cols)
    from xsimon.ui.symbols import get_symbols

    sym = get_symbols(unicode=unicode)
    return "\n".join(f"{indent}{sym.block_rail} {ln}" for ln in body.split("\n"))


def render_assistant_streaming(
    text: str, *, width: int = 0, unicode: bool = True, indent: str = ""
) -> str:
    """Stable streaming render — no highlighting, no half-open fence jitter.

    Closed fences carry the full contained frame. An unclosed fence gets the
    rail only, so its code sits at its final column while still growing.
    """
    text = sanitize_text(text)
    if not text:
        return ""
    if not incomplete_fence_open(text):
        return strip_closed_fence_markers(
            text, width=width, unicode=unicode, indent=indent
        )
    # Split on last opening fence; keep prior committed text stable
    idx = text.rfind("```")
    if idx < 0:
        return _prose(text, width, indent, unicode)
    before = strip_closed_fence_markers(
        text[:idx], width=width, unicode=unicode, indent=indent
    )
    after = text[idx + 3 :]
    # Drop language tag line from the incomplete block for display stability
    if after.startswith("\n"):
        body = after[1:]
    elif "\n" in after:
        first, rest = after.split("\n", 1)
        # first may be language id
        body = rest if first.strip().isalnum() or not first.strip() else after
    else:
        body = after  # incomplete language tag only — hide fence glyph
        return before.rstrip("\n")
    # In-progress code: rail only, no chip or closing rule (see _rail_only).
    if body:
        railed = _rail_only(body, unicode=unicode, indent=indent or "  ")
        return (before.rstrip("\n") + "\n" + railed).lstrip("\n") if before else railed
    return before.rstrip("\n")
