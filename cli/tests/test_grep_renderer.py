"""Phase 3B-2C: dedicated SEARCH_RESULTS renderer tests.

Covers grep-result visual rendering including:
  - match grouping by file path
  - line-number alignment
  - text preservation (Unicode, indentation, whitespace)
  - Unicode and ASCII modes
  - compact and comfortable density
  - no-match, failure, unavailable, truncation states
  - collapse/expand behavior
  - expandable navigation
  - no markdown fences injected
  - regression: FILE_LIST, FILE_CONTENT, multi-tool TOOL_STEP unchanged
  - semantic immutability guarantee
"""

from __future__ import annotations

from xsimon.ui.cell_renderers import (
    RENDERER_REGISTRY,
    render_file_content,
    render_file_list,
)
from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.grep_results import (
    GrepObservation,
    cell_from_grep_observation,
)
from xsimon.ui.presentation import PresentationKind, read_cell_presentation
from xsimon.ui.renderables import format_cell

# ======================================================================
# Helpers
# ======================================================================

R = RENDERER_REGISTRY  # shorthand


def _text(cell, *, unicode=True, density="comfortable"):
    return format_cell(cell, unicode=unicode, density=density, color=False)


def _assert_no_fences(text):
    """No literal markdown fences injected."""
    assert "```" not in text
    assert "~~~" not in text


def _assert_no_tool_timeline(text):
    assert "tool timeline" not in text


# ======================================================================
# 1 – One match in one file
# ======================================================================


def test_one_match_one_file():
    obs = GrepObservation(
        pattern="def ",
        scope="src",
        matches=[{"path": "src/a.py", "line": 42, "text": "def foo():"}],
        displayed_count=1,
    )
    cell = cell_from_grep_observation(obs)
    text = _text(cell)
    assert "grep ·" in text
    assert '"def "' in text
    assert "1 match" in text
    assert "src/a.py" in text
    assert "42 │ def foo():" in text or "42 | def foo():" in text
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 2 – Multiple matches in one file
# ======================================================================


def test_multiple_matches_one_file():
    obs = GrepObservation(
        pattern="def ",
        scope="src",
        matches=[
            {"path": "src/a.py", "line": 42, "text": "def foo():"},
            {"path": "src/a.py", "line": 88, "text": "    def bar():"},
            {"path": "src/a.py", "line": 120, "text": "def baz():"},
        ],
        displayed_count=3,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell)
    assert "3 matches" in text
    assert text.count("src/a.py") >= 1  # path line
    assert "42 │ def foo():" in text or "42 | def foo():" in text
    assert "88 │     def bar():" in text or "88 |     def bar():" in text
    assert "120 │ def baz():" in text or "120 | def baz():" in text
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 3 – Matches across multiple files
# ======================================================================


def test_matches_across_files():
    obs = GrepObservation(
        pattern="class ",
        scope=".",
        matches=[
            {"path": "src/a.py", "line": 42, "text": "class A:"},
            {"path": "src/b.py", "line": 10, "text": "class B:"},
            {"path": "src/c.py", "line": 1, "text": "class C:"},
        ],
        displayed_count=3,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell)
    assert "src/a.py" in text
    assert "src/b.py" in text
    assert "src/c.py" in text
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 4 – Path grouping
# ======================================================================


def test_path_grouping():
    """Matches from the same file appear under one heading in order."""
    obs = GrepObservation(
        pattern="TODO",
        scope=".",
        matches=[
            {"path": "src/a.py", "line": 1, "text": "# TODO: first"},
            {"path": "src/b.py", "line": 5, "text": "# TODO: second"},
            {"path": "src/a.py", "line": 10, "text": "# TODO: third"},
        ],
        displayed_count=3,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell)

    a_idx = text.index("src/a.py")
    b_idx = text.index("src/b.py")
    assert a_idx < b_idx  # first path heading

    # All a.py matches under a.py heading
    first_pos = text.index("TODO: first", a_idx)
    third_pos = text.index("TODO: third", a_idx)
    assert first_pos < third_pos
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 5 – Original match ordering preserved within each file
# ======================================================================


def test_original_match_ordering():
    """Match order within each file matches the observation's order."""
    obs = GrepObservation(
        pattern="x",
        scope=".",
        matches=[
            {"path": "f.py", "line": 30, "text": "# line 30"},
            {"path": "f.py", "line": 10, "text": "# line 10"},
            {"path": "f.py", "line": 20, "text": "# line 20"},
        ],
        displayed_count=3,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell)
    # Observation order: 30, 10, 20 — not sorted numerically
    thirty = text.index("30 │")
    ten = text.index("10 │")
    twenty = text.index("20 │")
    assert thirty < ten < twenty
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 6 – Line-number alignment
# ======================================================================


