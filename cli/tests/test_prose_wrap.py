"""Word-aware prose wrapping and markdown fence presentation."""

from __future__ import annotations

import re

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.renderables import format_cell
from xsimon.ui.syntax import finalize_markdown_fragments
from xsimon.ui.wrap import MIN_WRAP_WIDTH, display_width, wrap_prose

# The regression from the reported screenshot: "olika" split into "olik" + "a".
SWEDISH = (
    "Absolut! Här är ett kort exempel på en Python-funktion som beräknar "
    "fakulteten för ett tal. Jag har inkluderat lite kommentarer och olika "
    "datatyper för att visa hur highlightningen ser ut:"
)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text)


def test_wrap_never_splits_a_word():
    wrapped = wrap_prose(SWEDISH, 76)
    assert _words(wrapped) == _words(SWEDISH)
    assert "olika" in wrapped


def test_wrap_respects_width():
    for line in wrap_prose(SWEDISH, 76).split("\n"):
        assert display_width(line) <= 76


def test_wrap_disabled_for_zero_and_narrow_widths():
    assert wrap_prose("a b c d", 0) == "a b c d"
    assert wrap_prose("a b c d", MIN_WRAP_WIDTH - 1) == "a b c d"


def test_wrap_preserves_blank_lines_and_indent():
    assert wrap_prose("a\n\nb", 40) == "a\n\nb"
    lines = wrap_prose("    - a bullet item that is quite long here", 24).split("\n")
    assert all(line.startswith("    ") for line in lines)


def test_wrap_hard_splits_an_oversized_token():
    # A single unbreakable token still has to fit the terminal.
    lines = wrap_prose("x" * 30, 20).split("\n")
    assert lines == ["x" * 20, "x" * 10]


def test_wrap_measures_double_width_characters():
    # Ten CJK glyphs occupy 20 cells, so they cannot share a 24-cell line
    # with another ten.
    text = "日本語のテキストです これは長い行です"
    for line in wrap_prose(text, 24).split("\n"):
        assert display_width(line) <= 24


def test_fence_markers_are_not_shown():
    md = 'Here:\n\n```python\ndef f():\n    return 1\n```\n\nDone.'
    frags = finalize_markdown_fragments(md)
    text = "".join(t for _, t in frags)
    assert "```" not in text
    assert "def f()" in text
    assert "Done." in text


def test_fenced_code_keeps_token_styles():
    md = '```python\ndef f():\n    return 1\n```'
    styles = {s for s, _ in finalize_markdown_fragments(md) if s}
    assert "class:code.keyword" in styles


def test_fenced_code_is_left_intact_when_it_fits():
    long_call = "    result = some_function(argument_one, argument_two, arg_three)"
    md = f"prose here\n\n```python\n{long_call}\n```"
    text = "".join(t for _, t in finalize_markdown_fragments(md, width=100))
    assert long_call in text


def test_fenced_code_is_char_wrapped_not_word_wrapped():
    # Code that overflows the frame is wrapped so the rail stays intact, but at
    # the character boundary — never re-flowed at spaces like prose, which would
    # imply structure the source does not have.
    long_call = "    result = some_function(argument_one, argument_two, arg_three)"
    md = f"```python\n{long_call}\n```"
    text = "".join(t for _, t in finalize_markdown_fragments(md, width=30))
    rows = [ln for ln in text.split("\n") if "▎" in ln]
    assert len(rows) > 1, "expected the long line to wrap"
    # The rail repeats on every continuation row.
    assert all(ln.lstrip().startswith("▎") for ln in rows)
    # Rejoining the code content reproduces the original source exactly.
    rejoined = "".join(ln.split("▎ ", 1)[1].rstrip() for ln in rows)
    assert rejoined.replace(" ", "") == long_call.replace(" ", "")


def test_assistant_cell_wraps_prose_at_width():
    cell = make_cell(CellKind.ASSISTANT_RESPONSE, body=SWEDISH)
    cell.status = CellStatus.SUCCESS
    narrow = format_cell(cell, unicode=True, width=60)
    assert _words(narrow)[-1] == _words(SWEDISH)[-1]
    for line in narrow.split("\n"):
        assert display_width(line) <= 60


def test_cell_rendering_unwrapped_by_default():
    # Callers that pass no width (plain renderers, tests) are unaffected.
    cell = make_cell(CellKind.ASSISTANT_RESPONSE, body=SWEDISH)
    cell.status = CellStatus.SUCCESS
    assert SWEDISH in format_cell(cell, unicode=True)
