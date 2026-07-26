"""Phase 3B-2D: strict pure-repetition duplicate suppression for SEARCH_RESULTS.

Covers the narrow rule: suppress only when every nonblank assistant line
is a recognised authoritative match listing and the parsed multiset equals
the authoritative displayed-match multiset.
"""

from __future__ import annotations

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.grep_results import (
    GrepObservation,
    concise_grep_summary,
    find_recent_search_results_cell,
    is_pure_repetition,
    normalize_assistant_after_grep,
)
from xsimon.ui.presentation import PresentationKind, read_cell_presentation
from xsimon.ui.state import (
    UIState,
    append_assistant_fragment,
    append_user_task,
    finalize_assistant,
    reduce_event,
)

# ======================================================================
# Helpers
# ======================================================================

_MATCHES_2 = [
    {"path": "src/a.py", "line": 42, "text": "class SessionController:"},
    {"path": "src/b.py", "line": 88, "text": "SessionController(...)"},
]

_OBS_2 = GrepObservation(
    pattern="SessionController",
    matches=_MATCHES_2,
    displayed_count=2,
    scope="src",
)

_BODY_2 = "\n".join([
    "src/a.py:42: class SessionController:",
    "src/b.py:88: SessionController(...)",
])

_BODY_FENCED = "\n".join([
    "```text",
    "src/a.py:42: class SessionController:",
    "src/b.py:88: SessionController(...)",
    "```",
])


def _enriched_grep_data(matches: list[dict]) -> dict:
    import json

    from xsimon.ui.grep_results import enrich_grep_event

    payload = {
        "ok": True,
        "matches": matches,
        "count": len(matches),
        "omitted": 0,
        "truncated": False,
        "pattern": "SessionController",
        "search_mode": "content",
        "skipped_files": 0,
    }
    return enrich_grep_event(json.dumps(payload), pattern="SessionController", scope="src")


def _run_solo_grep(state: UIState, matches: list[dict]) -> None:
    data = _enriched_grep_data(matches)
    reduce_event(state, "tool.started", {"tool": "grep", "pattern": "SessionController"})
    reduce_event(
        state, "tool.completed",
        {"tool": "grep", "summary": f"{len(matches)} matches", **data},
    )
    reduce_event(state, "agent.terminated", {"reason": "completed"})


def _last_work_cell(state: UIState):
    """Most recent non-COMPLETION committed cell (tool/edit/command work)."""
    for c in reversed(state.committed_cells):
        if c.kind is not CellKind.COMPLETION:
            return c
    return None


# ======================================================================
# 1 — Exact pure list suppressed
# ======================================================================


def test_exact_pure_list_suppressed():
    body = "src/a.py:42: class SessionController:\nsrc/b.py:88: SessionController(...)"
    assert is_pure_repetition(body, _OBS_2)


# ======================================================================
# 1b — Suffix-path form also suppressed (parsed path differs from auth)
# ======================================================================


def test_suffix_path_suppressed():
    """Assistant may use a path suffix like ``a.py`` for ``src/a.py``."""
    body = "a.py:42: class SessionController:\nb.py:88: SessionController(...)"
    assert is_pure_repetition(body, _OBS_2)


# ======================================================================
# 2 — Markdown bullets suppressed
# ======================================================================


def test_markdown_bullets_suppressed():
    body = "- src/a.py:42: class SessionController:\n- src/b.py:88: SessionController(...)"
    assert is_pure_repetition(body, _OBS_2)


# ======================================================================
# 3 — Fenced pure list suppressed
# ======================================================================


def test_fenced_pure_list_suppressed():
    body = (
        "```text\n"
        "src/a.py:42: class SessionController:\n"
        "src/b.py:88: SessionController(...)\n"
        "```"
    )
    assert is_pure_repetition(body, _OBS_2)


# ======================================================================
# 4 — Reordered complete list suppressed
# ======================================================================


def test_reordered_complete_list_suppressed():
    body = "src/b.py:88: SessionController(...)\nsrc/a.py:42: class SessionController:"
    assert is_pure_repetition(body, _OBS_2)


# ======================================================================
# 5 — Duplicate tuple multiplicity handled
# ======================================================================