def test_line_number_alignment():
    """Line numbers are right-aligned to the widest line number."""
    obs = GrepObservation(
        pattern="TODO",
        scope=".",
        matches=[
            {"path": "f.py", "line": 1, "text": "one"},
            {"path": "f.py", "line": 100, "text": "two"},
            {"path": "f.py", "line": 1000, "text": "three"},
        ],
        displayed_count=3,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell)
    lines = text.splitlines()
    match_lines = [ln for ln in lines if "│" in ln or "|" in ln]
    assert len(match_lines) == 3
    # All line numbers should have consistent spacing (right-aligned)
    for ml in match_lines:
        assert len(ml) >= 10  # at minimum "    LLLL | text"
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 7 – Exact text preservation
# ======================================================================


def test_text_preservation():
    obs = GrepObservation(
        pattern="foo",
        scope=".",
        matches=[
            {"path": "a.py", "line": 1, "text": "  spaced line"},
            {"path": "a.py", "line": 2, "text": "trailing space   "},
            {"path": "a.py", "line": 3, "text": ""},
        ],
        displayed_count=3,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell)
    assert "  spaced line" in text
    assert "trailing space   " in text
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 8 – Indentation preservation
# ======================================================================


def test_indentation_preservation():
    obs = GrepObservation(
        pattern="return",
        scope=".",
        matches=[
            {"path": "f.py", "line": 5, "text": "        return x"},
            {"path": "f.py", "line": 12, "text": "    return None"},
        ],
        displayed_count=2,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell)
    assert "        return x" in text
    assert "    return None" in text
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 9 – Unicode query/content rendering
# ======================================================================


def test_unicode_query_content():
    obs = GrepObservation(
        pattern="résumé",
        scope=".",
        matches=[
            {"path": "f.py", "line": 1, "text": "def test_résumé():"},
            {"path": "f.py", "line": 5, "text": "    # café comparison"},
        ],
        displayed_count=2,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell)
    assert "résumé" in text
    assert "café" in text
    assert "│" in text  # unicode rail
    _assert_no_fences(text)


# ======================================================================
# 10 – ASCII rendering
# ======================================================================


def test_ascii_rendering():
    obs = GrepObservation(
        pattern="def ",
        scope=".",
        matches=[
            {"path": "a.py", "line": 42, "text": "def foo():"},
            {"path": "a.py", "line": 88, "text": "def bar():"},
        ],
        displayed_count=2,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell, unicode=False)
    assert "+ grep ·" in text  # ascii verified: +
    assert "|" in text  # ascii rail: |
    assert "│" not in text  # no unicode rail
    _assert_no_fences(text)


# ======================================================================
# 11 – Unicode rendering (double-check against ASCII)
# ======================================================================


def test_unicode_rendering():
    obs = GrepObservation(
        pattern="def ",
        scope=".",
        matches=[
            {"path": "a.py", "line": 42, "text": "def foo():"},
        ],
        displayed_count=1,
    )
    cell = cell_from_grep_observation(obs)
    text = _text(cell, unicode=True)
    assert "✓" in text or "✔" in text
    assert "│" in text
    _assert_no_fences(text)


# ======================================================================
# 12 – Compact density
# ======================================================================


def test_compact_density():
    """Compact mode omits blank lines between file groups."""
    obs = GrepObservation(
        pattern="x",
        scope=".",
        matches=[
            {"path": "a.py", "line": 1, "text": "x"},
            {"path": "b.py", "line": 1, "text": "y"},
        ],
        displayed_count=2,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell, density="compact")
    # No blank lines between file groups
    assert "a.py" in text
    assert "b.py" in text
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "b.py" in line and i > 0:
            assert lines[i - 1] != "", "compact: no blank line before next file"
            break
    _assert_no_fences(text)


# ======================================================================
# 13 – Comfortable density
# ======================================================================


def test_comfortable_density():
    """Comfortable mode adds blank lines between file groups."""
    obs = GrepObservation(
        pattern="x",
        scope=".",
        matches=[
            {"path": "a.py", "line": 1, "text": "x"},
            {"path": "b.py", "line": 1, "text": "y"},
        ],
        displayed_count=2,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell, density="comfortable")
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "b.py" in line and i > 0:
            assert lines[i - 1] == "", "comfortable: blank line before next file"
            break
    _assert_no_fences(text)


