"""Quieter multi-tool group presentation (generic TOOL_STEP only)."""

from __future__ import annotations

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.file_content import FileReadObservation, cell_from_file_read_observation
from xsimon.ui.file_list import FileListObservation, cell_from_file_list_observation
from xsimon.ui.grep_results import GrepObservation, cell_from_grep_observation
from xsimon.ui.presentation import PresentationKind, read_cell_presentation, stamp_cell_presentation
from xsimon.ui.renderables import format_cell, format_cell_fragments, fragments_to_text
from xsimon.ui.symbols import get_symbols


def _multi(
    *,
    status: CellStatus = CellStatus.SUCCESS,
    title: str = "Exploring",
    steps: list[dict] | None = None,
    summary: str = "",
) -> object:
    cell = make_cell(CellKind.TOOL_GROUP, title=title, status=status, summary=summary)
    cell.steps = steps or [
        {"tool": "list_files", "label": "list_files · .", "status": "success"},
        {"tool": "read_file", "label": "read_file · README.md", "status": "success"},
        {"tool": "grep", "label": "grep · theme", "status": "success"},
    ]
    stamp_cell_presentation(cell)
    return cell


def test_successful_multi_tool_is_quiet_count_header():
    cell = _multi()
    text = format_cell(cell, unicode=True, density="comfortable")
    assert text.splitlines()[0] == "✓ 3 tools · Exploring"
    assert "tool timeline" not in text
    assert " ok " not in f" {text} "
    lines = text.splitlines()
    assert any(ln.startswith("▎ list_files") and "." in ln for ln in lines)
    assert any("read_file" in ln and "README.md" in ln for ln in lines)
    assert any(ln.startswith("▎ grep") and "theme" in ln for ln in lines)
    # One containment glyph on every step row. The tree connectors implied a
    # parent/child hierarchy and a "last child" the transcript does not have,
    # and made this block read as a different kind of thing from the code
    # block it sits under.
    assert sum(1 for ln in lines if ln.startswith("▎")) == 3
    assert "├─" not in text and "╰─" not in text


def test_successful_no_redundant_ok_or_count_summary():
    cell = _multi(summary="3 tools")
    text = format_cell(cell, unicode=True)
    assert "3 tools · Exploring" in text
    # Summary that only restates count is suppressed
    assert text.count("3 tools") == 1
    assert "ok" not in text.lower().split("tools")[0] or "ok" not in [
        w for w in text.split() if w == "ok"
    ]
    assert not any(w == "ok" for w in text.split())


def test_summary_shown_when_informative():
    cell = _multi(summary="found config entry points")
    text = format_cell(cell, unicode=True, density="comfortable")
    assert "found config entry points" in text
    # The footer is contained like every other row, not a tree terminator.
    assert text.splitlines()[-1].startswith("▎ found config entry points")
    assert "├─" not in text and "╰─" not in text


def test_active_multi_tool_keeps_running_status():
    cell = _multi(
        status=CellStatus.ACTIVE,
        steps=[
            {"tool": "list_files", "label": "list_files · .", "status": "success"},
            {"tool": "read_file", "label": "read_file · a.py", "status": "running"},
        ],
    )
    text = format_cell(cell, unicode=True)
    assert text.splitlines()[0].startswith("✦ 2 tools · Exploring")
    assert "running" in text
    assert "list_files" in text
    assert "read_file" in text


def test_failed_and_denied_steps_keep_status_words():
    failed = _multi(
        status=CellStatus.FAILED,
        steps=[
            {"tool": "list_files", "label": "list_files · .", "status": "success"},
            {"tool": "shell", "label": "shell · pytest", "status": "failed"},
        ],
    )
    ft = format_cell(failed, unicode=True)
    assert "failed" in ft.splitlines()[0]
    assert "fail" in ft
    assert not any(w == "ok" for w in ft.split())

    denied = _multi(
        status=CellStatus.DENIED,
        title="Mutate",
        steps=[
            {"tool": "edit_file", "label": "edit_file · a.py", "status": "denied"},
        ],
    )
    dt = format_cell(denied, unicode=True)
    assert "denied" in dt.splitlines()[0]
    assert "denied" in dt


def test_cancelled_and_stale_headers():
    cancelled = _multi(
        status=CellStatus.CANCELLED,
        steps=[
            {"tool": "list_files", "label": "list_files · .", "status": "success"},
            {"tool": "grep", "label": "grep · x", "status": "running"},
        ],
    )
    ct = format_cell(cancelled, unicode=True)
    assert "cancelled" in ct.splitlines()[0]
    assert ct.splitlines()[0].startswith(get_symbols(unicode=True).failed)
    assert "cancel" in ct

    stale = _multi(
        status=CellStatus.STALE,
        steps=[{"tool": "grep", "label": "grep · x", "status": "stale"}],
    )
    st = format_cell(stale, unicode=True)
    assert "stale" in st.splitlines()[0]


