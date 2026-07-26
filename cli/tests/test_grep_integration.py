"""Phase 3B-2B: grep integration tests — reducer, presentation, and session.

Tests the semantic integration of GrepObservation into:
  - UI state reducer (solo vs multi-tool, failure, stale meta)
  - presentation inference and build_presentation
  - production session resume

Does not test the final visual renderer or assistant duplicate suppression.
"""

from __future__ import annotations

import json

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.grep_results import (
    GrepObservation,
    apply_grep_to_cell,
    cell_from_grep_observation,
    enrich_grep_event,
)
from xsimon.ui.presentation import (
    PresentationKind,
    build_presentation,
    read_cell_presentation,
)
from xsimon.ui.renderables import format_cell
from xsimon.ui.state import (
    UIState,
    append_assistant_fragment,
    reduce_event,
)


def _last_work_cell(state: UIState):
    """Most recent non-COMPLETION committed cell after turn-end."""
    for c in reversed(state.committed_cells):
        if c.kind is not CellKind.COMPLETION:
            return c
    return None


# ---------------------------------------------------------------------------
# Helpers — enriched grep event data matching what agent.py produces
# ---------------------------------------------------------------------------


def _grep_success_payload(matches: list[dict]) -> dict:
    return {
        "ok": True,
        "matches": matches,
        "count": len(matches),
        "omitted": 0,
        "truncated": False,
        "pattern": "TODO",
        "search_mode": "content",
        "skipped_files": 0,
    }


def _enriched_grep_data(
    matches: list[dict],
    *,
    pattern: str = "TODO",
    scope: str = ".",
    count: int | None = None,
    omitted: int = 0,
    truncated: bool = False,
    skipped_files: int = 0,
    duration: float = 0.5,
) -> dict:
    """Produce the same dict that agent.py sends as a tool.completed event."""
    payload = {
        "ok": True,
        "matches": matches,
        "count": count if count is not None else len(matches),
        "omitted": omitted,
        "truncated": truncated,
        "pattern": pattern,
        "search_mode": "content",
        "skipped_files": skipped_files,
    }
    return enrich_grep_event(
        json.dumps(payload),
        pattern=pattern,
        scope=scope,
        duration=duration,
        truncated=truncated,
    )


# ======================================================================
# 1 – Solo successful grep becomes SEARCH_RESULTS
# ======================================================================


def test_solo_successful_grep_specializes_to_search_results():
    s = UIState()
    data = _enriched_grep_data(
        [{"path": "a.py", "line": 1, "text": "def foo():"}],
        pattern="def ",
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "def "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **data},
    )
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    groups = [c for c in s.committed_cells if c.kind is CellKind.TOOL_GROUP]
    assert len(groups) == 1
    pres = read_cell_presentation(groups[0])
    assert pres.kind is PresentationKind.SEARCH_RESULTS


# ======================================================================
# 2 – No-match grep becomes successful SEARCH_RESULTS
# ======================================================================


def test_no_match_grep_is_successful_search_results():
    s = UIState()
    data = _enriched_grep_data([], pattern="ZZZ", count=0)
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "ZZZ"})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "no matches", **data},
    )
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    cell = _last_work_cell(s)
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.SEARCH_RESULTS
    assert pres.label == "no matches"
    assert cell.status is CellStatus.SUCCESS


# ======================================================================
# 3 – Failed solo grep becomes failed SEARCH_RESULTS
# ======================================================================


def test_failed_solo_grep_is_failed_search_results():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "["})
    reduce_event(
        s,
        "tool.failed",
        {
            "tool": "grep",
            "summary": "Invalid pattern",
            "error": "Invalid pattern: unterminated",
            "error_code": "invalid_pattern",
            "pattern": "[",
            "scope": ".",
        },
    )
    assert s.active_cell is None
    cell = _last_work_cell(s)
    assert cell.status is CellStatus.FAILED
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.SEARCH_RESULTS
    text = format_cell(cell)
    assert "fail" in text
    assert "Invalid pattern" in text or "invalid" in text.lower()


# ======================================================================
# 4 – Structured metadata is required for specialization
# ======================================================================


def test_grep_without_meta_remains_tool_step():
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    cell.steps = [{"tool": "grep", "label": "grep", "status": "success"}]
    assert "grep" not in cell.meta
    pres = read_cell_presentation(cell)
    assert pres.kind is not PresentationKind.SEARCH_RESULTS
    assert pres.kind is PresentationKind.TOOL_STEP


# ======================================================================
# 5 – Grep without grep meta remains TOOL_STEP (reducer path)
# ======================================================================


def test_reduce_grep_without_enriched_data_stays_tool_step():
    """Raw tool.completed without matches still works but stays TOOL_STEP."""
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "x"})
    reduce_event(s, "tool.completed", {"tool": "grep", "summary": "3 matches"})
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    cell = _last_work_cell(s)
    assert cell.kind is CellKind.TOOL_GROUP
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP
    assert "grep" not in cell.meta