def test_duplicate_tuple_multiplicity():
    obs = GrepObservation(
        pattern="TODO",
        matches=[
            {"path": "a.py", "line": 1, "text": "TODO"},
            {"path": "a.py", "line": 1, "text": "TODO"},
            {"path": "a.py", "line": 5, "text": "FIXME"},
        ],
        displayed_count=3,
    )
    # Correct multiplicity: two same matches + one different
    body = "a.py:1: TODO\na.py:1: TODO\na.py:5: FIXME"
    assert is_pure_repetition(body, obs)

    # Wrong multiplicity: missing one duplicate
    body2 = "a.py:1: TODO\na.py:5: FIXME"
    assert not is_pure_repetition(body2, obs)


# ======================================================================
# 6 — One match only remains
# ======================================================================


def test_one_match_only_remains():
    """A single match is not suppressed because < 2 matches."""
    body = "src/a.py:42: class SessionController:"
    assert not is_pure_repetition(body, _OBS_2)

    # Even with single-match observation
    obs = GrepObservation(
        pattern="class",
        matches=[{"path": "a.py", "line": 1, "text": "class X:"}],
        displayed_count=1,
    )
    assert not is_pure_repetition(body, obs)


# ======================================================================
# 7 — Partial list remains
# ======================================================================


def test_partial_list_remains():
    body = "src/a.py:42: class SessionController:"
    assert not is_pure_repetition(body, _OBS_2)


# ======================================================================
# 8 — Intro plus complete list remains
# ======================================================================


def test_intro_plus_list_remains():
    body = f"Found 2 matches:\n{_BODY_2}"
    assert not is_pure_repetition(body, _OBS_2)


# ======================================================================
# 9 — Conclusion plus complete list remains
# ======================================================================


def test_conclusion_plus_list_remains():
    body = f"{_BODY_2}\nBoth are relevant."
    # "Both are relevant." is unparseable → keep
    assert not is_pure_repetition(body, _OBS_2)


# ======================================================================
# 10 — Inline quoted match plus analysis remains
# ======================================================================


def test_inline_quoted_analysis_remains():
    body = (
        "The match at src/a.py:42 is the most relevant "
        "because it is used by the production resume path."
    )
    assert not is_pure_repetition(body, _OBS_2)


# ======================================================================
# 11 — Concise summary remains
# ======================================================================


def test_concise_summary_remains():
    body = "Found 2 matches in 2 files."
    assert not is_pure_repetition(body, _OBS_2)


# ======================================================================
# 12 — Filename-only overlap remains
# ======================================================================


def test_filename_only_overlap_remains():
    obs = GrepObservation(
        pattern="\\.py",
        search_mode="filename",
        matches=[
            {"path": "a.py", "line": None, "text": "a.py"},
            {"path": "b.py", "line": None, "text": "b.py"},
        ],
        displayed_count=2,
    )
    # Filename mode has no line numbers, so no parsing possible
    body = "a.py\nb.py"
    assert not is_pure_repetition(body, obs)


# ======================================================================
# 13 — Query-only overlap remains
# ======================================================================


def test_query_only_overlap_remains():
    body = "The query SessionController found results."
    assert not is_pure_repetition(body, _OBS_2)


# ======================================================================
# 14 — Count-only overlap remains
# ======================================================================


def test_count_only_overlap_remains():
    body = "2 matches found across files."
    assert not is_pure_repetition(body, _OBS_2)


# ======================================================================
# 15 — Reordered identical results suppressed
# ======================================================================


def test_reordered_identical_suppressed():
    """Reordered full list still equals the multiset."""
    body = "src/b.py:88: SessionController(...)\nsrc/a.py:42: class SessionController:"
    assert is_pure_repetition(body, _OBS_2)


# ======================================================================
# 16 — Multi-tool response remains
# ======================================================================


def test_multi_tool_response_remains():
    """A multi-tool group with grep is not SEARCH_RESULTS, so no suppression."""
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "a.py"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    data = _enriched_grep_data(_MATCHES_2)
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "SessionController"})
    reduce_event(s, "tool.completed", {"tool": "grep", "summary": "2 matches", **data})
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    s.active_cell = make_cell(
        CellKind.ASSISTANT_RESPONSE,
        body="src/a.py:42: class SessionController:\nsrc/b.py:88: SessionController(...)",
        status=CellStatus.ACTIVE,
    )
    # Multi-tool → grep cell is TOOL_STEP, not SEARCH_RESULTS
    assert find_recent_search_results_cell(s) is None


# ======================================================================
# 17 — Failed response remains
# ======================================================================


def test_failed_grep_response_remains():
    obs = GrepObservation(pattern="[", failed=True, error="Invalid pattern")
    body = "The grep failed with: Invalid pattern"
    assert not is_pure_repetition(body, obs)


