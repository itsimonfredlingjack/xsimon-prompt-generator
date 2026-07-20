"""Semantic color fragments for Signal Console (presentation only)."""

from __future__ import annotations

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.renderables import (
    format_cell,
    format_cell_fragments,
    fragments_to_text,
)
from xsimon.ui.shell import (
    format_home_workspace_fragments,
    format_working_header_fragments,
)
from xsimon.ui.theme import resolve_theme


def _styles(frags) -> set[str]:
    return {s for s, t in frags if s and t}


def test_fragment_text_matches_format_cell():
    cases = [
        make_cell(CellKind.USER_TASK, body="Find auth"),
        make_cell(
            CellKind.ASSISTANT_RESPONSE,
            body="Hello\nworld",
            status=CellStatus.SUCCESS,
        ),
        make_cell(CellKind.TOOL_GROUP, title="Working", status=CellStatus.SUCCESS),
        make_cell(CellKind.EDIT_PREVIEW, title="a.py"),
        make_cell(CellKind.COMMAND_PREVIEW, title="pytest"),
        make_cell(
            CellKind.VALIDATION_RESULT,
            summary="ok",
            status=CellStatus.SUCCESS,
        ),
        make_cell(CellKind.ERROR, body="boom"),
        make_cell(CellKind.COMPLETION, summary="done"),
    ]
    cases[2].steps = [
        {"tool": "grep", "label": "grep x", "status": "success"},
        {"tool": "read_file", "label": "read", "status": "failed"},
    ]
    cases[3].details = "+ new\n- old\n context"
    cases[3].meta = {"fingerprint": "abc"}

    for cell in cases:
        plain = format_cell(cell, unicode=True)
        frags = format_cell_fragments(cell, unicode=True)
        assert fragments_to_text(frags) == plain, cell.kind


def test_user_and_brand_styles():
    user = make_cell(CellKind.USER_TASK, body="hi")
    us = _styles(format_cell_fragments(user))
    assert "class:text.muted" in us
    assert "class:text.primary" in us

    asst = make_cell(
        CellKind.ASSISTANT_RESPONSE, body="ok", status=CellStatus.SUCCESS
    )
    assert "class:brand" in _styles(format_cell_fragments(asst))


def test_tool_timeline_status_colors():
    cell = make_cell(CellKind.TOOL_GROUP, title="Work", status=CellStatus.ACTIVE)
    cell.steps = [
        {"tool": "grep", "label": "g", "status": "success"},
        {"tool": "read_file", "label": "r", "status": "running"},
        {"tool": "shell", "label": "s", "status": "failed"},
    ]
    styles = _styles(format_cell_fragments(cell))
    assert "class:status.success" in styles
    assert "class:accent" in styles
    assert "class:status.error" in styles


def test_approval_and_diff_colors():
    edit = make_cell(CellKind.EDIT_PREVIEW, title="a.py")
    edit.details = "+ added\n- removed"
    frags = format_cell_fragments(edit)
    styles = _styles(frags)
    assert "class:status.warning" in styles
    assert "class:diff.added" in styles
    assert "class:diff.removed" in styles


def test_failure_and_completion():
    err = make_cell(CellKind.ERROR, body="nope")
    assert "class:status.error" in _styles(format_cell_fragments(err))
    done = make_cell(CellKind.COMPLETION, summary="all good")
    assert "class:status.success" in _styles(format_cell_fragments(done))


def test_xsimon_theme_has_real_colors():
    tid, tokens = resolve_theme(
        "xsimon",
        color=True,
        environ={"COLORTERM": "truecolor", "TERM": "xterm-256color"},
    )
    assert tid == "xsimon"
    d = tokens.to_style_dict()
    assert "#" in d["brand"] or "cyan" in d["brand"]
    assert "#" in d["status.success"] or "green" in d["status.success"]


def test_home_and_header_fragments_colored():
    home = format_home_workspace_fragments(
        model="gemma",
        workspace="/tmp/repo",
        online=True,
        width=100,
        unicode=True,
    )
    assert fragments_to_text(home)
    assert any(s for s, _ in home if s.startswith("class:"))

    header = format_working_header_fragments(
        model="gemma",
        workspace="/tmp/repo",
        branch="main",
        online=True,
        width=100,
        unicode=True,
        context_label="ctx 90%",
        approval="ask",
    )
    assert "class:brand" in _styles(header)
