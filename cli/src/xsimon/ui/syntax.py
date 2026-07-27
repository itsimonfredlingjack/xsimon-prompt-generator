"""Safe syntax-aware rendering for completed content (Phase 9).

Uses Pygments when available. Never executes Markdown or model escape sequences.
Streaming tokens are NOT highlighted — only finalized blocks.
"""

from __future__ import annotations

import re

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

        style_map = {
            Token.Keyword: "class:code.keyword",
            Token.Name.Function: "class:code.keyword",
            Token.Name.Class: "class:code.keyword",
            Token.String: "class:code.string",
            Token.Literal.String: "class:code.string",
            Token.Comment: "class:code.comment",
            Token.Number: "class:code.string",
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


def finalize_markdown_fragments(text: str) -> list[tuple[str, str]]:
    """Finalize assistant markdown as prompt_toolkit style fragments.

    Closed fences are lexed via :func:`highlight_code_fragments` so
    ``class:code.keyword`` / ``code.string`` / ``code.comment`` survive into
    FormattedTextControl. Prose and fence markers are unstyled (``""``) for the
    caller to paint as ``class:text.primary``. Never used while streaming.
    """
    text = sanitize_text(text)
    if not text:
        return []
    if not has_pygments():
        return [("", text)]

    try:
        fragments: list[tuple[str, str]] = []
        pos = 0
        for m in _FENCE_RE.finditer(text):
            if m.start() > pos:
                fragments.append(("", text[pos : m.start()]))
            lang = m.group(1) or ""
            body = m.group(2)
            fragments.append(("", f"```{lang}\n"))
            fragments.extend(highlight_code_fragments(body, lang))
            fragments.append(("", "```"))
            pos = m.end()
        if pos < len(text):
            fragments.append(("", text[pos:]))
        return fragments or [("", text)]
    except Exception:
        return [("", text)]


def incomplete_fence_open(text: str) -> bool:
    """True if an unclosed ``` fence is present (streaming)."""
    count = text.count("```")
    return count % 2 == 1


def render_assistant_streaming(text: str) -> str:
    """Stable streaming render — no highlighting, no half-open fence jitter.

    Closed fences are shown as plain monospaced blocks (language tag kept).
    An unclosed fence is shown as plain text without a dangling ``` so the
    visible region does not reflow when the closing fence arrives.
    """
    text = sanitize_text(text)
    if not text:
        return ""
    if not incomplete_fence_open(text):
        return text
    # Split on last opening fence; keep prior committed text stable
    idx = text.rfind("```")
    if idx < 0:
        return text
    before = text[:idx]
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
    # Present incomplete code as plain indented block (no fence markers)
    if body:
        return (before.rstrip("\n") + "\n" + body).lstrip("\n") if before else body
    return before.rstrip("\n")
