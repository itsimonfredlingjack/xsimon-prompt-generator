"""Contained code-block frame, turn alignment, and live terminal width."""

from __future__ import annotations

import pytest

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.codeframe import MIN_FRAME_WIDTH, frame_fragments, should_frame
from xsimon.ui.interactive import DEFAULT_TERMINAL_WIDTH, InteractivePresentation
from xsimon.ui.metrics import UiPreferences
from xsimon.ui.renderables import format_cell, format_cell_fragments
from xsimon.ui.syntax import (
    finalize_markdown_fragments,
    has_pygments,
    highlight_code_fragments,
    render_assistant_streaming,
)
from xsimon.ui.theme import MONO_THEME, SYSTEM_THEME, XSIMON_THEME, resolve_theme
from xsimon.ui.wrap import display_width, wrap_code

MD = "Intro line.\n\n```python\ndef f(x):\n    return x * 2\n```\n\nOutro line."


def _assistant(body: str):
    cell = make_cell(CellKind.ASSISTANT_RESPONSE, body=body)
    cell.status = CellStatus.SUCCESS
    return cell


# --- frame structure -------------------------------------------------------


def test_frame_draws_rail_chip_and_rule():
    text = format_cell(_assistant(MD), unicode=True, width=76)
    assert "python " in text, "language chip missing"
    assert "▎ def f(x):" in text, "rail missing"
    assert "─" in text, "rule missing"


def test_frame_uses_ascii_fallback():
    text = format_cell(_assistant(MD), unicode=False, width=76)
    assert "| def f(x):" in text
    assert "▎" not in text and "─" not in text


def test_frame_skipped_when_terminal_too_narrow():
    assert should_frame(0) is True  # width unknown -> caller decides
    assert should_frame(MIN_FRAME_WIDTH) is True
    assert should_frame(MIN_FRAME_WIDTH - 1) is False
    text = format_cell(_assistant(MD), unicode=True, width=MIN_FRAME_WIDTH - 1)
    assert "▎" not in text


LONG_CODE = (
    "```python\n"
    "    result = compute(alpha, beta, gamma, delta, epsilon, zeta, eta, theta)\n"
    "```"
)


@pytest.mark.parametrize("width", [24, 30, 40, 60, 80, 120, 200])
@pytest.mark.parametrize("body", [MD, LONG_CODE], ids=["fits", "overflows"])
def test_rendered_lines_never_touch_the_final_column(width: int, body: str):
    """Writing the last cell makes many terminals auto-wrap the cursor.

    A padded background band fills every column it is given, so the band is
    exactly what would trip this — hence a strict `<`, not `<=`.
    """
    text = format_cell(_assistant(body), unicode=True, width=width)
    for line in text.split("\n"):
        assert display_width(line) < width


def test_blank_lines_carry_no_trailing_whitespace():
    text = format_cell(_assistant(MD), unicode=True, width=76)
    for line in text.split("\n"):
        if not line.strip():
            assert line == "", f"blank line has trailing whitespace: {line!r}"


# --- streaming / finalize parity -------------------------------------------


@pytest.mark.parametrize("width", [0, 30, 60, 80, 200])
def test_streaming_and_finalized_text_are_identical(width: int):
    """Divergence here reflows the transcript the moment a response completes."""
    finalized = "".join(
        t for _, t in finalize_markdown_fragments(MD, width=width, indent="  ")
    )
    streamed = render_assistant_streaming(MD, width=width, indent="  ")
    assert finalized == streamed


def test_in_progress_fence_gets_rail_but_no_chip_or_rule():
    # Chip and rule shrink to content, so emitting them mid-stream would make
    # them jitter on every longer line. The rail is fixed width.
    partial = MD[: MD.find("return")]
    out = render_assistant_streaming(partial, width=76, indent="  ")
    assert "▎ def f(x):" in out
    assert "python ─" not in out


# --- turn alignment --------------------------------------------------------


def test_user_and_assistant_bodies_share_one_column():
    user = make_cell(CellKind.USER_TASK, body="a question")
    user.status = CellStatus.SUCCESS
    u_body = format_cell(user, unicode=True, width=76).split("\n")[1]
    a_body = format_cell(_assistant("an answer"), unicode=True, width=76).split("\n")[1]
    lead = len(u_body) - len(u_body.lstrip())
    assert lead == 2
    assert len(a_body) - len(a_body.lstrip()) == lead


# --- diff band -------------------------------------------------------------


def test_diff_bands_changed_rows_to_a_shared_width():
    cell = make_cell(CellKind.EDIT_PREVIEW, title="a.css")
    cell.details = "  ctx\n- a removed line that is long\n+ short\n  ctx2"
    cell.expanded = True
    changed = [
        (s, t)
        for s, t in format_cell_fragments(cell, unicode=True, width=76)
        if s in {"class:diff.added", "class:diff.removed"}
    ]
    assert len(changed) == 2
    widths = {display_width(t) for _, t in changed}
    assert len(widths) == 1, "changed rows must pad to one rectangle"


def test_diff_keeps_markers_for_colourless_terminals():
    cell = make_cell(CellKind.EDIT_PREVIEW, title="a.css")
    cell.details = "- gone\n+ added"
    cell.expanded = True
    text = format_cell(cell, unicode=True, width=76)
    assert "[+]" in text and "[-]" in text