def test_compact_density_still_quiet():
    cell = _multi(summary="extra detail not in steps")
    text = format_cell(cell, unicode=True, density="compact")
    assert "3 tools · Exploring" in text
    # Compact suppresses summary footer
    assert "extra detail" not in text
    assert "tool timeline" not in text
    assert not any(w == "ok" for w in text.split())


def test_ascii_variant():
    cell = _multi()
    text = format_cell(cell, unicode=False, density="comfortable")
    sym = get_symbols(unicode=False)
    assert text.splitlines()[0] == f"{sym.verified} 3 tools · Exploring"
    assert all(ln.startswith(f"{sym.block_rail} ") for ln in text.splitlines()[1:])
    assert "├─" not in text and "╰─" not in text
    assert "|-" not in text and "`-" not in text
    assert not any(w == "ok" for w in text.split())


def test_plain_and_fragments_parity():
    cell = _multi(
        status=CellStatus.ACTIVE,
        steps=[
            {"tool": "grep", "label": "grep · auth", "status": "success"},
            {"tool": "read_file", "label": "read_file · a.py", "status": "running"},
        ],
    )
    for unicode in (True, False):
        for density in ("comfortable", "compact"):
            plain = format_cell(cell, unicode=unicode, density=density)
            frags = format_cell_fragments(cell, unicode=unicode, density=density)
            assert fragments_to_text(frags) == plain


def test_specialized_single_tool_cells_unchanged():
    fl = cell_from_file_list_observation(
        FileListObservation(
            scope="src",
            entries=["a.py"],
            displayed_count=1,
            total_count=1,
        )
    )
    fl_text = format_cell(fl, unicode=True)
    assert "list_files · 1 file" in fl_text
    assert "tools ·" not in fl_text
    assert "tool timeline" not in fl_text

    gr = cell_from_grep_observation(
        GrepObservation(
            pattern="Theme",
            matches=[{"path": "t.py", "line": 1, "text": "Theme"}],
            displayed_count=1,
        )
    )
    gr_text = format_cell(gr, unicode=True)
    assert "grep ·" in gr_text
    assert "tools ·" not in gr_text

    fc = cell_from_file_read_observation(
        FileReadObservation(
            path="a.py",
            content="x = 1\n",
            start_line=1,
            end_line=1,
            total_lines=1,
            returned_lines=1,
        )
    )
    fc_text = format_cell(fc, unicode=True)
    assert "read_file ·" in fc_text
    assert "tools ·" not in fc_text


def test_presentation_kind_remains_tool_step_for_multi():
    cell = _multi()
    assert read_cell_presentation(cell).kind is PresentationKind.TOOL_STEP


def test_resumed_multi_tool_group_renders_quiet_header():
    """Resumed/plain-dict cells without live events still get quiet chrome."""
    from xsimon.ui.presentation import cell_from_plain_dict

    raw = {
        "cell_id": "tg1",
        "kind": "tool_group",
        "status": "success",
        "title": "Exploring",
        "summary": "3 tools",
        "steps": [
            {"tool": "list_files", "label": "list_files · .", "status": "success"},
            {"tool": "read_file", "label": "read_file · README.md", "status": "success"},
            {"tool": "grep", "label": "grep · theme", "status": "success"},
        ],
        "meta": {},
    }
    cell = cell_from_plain_dict(raw)
    assert cell.kind is CellKind.TOOL_GROUP
    assert read_cell_presentation(cell).kind is PresentationKind.TOOL_STEP
    text = format_cell(cell, unicode=True)
    assert "✓ 3 tools · Exploring" in text
    assert "tool timeline" not in text
    assert not any(w == "ok" for w in text.split())
    assert text.count("3 tools") == 1


def test_one_tool_generic_group_uses_singular():
    cell = make_cell(CellKind.TOOL_GROUP, title="Inspecting", status=CellStatus.SUCCESS)
    cell.steps = [{"tool": "grep", "label": "grep · auth", "status": "success"}]
    # No grep meta → generic TOOL_STEP, not specialized search results
    text = format_cell(cell, unicode=True)
    assert "1 tool · Inspecting" in text
    assert "auth" in text
    assert "ok" not in text.split()