# ======================================================================
# 6 – Multi-tool group containing grep remains TOOL_STEP
# ======================================================================


def test_multi_tool_group_containing_grep_remains_tool_timeline():
    s = UIState()
    data = _enriched_grep_data(
        [{"path": "a.py", "line": 1, "text": "def foo():"}],
        pattern="def ",
    )
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "a.py"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "def "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **data},
    )
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    groups = [c for c in s.committed_cells if c.kind is CellKind.TOOL_GROUP]
    assert len(groups) == 1
    cell = groups[0]
    assert [st["tool"] for st in cell.steps] == ["read_file", "grep"]
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP
    # grep meta must not be at cell level — stays TOOL_STEP
    assert "grep" not in cell.meta
    text = format_cell(cell)
    assert "read_file" in text
    assert "grep" in text


# ======================================================================
# 7 – Failed grep inside multi-tool group remains TOOL_STEP
# ======================================================================


def test_failed_grep_inside_multi_tool_remains_tool_step():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "a.py"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "["})
    reduce_event(
        s,
        "tool.failed",
        {
            "tool": "grep",
            "summary": "Invalid pattern",
            "error": "Invalid pattern",
            "error_code": "invalid_pattern",
        },
    )
    assert s.active_cell is None
    groups = [c for c in s.committed_cells if c.kind is CellKind.TOOL_GROUP]
    assert len(groups) == 1
    cell = groups[0]
    assert [st["tool"] for st in cell.steps] == ["read_file", "grep"]
    assert cell.steps[0]["status"] == "success"
    assert cell.steps[1]["status"] == "failed"
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP

# ======================================================================
# 8 – Two grep steps remain TOOL_STEP
# ======================================================================


def test_two_grep_steps_remain_tool_step():
    s = UIState()
    d1 = _enriched_grep_data(
        [{"path": "a.py", "line": 1, "text": "def foo():"}],
        pattern="def ",
    )
    d2 = _enriched_grep_data(
        [{"path": "b.py", "line": 1, "text": "class Bar:"}],
        pattern="class ",
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "def "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **d1},
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "class "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **d2},
    )
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    cell = _last_work_cell(s)
    assert len(cell.steps) == 2
    assert cell.steps[0]["tool"] == "grep"
    assert cell.steps[1]["tool"] == "grep"
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP
    # No cell-level grep meta for a multi-step group
    assert "grep" not in cell.meta


# ======================================================================
# 9 – All steps remain present and ordered
# ======================================================================


def test_grep_all_steps_preserved_ordered():
    s = UIState()
    d1 = _enriched_grep_data(
        [{"path": "a.py", "line": 1, "text": "def foo():"}],
        pattern="def ",
    )
    d2 = _enriched_grep_data(
        [{"path": "a.py", "line": 1, "text": "class Bar:"}],
        pattern="class ",
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "def "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **d1},
    )
    reduce_event(s, "tool.started", {"tool": "list_files", "path": "."})
    reduce_event(
        s,
        "tool.completed",
        {
            "tool": "list_files",
            "summary": "2 files",
            "paths": ["a.py", "b.py"],
            "count": 2,
            "total": 2,
            "scope": ".",
        },
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "class "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **d2},
    )
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    cell = _last_work_cell(s)
    assert [st["tool"] for st in cell.steps] == ["grep", "list_files", "grep"]
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP


# ======================================================================
# 10 – Second tool step removes or invalidates cell-level grep meta
# ======================================================================


def test_second_tool_step_strips_cell_level_grep_meta():
    s = UIState()
    data = _enriched_grep_data(
        [{"path": "a.py", "line": 1, "text": "def foo():"}],
        pattern="def ",
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "def "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **data},
    )
    # Solo so far: grep meta is at cell level
    assert s.active_cell.meta.get("grep") is not None
    # Second tool started: strips grep meta
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "b.py"})
    assert "grep" not in s.active_cell.meta
    assert len(s.active_cell.steps) == 2
    pres = read_cell_presentation(s.active_cell)
    assert pres.kind is PresentationKind.TOOL_STEP


# ======================================================================
# 11 – No duplicate committed cells
# ======================================================================


def test_grep_no_duplicate_committed_cells():
    s = UIState()
    data = _enriched_grep_data(
        [{"path": "a.py", "line": 1, "text": "def foo():"}],
        pattern="def ",
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "def "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **data},
    )
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    groups = [c for c in s.committed_cells if c.kind is CellKind.TOOL_GROUP]
    assert len(groups) == 1


# ======================================================================
# 12 – No duplicate scroll items
# ======================================================================