# ======================================================================
# 18 — Unavailable response remains
# ======================================================================


def test_unavailable_response_remains():
    obs = GrepObservation(failed=True, error="grep data unavailable")
    body = "Could not retrieve search results."
    assert not is_pure_repetition(body, obs)


# ======================================================================
# 19 — No-match explanation remains
# ======================================================================


def test_no_match_explanation_remains():
    obs = GrepObservation(pattern="ZZZ", displayed_count=0)
    body = "No matches found for ZZZ."
    assert not is_pure_repetition(body, obs)


# ======================================================================
# 20 — Stale earlier search result does not suppress later response
# ======================================================================


def test_stale_search_results_no_suppression():
    """An earlier SEARCH_RESULTS cell does not suppress a later response
    when an intervening turn exists."""
    s = UIState()
    # Turn 1: grep
    _run_solo_grep(s, _MATCHES_2)
    append_assistant_fragment(s, "Some response about turn 1.")
    finalize_assistant(s)
    # Turn 2: user task
    append_user_task(s, "new question")
    append_assistant_fragment(s, _BODY_2)
    normalize_assistant_after_grep(s)
    body = (s.active_cell.body or "") if s.active_cell else ""
    # Body should NOT be replaced (stale guard: intervening user task)
    assert "42" in body


# ======================================================================
# 21 — Intervening user task prevents stale suppression
# ======================================================================


def test_intervening_user_task_prevents_stale():
    s = UIState()
    _run_solo_grep(s, _MATCHES_2)
    # User task between grep and assistant
    append_user_task(s, "analyze")
    append_assistant_fragment(s, _BODY_2)
    normalize_assistant_after_grep(s)
    # grep cell is before user task → adjacency guard returns None
    grep_cell = find_recent_search_results_cell(s)
    assert grep_cell is None


# ======================================================================
# 22 — FILE_LIST duplicate suppression unchanged
# ======================================================================


def test_file_list_unchanged():
    """FILE_LIST normalize still works (regression guard)."""
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "list_files", "path": "."})
    reduce_event(s, "tool.completed", {
        "tool": "list_files",
        "paths": ["a.py", "b.py"],
        "count": 2,
        "total": 2,
        "scope": ".",
    })
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    body = "- `a.py`\n- `b.py`"
    append_assistant_fragment(s, body)
    from xsimon.ui.file_list import normalize_assistant_after_file_list
    normalize_assistant_after_file_list(s)
    text = (s.active_cell.body or "") if s.active_cell else ""
    assert "Found" in text or s.active_cell is None


# ======================================================================
# 23 — FILE_CONTENT duplicate suppression unchanged
# ======================================================================


def test_file_content_unchanged():
    """FILE_CONTENT normalize still works (regression guard)."""
    from xsimon.ui.file_content import FileReadObservation, apply_read_file_to_cell
    obs = FileReadObservation(
        path="a.py",
        start_line=1,
        end_line=20,
        total_lines=20,
        returned_lines=20,
        content="line one\nline two\nline three\nline four\nline five\nline six\n",
    )
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.ACTIVE)
    cell.steps = [{"tool": "read_file", "status": "active"}]
    apply_read_file_to_cell(cell, obs)
    cell.finalize(status=CellStatus.SUCCESS)
    s = UIState()
    s.committed_cells.append(cell)
    body = "line one\nline two\nline three\nline four\nline five\nline six\n"
    append_assistant_fragment(s, body)
    from xsimon.ui.file_content import normalize_assistant_after_file_content
    normalize_assistant_after_file_content(s)
    text = (s.active_cell.body or "") if s.active_cell else ""
    assert "Found" in text or "contains" in text.lower() or s.active_cell is None


# ======================================================================
# 24 — Committed SEARCH_RESULTS metadata unchanged
# ======================================================================


def test_metadata_unchanged():
    """Suppression must not mutate the committed grep cell's metadata."""
    s = UIState()
    _run_solo_grep(s, _MATCHES_2)
    grep_cell = _last_work_cell(s)
    assert grep_cell is not None
    meta_before = dict(grep_cell.meta.get("grep") or {})

    body = "src/a.py:42: class SessionController:\nsrc/b.py:88: SessionController(...)"
    append_assistant_fragment(s, body)
    normalize_assistant_after_grep(s)

    assert grep_cell.meta.get("grep") == meta_before
    # Committed cell should not be bumped further by suppression
    assert grep_cell.status is CellStatus.SUCCESS


