"""The approval prompt — the surface that gates every privileged action.

Nothing in the suite constructed a ``CellKind.CONFIRMATION`` cell, which is how
a ``TypeError`` on this exact path survived: ``request_confirmation`` calls
``show_preview``, whose update branch built the cell with a ``details=``
argument ``make_cell`` does not accept. The drain swallows exceptions so a
worker thread cannot be killed by a redraw, so the failure was silent — the
prompt asking you to approve a command simply never rendered as a cell.
"""

from __future__ import annotations

import pytest

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.interactive import InteractivePresentation
from xsimon.ui.metrics import UiPreferences
from xsimon.ui.renderables import format_cell, format_cell_fragments
from xsimon.ui.state import StatusState

PREVIEW = "shell · rm -rf build/"


def _presentation() -> InteractivePresentation:
    return InteractivePresentation(
        model_label="m",
        mode="agent",
        workspace_label="/tmp",
        preferences=UiPreferences(),
    )


# --- the update path actually runs ---------------------------------------


def test_a_preview_produces_a_confirmation_cell():
    p = _presentation()
    p.show_preview(PREVIEW)
    p._process_updates(force=True)

    cell = p.state.active_cell
    assert cell is not None, "the approval prompt never became a cell"
    assert cell.kind is CellKind.CONFIRMATION
    assert PREVIEW in (cell.body or "")


def test_the_preview_text_survives_to_the_rendered_output():
    """You must be able to see what you are approving."""
    p = _presentation()
    p.show_preview(PREVIEW)
    p._process_updates(force=True)
    assert PREVIEW in format_cell(p.state.active_cell, unicode=True, width=80)


def test_a_preview_sets_the_awaiting_state():
    p = _presentation()
    p.show_preview(PREVIEW)
    p._process_updates(force=True)
    assert p.state.awaiting_confirmation is True
    assert p.state.status is StatusState.AWAITING_APPROVAL


def test_a_failing_update_does_not_swallow_the_rest_of_the_batch():
    """A raise mid-drain used to drop every update queued behind it."""
    p = _presentation()
    p.show_preview(PREVIEW)
    p.show_info("queued behind the preview")
    p._process_updates(force=True)

    rendered = " ".join(
        format_cell(c, unicode=True, width=80) for c in p.state.committed_cells
    )
    assert "queued behind the preview" in rendered
    assert p.state.active_cell is not None


# --- the renderer itself --------------------------------------------------


def _confirmation(body: str = PREVIEW, status: CellStatus = CellStatus.ACTIVE):
    cell = make_cell(
        CellKind.CONFIRMATION, title="Approval required", body=body, expandable=True
    )
    cell.status = status
    return cell


def test_confirmation_renders_what_is_being_approved():
    text = format_cell(_confirmation(), unicode=True, width=80)
    assert "approval" in text.lower()
    assert PREVIEW in text


@pytest.mark.parametrize(
    ("status", "word"),
    [
        (CellStatus.DENIED, "denied"),
        (CellStatus.CANCELLED, "cancelled"),
        (CellStatus.SUCCESS, "approved"),
    ],
)
def test_every_outcome_states_itself_in_words(status: CellStatus, word: str):
    """A decision surface may never rely on colour to say what was decided."""
    text = format_cell(_confirmation(status=status), unicode=True, width=80)
    assert word in text.lower()


def test_confirmation_is_legible_without_unicode():
    text = format_cell(_confirmation(), unicode=False, width=80)
    assert PREVIEW in text
    assert "approval" in text.lower()


def test_confirmation_carries_no_ansi_and_stays_within_the_width():
    from xsimon.ui.wrap import display_width

    for width in (40, 80, 120):
        text = format_cell(_confirmation(), unicode=True, width=width)
        assert "\x1b" not in text
        for line in text.split("\n"):
            assert display_width(line) < width


def test_confirmation_fragments_carry_semantic_styles_only():
    """Cells never hold ANSI; a renderer answering a prompt only picks a choice."""
    for style, text in format_cell_fragments(_confirmation(), unicode=True, width=80):
        assert "\x1b" not in text
        assert style == "" or style.startswith("class:")