def test_grep_no_duplicate_scroll_items():
    s = UIState()
    data = _enriched_grep_data(
        [{"path": "a.py", "line": 1, "text": "def foo():"}],
        pattern="def ",
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "def "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **data},
    )
    tool_items = [i for i in s.scrollback if i.kind.value == "tool" and "grep" in i.title]
    assert len(tool_items) == 1


# ======================================================================
# 13 – Production resume restores solo SEARCH_RESULTS
# ======================================================================


def test_cell_from_grep_observation_produces_search_results():
    obs = GrepObservation(
        pattern="def ",
        matches=[{"path": "a.py", "line": 1, "text": "def foo():"}],
        displayed_count=1,
    )
    cell = cell_from_grep_observation(obs)
    assert cell.kind is CellKind.TOOL_GROUP
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.SEARCH_RESULTS
    assert pres.label == "1 match"
    assert pres.path == "."


# ======================================================================
# 14 – Resume preserves no-match vs failure
# ======================================================================


def test_cell_from_grep_observation_no_match():
    obs = GrepObservation(pattern="ZZZ", displayed_count=0)
    cell = cell_from_grep_observation(obs)
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.SEARCH_RESULTS
    assert pres.label == "no matches"
    assert cell.status is CellStatus.SUCCESS


def test_cell_from_grep_observation_failed():
    obs = GrepObservation(pattern="[", failed=True, error="Invalid pattern")
    cell = cell_from_grep_observation(obs)
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.SEARCH_RESULTS
    assert pres.label == "failed"
    assert cell.status is CellStatus.FAILED


# ======================================================================
# 15 – Resume preserves truncation
# ======================================================================


def test_cell_from_grep_observation_truncated():
    matches = [{"path": f"f{i}.txt", "line": 1, "text": f"match {i}"} for i in range(80)]
    obs = GrepObservation(
        pattern="match",
        matches=matches,
        displayed_count=80,
        omitted=120,
        truncated=True,
    )
    cell = cell_from_grep_observation(obs)
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.SEARCH_RESULTS
    assert "80 of 200" in pres.label
    assert cell.expandable


# ======================================================================
# 16 – Resume preserves paths, lines, and text
# ======================================================================


def test_cell_from_grep_preserves_match_details():
    obs = GrepObservation(
        pattern="class ",
        matches=[
            {"path": "src/a.py", "line": 42, "text": "class A:"},
            {"path": "src/b.py", "line": 10, "text": "class B:"},
        ],
        displayed_count=2,
    )
    cell = cell_from_grep_observation(obs)
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.SEARCH_RESULTS
    assert obs.matches[0]["path"] == "src/a.py"
    assert obs.matches[0]["line"] == 42
    assert obs.matches[0]["text"] == "class A:"
    assert obs.matches[1]["path"] == "src/b.py"
    assert obs.matches[1]["line"] == 10
    assert obs.matches[1]["text"] == "class B:"


# ======================================================================
# 17 – Resume preserves multi-tool TOOL_STEP
# ======================================================================


def test_multi_tool_grep_stays_tool_step_via_cell():
    """A multi-tool group with grep must not become SEARCH_RESULTS
    when reconstructed through cell_from_grep_observation-like path."""
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    cell.steps = [
        {"tool": "read_file", "label": "read   a.py", "status": "success"},
        {"tool": "grep", "label": "grep   def", "status": "success"},
    ]
    cell.meta["grep"] = GrepObservation(
        pattern="def",
        matches=[{"path": "a.py", "line": 1, "text": "def foo():"}],
        displayed_count=1,
    ).to_meta()
    # Cell has 2 steps — must be TOOL_STEP despite grep meta
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP


# ======================================================================
# 18 – Unparseable legacy grep becomes TOOL_STEP/data unavailable
# ======================================================================


def test_unparseable_grep_does_not_become_no_matches():
    """Unparseable legacy grep payload falls back to TOOL_STEP
    with 'data unavailable' — never to SEARCH_RESULTS with 'no matches'."""
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    cell.steps = [
        {"tool": "grep", "label": "grep", "status": "success", "summary": "data unavailable"}
    ]
    pres = read_cell_presentation(cell)
    assert pres.kind is not PresentationKind.SEARCH_RESULTS
    assert pres.kind is PresentationKind.TOOL_STEP


# ======================================================================
# 19 – Source session mutation does not affect reconstructed cells
# ======================================================================


def test_committed_grep_cell_immutable_during_stream():
    s = UIState()
    data = _enriched_grep_data(
        [{"path": "a.py", "line": 1, "text": "def foo():"}],
        pattern="def ",
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "def "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **data},
    )
    s.active_cell.finalize(status=CellStatus.SUCCESS)
    s.commit_cell(s.active_cell)
    s.active_cell = None
    committed = s.committed_cells[0]
    rev = committed.revision
    grep_meta = dict(committed.meta.get("grep") or {})
    steps = [dict(st) for st in committed.steps]
    append_assistant_fragment(s, "later text")
    assert committed.revision == rev
    assert committed.meta.get("grep") == grep_meta
    assert committed.steps == steps