def test_diff_context_rows_are_not_padded():
    cell = make_cell(CellKind.EDIT_PREVIEW, title="a.css")
    cell.details = "  ctx\n+ a much longer added line here"
    cell.expanded = True
    ctx_rows = [
        t
        for s, t in format_cell_fragments(cell, unicode=True, width=76)
        if s == "class:diff.context"
    ]
    assert ctx_rows and all(t == t.rstrip() for t in ctx_rows)


# --- palette ---------------------------------------------------------------


@pytest.mark.skipif(not has_pygments(), reason="pygments required")
def test_numbers_no_longer_share_the_string_colour():
    styles = {
        s: t for s, t in finalize_markdown_fragments("```python\nn = 42\n```") if s
    }
    assert "class:code.number" in styles
    assert styles["class:code.number"].strip() == "42"


@pytest.mark.skipif(not has_pygments(), reason="pygments required")
def test_definition_and_builtin_are_distinguishable():
    styles = {
        s for s, _ in finalize_markdown_fragments("```python\ndef g():\n    print(1)\n```") if s
    }
    assert {"class:code.keyword", "class:code.function", "class:code.builtin"} <= styles


@pytest.mark.parametrize("theme", [XSIMON_THEME, SYSTEM_THEME, MONO_THEME])
def test_every_theme_defines_the_new_classes(theme):
    d = theme.to_style_dict()
    for cls in (
        "code.surface",
        "code.number",
        "code.function",
        "code.builtin",
        "code.operator",
    ):
        assert cls in d


def test_mono_theme_uses_no_colour_so_structure_must_carry():
    d = MONO_THEME.to_style_dict()
    for cls in ("code.surface", "code.number", "code.keyword", "diff.added"):
        assert "#" not in d[cls] and "bg:" not in d[cls]
    # ...and the block is still legible as a block.
    _, tokens = resolve_theme("mono")
    assert tokens is MONO_THEME
    assert "▎" in format_cell(_assistant(MD), unicode=True, width=76)


# --- code wrapping ---------------------------------------------------------


def test_wrap_code_splits_at_characters_not_words():
    assert wrap_code("abcdefghij", 4) == ["abcd", "efgh", "ij"]
    assert wrap_code("short", 40) == ["short"]
    assert wrap_code("a\nb", 0) == ["a", "b"]


def test_frame_of_empty_code_is_empty():
    assert frame_fragments([], language="python", width=60) == []


# --- live terminal width ---------------------------------------------------


def _presentation():
    return InteractivePresentation(
        model_label="m", mode="agent", workspace_label="/tmp",
        preferences=UiPreferences(),
    )


def test_width_is_read_from_the_live_output():
    p = _presentation()

    class _Out:
        class _S:
            columns = 200

        def get_size(self):
            return self._S()

    class _App:
        output = _Out()

    p._app = _App()
    assert p._refresh_terminal_width() == 200


def test_width_falls_back_when_measurement_fails():
    p = _presentation()

    class _App:
        class output:  # noqa: N801
            @staticmethod
            def get_size():
                raise OSError("no tty")

    p._app = _App()
    assert p._refresh_terminal_width() == DEFAULT_TERMINAL_WIDTH


def test_resize_drops_the_width_keyed_caches():
    p = _presentation()
    p._shell_cache = "stale"
    p._shell_cache_key = ("stale",)

    class _Out:
        class _S:
            columns = 123

        def get_size(self):
            return self._S()

    class _App:
        output = _Out()

    p._app = _App()
    p._refresh_terminal_width()
    assert p._shell_cache is None and p._shell_cache_key is None


# --- wrapped rows fill the width ------------------------------------------

@pytest.mark.parametrize("width", [40, 60, 87, 120])
def test_wrapped_code_rows_fill_the_budget(width: int):
    """A row must break at the width, not wherever the lexer ended a token.

    Splitting each fragment against the whole budget rather than the room left
    on the row pushed any token that did not fit the remainder onto the next row
    whole, leaving rows a third short and every wrapped block taller than needed.
    """
    # Many short tokens: the lexer boundaries are exactly what used to dictate
    # the break, so a filled row has to span several of them.
    src = "values = [" + ", ".join(f"'item{i:02}'" for i in range(40)) + "]"
    frags = frame_fragments(
        highlight_code_fragments(src, "python"),
        language="python",
        width=width,
        unicode=True,
    )
    rows = [r for r in "".join(t for _, t in frags).split("\n") if r.startswith("  \u258e")]
    assert len(rows) > 1, "expected the line to wrap"
    widths = {display_width(r) for r in rows[:-1]}
    assert len(widths) == 1, f"continuation rows disagree on width: {sorted(widths)}"
    full = widths.pop()
    assert full < width, "a row must never touch the final column"
    assert full >= width - 4, f"rows only reach {full} of {width}"


def test_wrapping_preserves_every_character():
    """Filling rows must not drop or duplicate source characters."""
    src = "x = " + "".join(f"'{i:03}'," for i in range(40))
    frags = frame_fragments(
        [("class:code.string", src)], language="python", width=50, unicode=True
    )
    rendered = "".join(t for s, t in frags if s == "class:code.string")
    assert rendered == src