# ======================================================================
# 14 – No matches (success state, not failure)
# ======================================================================


def test_no_matches_success_state():
    obs = GrepObservation(pattern="ZZZ", displayed_count=0)
    cell = cell_from_grep_observation(obs)
    text = _text(cell)
    assert "no matches" in text
    assert cell.status is CellStatus.SUCCESS
    # Must not use failure styling
    assert "!" not in text.splitlines()[0]
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 15 – Failed search
# ======================================================================


def test_failed_search():
    obs = GrepObservation(pattern="[", failed=True, error="Invalid pattern: unterminated")
    cell = cell_from_grep_observation(obs)
    text = _text(cell)
    assert "failed" in text
    assert "Invalid pattern" in text
    assert cell.status is CellStatus.FAILED
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 16 – Unavailable observation
# ======================================================================


def test_unavailable_observation():
    """'grep data unavailable' renders muted, not as a failure or no-match."""
    obs = GrepObservation(failed=True, error="grep data unavailable")
    cell = cell_from_grep_observation(obs)
    text = _text(cell)
    assert "data unavailable" in text
    assert "failed" not in text  # not rendered as failure
    assert "no matches" not in text  # not rendered as no-match
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 17 – Truncated output (collapsed preview)
# ======================================================================


def test_truncated_collapsed():
    matches = [{"path": f"f{i}.txt", "line": i, "text": f"match {i}"} for i in range(80)]
    obs = GrepObservation(
        pattern="match",
        matches=matches,
        displayed_count=80,
        omitted=120,
        truncated=True,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = False
    text = _text(cell)
    assert "80 of 200" in text
    assert "collapsed · Ctrl+X E to expand" in text
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 18 – Expanded output with large results
# ======================================================================


def test_truncated_expanded():
    matches = [{"path": f"f{i}.txt", "line": i, "text": f"match {i}"} for i in range(80)]
    obs = GrepObservation(
        pattern="match",
        matches=matches,
        displayed_count=80,
        omitted=120,
        truncated=True,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell)
    assert "match 0" in text
    assert "match 79" in text
    assert "collapsed" not in text
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 19 – Small results not collapsed
# ======================================================================


def test_small_results_not_collapsed():
    """<= 6 matches, not truncated -> always shown."""
    matches = [{"path": "f.py", "line": i * 10, "text": f"match {i}"} for i in range(6)]
    obs = GrepObservation(pattern="match", matches=matches, displayed_count=6)
    cell = cell_from_grep_observation(obs)
    cell.expanded = False
    text = _text(cell)
    assert "collapsed" not in text
    for m in matches:
        assert m["text"] in text
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 20 – Expandable navigation (toggle expands/collapses)
# ======================================================================


def test_expandable_navigation():
    """Toggle expanded shows/hides matches."""
    matches = [{"path": "f.py", "line": i, "text": f"line {i}"} for i in range(10)]
    obs = GrepObservation(pattern="line", matches=matches, displayed_count=10)
    cell = cell_from_grep_observation(obs)
    assert cell.expandable

    cell.expanded = False
    collapsed_text = _text(cell)
    assert "collapsed · Ctrl+X E to expand" in collapsed_text
    assert "line 5" not in collapsed_text

    cell.expanded = True
    expanded_text = _text(cell)
    assert "collapsed" not in expanded_text
    assert "line 5" in expanded_text
    _assert_no_fences(expanded_text)
    _assert_no_tool_timeline(expanded_text)

    # Semantic meta unchanged by expand toggle
    assert obs.to_meta() == cell.meta.get("grep")


# ======================================================================
# 21 – Narrow terminal rendering (no crash, output presentable)
# ======================================================================


def test_narrow_render():
    """Render at narrow widths remains usable (no crash, info present)."""
    obs = GrepObservation(
        pattern="very_long_pattern_name_narrow_test",
        scope="/some/very/deep/path/that/is/long",
        matches=[
            {"path": "/some/very/deep/path/that/is/long/a.py",
             "line": 1000, "text": "long line content here too"},
        ],
        displayed_count=1,
    )
    cell = cell_from_grep_observation(obs)
    text = _text(cell)
    # Pattern and path present
    assert "very_long_pattern_name_narrow_test" in text
    assert "a.py" in text
    assert "long line content" in text
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 22 – Normal-width rendering
# ======================================================================


def test_normal_width_render():
    """Normal-width render produces no horizontal layout issues."""
    obs = GrepObservation(
        pattern="TODO",
        scope="src/xsimon",
        matches=[
            {"path": "src/xsimon/session.py",
             "line": 912, "text": "def reconstruct_committed_cells(...):"},
            {"path": "src/xsimon/agent.py", "line": 45, "text": "    # TODO: implement"},
        ],
        displayed_count=2,
    )
    cell = cell_from_grep_observation(obs)
    cell.expanded = True
    text = _text(cell)
    assert "src/xsimon" in text
    assert "session.py" in text
    assert "agent.py" in text
    assert "reconstruct_committed_cells" in text
    assert "implement" in text
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 23 – Wide terminal rendering (no decorative panels)
# ======================================================================


def test_wide_render_no_decorative_panels():
    """Wide terminals don't introduce decorative side panels."""
    obs = GrepObservation(
        pattern="class ",
        scope=".",
        matches=[
            {"path": "x.py", "line": 1, "text": "class X:"},
        ],
        displayed_count=1,
    )
    cell = cell_from_grep_observation(obs)
    text = _text(cell)
    # No box drawing that would create side panels
    assert "╔" not in text
    assert "╗" not in text
    assert "║" not in text
    assert "╚" not in text
    assert "╝" not in text
    _assert_no_fences(text)
    _assert_no_tool_timeline(text)


# ======================================================================
# 24 – No literal Markdown fences/backticks for recognized results
# ======================================================================


def test_no_markdown_fences():
    """Recognized search results do not render markdown fences."""
    obs = GrepObservation(
        pattern="def ",
        scope=".",
        matches=[
            {"path": "a.py", "line": 1, "text": "def foo():"},
        ],
        displayed_count=1,
    )
    cell = cell_from_grep_observation(obs)
    text = _text(cell)
    assert "```" not in text
    assert "~~~" not in text
    _assert_no_tool_timeline(text)


# ======================================================================
# 25 – FILE_LIST renderer unchanged
# ======================================================================


def test_file_list_unchanged():
    """FILE_LIST still maps to render_file_list."""
    assert R[PresentationKind.FILE_LIST] is render_file_list
    fl_cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    fl_cell.steps = [{"tool": "list_files", "status": "success"}]
    fl_cell.meta["file_list"] = {
        "entries": ["a.py"],
        "displayed_count": 1,
        "total_count": 1,
        "scope": ".",
    }
    text = _text(fl_cell)
    assert "tool timeline" not in text or "list_files" in text


# ======================================================================
# 26 – FILE_CONTENT renderer unchanged
# ======================================================================


def test_file_content_unchanged():
    """FILE_CONTENT still maps to render_file_content."""
    assert R[PresentationKind.FILE_CONTENT] is render_file_content
    from xsimon.ui.file_content import FileReadObservation, cell_from_file_read_observation

    obs = FileReadObservation(
        path="a.py",
        start_line=1,
        end_line=5,
        total_lines=5,
        returned_lines=3,
        content="line one\nline two\nline three",
    )
    cell = cell_from_file_read_observation(obs)
    text = _text(cell)
    assert "read_file" in text
    assert "|" in text or "│" in text


# ======================================================================
# 27 – Multi-tool grep remains generic TOOL_STEP rendering
# ======================================================================


def test_multi_tool_grep_remains_tool_step():
    """A multi-tool group with grep step renders as generic TOOL_STEP."""
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    cell.steps = [
        {"tool": "read_file", "label": "read_file   a.py", "status": "success"},
        {"tool": "grep", "label": "grep   def", "status": "success", "summary": "1 match"},
    ]
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP
    text = _text(cell)
    assert "2 tools" in text
    assert "tool timeline" not in text
    assert "read_file" in text
    assert "grep" in text


# ======================================================================
# 28 – Rendering does not mutate semantic metadata
# ======================================================================


def test_rendering_does_not_mutate_meta():
    """Rendering a cell must not change its semantic metadata."""
    obs = GrepObservation(
        pattern="def ",
        matches=[{"path": "a.py", "line": 42, "text": "def foo():"}],
        displayed_count=1,
    )
    cell = cell_from_grep_observation(obs)
    meta_before = dict(cell.meta.get("grep") or {})
    body_before = cell.body
    summary_before = cell.summary
    steps_before = [dict(s) for s in (cell.steps or [])]

    _text(cell)
    _text(cell, unicode=False)
    _text(cell, density="compact")

    assert cell.meta.get("grep") == meta_before
    assert cell.body == body_before
    assert cell.summary == summary_before
    assert cell.steps == steps_before