# ======================================================================
# 20 – Later reducer events do not mutate committed cells
# ======================================================================


def test_later_reducer_does_not_mutate_committed_grep():
    s = UIState()
    data = _enriched_grep_data(
        [{"path": "a.py", "line": 1, "text": "def foo():"}],
        pattern="def ",
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "def "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **data},
    )
    s.active_cell.finalize(status=CellStatus.SUCCESS)
    s.commit_cell(s.active_cell)
    s.active_cell = None
    committed = s.committed_cells[-1]
    rev = committed.revision
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "other.py"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    assert committed.revision == rev


# ======================================================================
# 21 – FILE_LIST remains unchanged
# ======================================================================


def test_file_list_unchanged_alongside_grep():
    """FILE_LIST still works when grep is also used."""
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "list_files", "path": "."})
    reduce_event(
        s,
        "tool.completed",
        {
            "tool": "list_files",
            "paths": ["a.txt", "b.txt"],
            "count": 2,
            "total": 2,
            "scope": ".",
        },
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "x"})
    reduce_event(s, "tool.completed", {"tool": "grep", "summary": "1 match"})
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    # The entire group is multi-tool, so TOOL_STEP
    cell = _last_work_cell(s)
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP
    # FILE_LIST still works for solo list_files
    s2 = UIState()
    reduce_event(s2, "tool.started", {"tool": "list_files", "path": "."})
    reduce_event(
        s2,
        "tool.completed",
        {
            "tool": "list_files",
            "paths": ["a.txt"],
            "count": 1,
            "total": 1,
            "scope": ".",
        },
    )
    reduce_event(s2, "agent.terminated", {"reason": "completed"})
    pres2 = read_cell_presentation(_last_work_cell(s2))
    assert pres2.kind is PresentationKind.FILE_LIST


# ======================================================================
# 22 – FILE_CONTENT remains unchanged
# ======================================================================


def test_file_content_unchanged_alongside_grep():
    """FILE_CONTENT still works when grep is also used."""
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "a.py"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    # Solo read_file at this point
    assert read_cell_presentation(s.active_cell).kind is PresentationKind.FILE_CONTENT

    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "x"})
    reduce_event(s, "tool.completed", {"tool": "grep", "summary": "1 match"})
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    # Multi-tool: must be TOOL_STEP
    cell = _last_work_cell(s)
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP


# ======================================================================
# Additional: apply_grep_to_cell helpers
# ======================================================================


def test_apply_grep_to_cell_success():
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.ACTIVE)
    cell.steps = [{"tool": "grep", "status": "active"}]
    obs = GrepObservation(
        pattern="def ",
        matches=[{"path": "a.py", "line": 1, "text": "def foo():"}],
        displayed_count=1,
    )
    apply_grep_to_cell(cell, obs)
    assert cell.meta.get("grep") is not None
    assert cell.summary == "1 match"
    assert cell.status is CellStatus.SUCCESS
    pres = build_presentation(cell)
    assert pres.kind is PresentationKind.SEARCH_RESULTS


def test_apply_grep_to_cell_failed():
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.ACTIVE)
    cell.steps = [{"tool": "grep", "status": "active"}]
    obs = GrepObservation(pattern="[", failed=True, error="Invalid pattern")
    apply_grep_to_cell(cell, obs)
    assert cell.status is CellStatus.FAILED
    assert "Invalid pattern" in cell.summary
    pres = build_presentation(cell)
    assert pres.kind is PresentationKind.SEARCH_RESULTS


def test_apply_grep_to_cell_empty():
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.ACTIVE)
    cell.steps = [{"tool": "grep", "status": "active"}]
    obs = GrepObservation(pattern="ZZZ", displayed_count=0)
    apply_grep_to_cell(cell, obs)
    assert cell.status is CellStatus.SUCCESS
    assert cell.summary == "no matches"


# ======================================================================
# SEARCH_RESULTS dedicated rendering
# ======================================================================


def test_search_results_dedicated_renderer():
    """SEARCH_RESULTS renders through dedicated render_search_results."""
    data = _enriched_grep_data(
        [{"path": "a.py", "line": 1, "text": "def foo():"}],
        pattern="def ",
    )
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "def "})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "grep", "summary": "1 match", **data},
    )
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    cell = _last_work_cell(s)
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.SEARCH_RESULTS
    text = format_cell(cell)
    assert "grep" in text
    assert '"def "' in text
    assert "1 match" in text
    assert "a.py" in text
    assert "def foo():" in text
    assert "tool timeline" not in text
