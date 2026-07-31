"""The history viewport follows the tail of the transcript.

A ``FormattedTextControl`` renders from the top of its content and never scrolls
by itself. Without an anchor the window showed the *oldest* lines forever, so
everything a long turn produced landed below the fold and could not be reached —
the newest output was the one thing that could never be seen.
"""

from __future__ import annotations

from prompt_toolkit.layout.containers import Window, WritePosition
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.mouse_handlers import MouseHandlers
from prompt_toolkit.layout.screen import Screen

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.interactive import CURSOR_ANCHOR, InteractivePresentation
from xsimon.ui.metrics import UiPreferences

WINDOW_H = 10
WINDOW_W = 40


def _presentation(n_turns: int = 12) -> InteractivePresentation:
    p = InteractivePresentation(
        model_label="m",
        mode="agent",
        workspace_label="/tmp",
        preferences=UiPreferences(),
    )
    for i in range(n_turns):
        cell = make_cell(CellKind.USER_TASK, body=f"turn{i:02d}")
        cell.status = CellStatus.SUCCESS
        p.state.committed_cells.append(cell)
    return p


def _render(frags) -> list[str]:
    """Draw *frags* into a short window exactly as the real layout does."""
    window = Window(
        content=FormattedTextControl(lambda: frags, focusable=False, show_cursor=False),
        wrap_lines=True,
        always_hide_cursor=True,
    )
    screen = Screen()
    window.write_to_screen(
        screen, MouseHandlers(), WritePosition(0, 0, WINDOW_W, WINDOW_H), "", False, 0
    )
    return [
        "".join(screen.data_buffer[y][x].char for x in range(WINDOW_W)).rstrip()
        for y in range(WINDOW_H)
    ]


def test_anchor_is_appended_to_a_live_transcript():
    frags = _presentation()._history_fragments()
    assert frags[-1] == (CURSOR_ANCHOR, "")


def test_anchor_carries_no_text():
    """It must not disturb the flattened transcript or its width budget."""
    p = _presentation()
    assert "".join(t for _, t in p._history_fragments()) == p._history_text()
    assert CURSOR_ANCHOR not in p._history_text()


def test_home_screen_is_not_anchored_to_its_own_bottom():
    p = _presentation(n_turns=0)
    assert all(s != CURSOR_ANCHOR for s, _ in p._history_fragments())


def test_viewport_shows_the_newest_lines_not_the_oldest():
    p = _presentation()
    rows = [r for r in _render(p._history_fragments()) if r.strip()]
    assert rows, "expected rendered content"
    assert any("turn11" in r for r in rows), "newest turn must be visible"
    assert not any("turn00" in r for r in rows), "should have scrolled past the oldest"


def test_without_the_anchor_the_newest_output_is_unreachable():
    """Guards the regression directly: drop the anchor and the tail vanishes."""
    p = _presentation()
    unanchored = [f for f in p._history_fragments() if f[0] != CURSOR_ANCHOR]
    rows = [r for r in _render(unanchored) if r.strip()]
    assert not any("turn11" in r for r in rows)


def test_scrolling_up_still_moves_the_view():
    p = _presentation()
    bottom = _render(p._history_fragments())
    p._scroll_offset = 12
    scrolled = _render(p._history_fragments())
    assert scrolled != bottom
    assert not any("turn11" in r for r in scrolled), "scroll-up must leave the tail"