# ======================================================================
# 25 — Suppressed output replaced with summary
# ======================================================================


def test_suppressed_output_replaced_with_summary():
    s = UIState()
    _run_solo_grep(s, _MATCHES_2)

    body = "src/a.py:42: class SessionController:\nsrc/b.py:88: SessionController(...)"
    append_assistant_fragment(s, body)
    normalize_assistant_after_grep(s)

    text = (s.active_cell.body or "") if s.active_cell else ""
    assert "Found 2 matches" in text
    assert "42" not in text


# ======================================================================
# 26 — Session save/resume unaffected
# ======================================================================


def test_session_save_resume_unaffected():
    """Suppression logic does not alter session data."""
    s = UIState()
    _run_solo_grep(s, _MATCHES_2)
    body = "src/a.py:42: class SessionController:\nsrc/b.py:88: SessionController(...)"
    append_assistant_fragment(s, body)
    normalize_assistant_after_grep(s)
    finalize_assistant(s)

    grep_cell = next(
        c for c in s.committed_cells if c.kind is CellKind.TOOL_GROUP and c.meta.get("grep")
    )
    pres = read_cell_presentation(grep_cell)
    assert pres.kind is PresentationKind.SEARCH_RESULTS
    assert grep_cell.meta.get("grep") is not None


# ======================================================================
# 27 — Concise_grep_summary format
# ======================================================================


def test_concise_summary_format():
    assert "Found 2 matches in 2 files" in concise_grep_summary(_OBS_2)
    obs1 = GrepObservation(
        pattern="x", matches=[{"path": "a.py", "line": 1, "text": "x"}],
        displayed_count=1,
    )
    assert "Found 1 match in 1 file" in concise_grep_summary(obs1)
    obs0 = GrepObservation(pattern="x", displayed_count=0)
    assert concise_grep_summary(obs0) == ""


# ======================================================================
# 28 — Multi-tool with grep does not trigger suppression
# ======================================================================


def test_multi_tool_grep_through_reducer():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "a.py"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    data = _enriched_grep_data(_MATCHES_2)
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "SessionController"})
    reduce_event(s, "tool.completed", {"tool": "grep", "summary": "2 matches", **data})
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    body = "src/a.py:42: class SessionController:\nsrc/b.py:88: SessionController(...)"
    append_assistant_fragment(s, body)
    normalize_assistant_after_grep(s)
    text = (s.active_cell.body or "") if s.active_cell else ""
    # Not suppressed (multi-tool → TOOL_STEP, not SEARCH_RESULTS)
    assert "42" in text


# ======================================================================
# 29 — agent.terminated with non-completed reason triggers normalization
# ======================================================================


def test_normalization_through_noncompleted_termination():
    """Non-completed agent termination (e.g. max_rounds) triggers
    normalization via the agent.terminated handler in reduce_event
    (Phase 3B-2 regression guard)."""
    s = UIState()
    _run_solo_grep(s, _MATCHES_2)
    # Model responds with content that duplicates grep results
    reduce_event(s, "model.requested", {"round": 2})
    body = "src/a.py:42: class SessionController:\nsrc/b.py:88: SessionController(...)"
    append_assistant_fragment(s, body)
    # Terminate with non-completed reason — this must route through
    # finalize_assistant, not the raw cell-finalize path.
    reduce_event(s, "agent.terminated", {"reason": "max_rounds"})
    assert s.active_cell is None
    last = s.committed_cells[-1]
    assert last.kind is CellKind.ASSISTANT_RESPONSE
    assert "Found" in (last.body or "")
    assert "42" not in (last.body or "")


def test_cancelled_termination_skips_normalization():
    """CANCELLED termination still goes through finalize_assistant
    but with cancelled=True, so normalization is skipped."""
    s = UIState()
    _run_solo_grep(s, _MATCHES_2)
    reduce_event(s, "model.requested", {"round": 2})
    body = "src/a.py:42: class SessionController:\nsrc/b.py:88: SessionController(...)"
    append_assistant_fragment(s, body)
    reduce_event(s, "agent.terminated", {"reason": "cancelled"})
    assert s.active_cell is None
    last = s.committed_cells[-1]
    assert last.kind is CellKind.ASSISTANT_RESPONSE
    assert "42" in (last.body or "")
    assert last.status.name == "CANCELLED"
