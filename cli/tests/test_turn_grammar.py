"""Turn grouping, the one header grammar, and prose markdown shaping."""

from __future__ import annotations

import pytest

from xsimon.protocol import TerminationReason
from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.markdown import prose_plain, prose_spans
from xsimon.ui.renderables import (
    TURN_WORK_INDENT,
    format_cell,
    format_cell_fragments,
    format_committed_history,
    fragments_to_text,
    is_turn_cell,
)
from xsimon.ui.state import UIState
from xsimon.ui.syntax import finalize_markdown_fragments, render_assistant_streaming
from xsimon.ui.theme import MONO_THEME, SYSTEM_THEME, XSIMON_THEME
from xsimon.ui.wrap import display_width


def _styles(text: str, **kw) -> dict[str, str]:
    return {s: t for s, t in finalize_markdown_fragments(text, **kw) if s}


# --- markdown: markers with a carrier are dropped -------------------------


def test_heading_markers_are_dropped_for_weight():
    out = prose_plain("### Plan")
    assert out == "Plan"
    assert "class:md.heading" in _styles("### Plan")


def test_strong_markers_are_dropped_for_weight():
    assert prose_plain("keep the **existing** style") == "keep the existing style"
    assert _styles("a **b** c")["class:md.strong"] == "b"


def test_inline_code_keeps_its_ticks():
    """The tint collapses at DEPTH_4_BIT; without ticks `id` would read as id."""
    assert prose_plain("read `utils.py` now") == "read `utils.py` now"
    assert _styles("read `utils.py`")["class:code.inline"] == "`utils.py`"


def test_bullets_become_a_glyph_and_ascii_falls_back():
    assert prose_plain("- one\n- two") == "• one\n• two"
    assert prose_plain("- one", unicode=False) == "- one"


def test_ordered_lists_keep_their_numbering():
    assert prose_plain("1. first\n2. second") == "1. first\n2. second"


def test_underscores_in_identifiers_are_never_treated_as_markup():
    """`_` inside a name is not emphasis; stripping it would corrupt prose."""
    text = "call some_var_name and other_thing"
    assert prose_plain(text) == text


def test_lone_asterisks_are_not_treated_as_markup():
    assert prose_plain("compute 2 * x * y") == "compute 2 * x * y"


# --- markdown: wrapping ---------------------------------------------------


def test_wrapped_list_item_hangs_under_its_own_text():
    out = prose_plain("- " + "word " * 20, width=40)
    rows = out.split("\n")
    assert len(rows) > 1
    assert rows[0].startswith("• ")
    for row in rows[1:]:
        assert row.startswith("  "), "continuation must clear the bullet"


def test_styles_survive_a_wrap_boundary():
    spans = prose_spans("intro " + "pad " * 12 + "the **strong** tail", width=40)
    assert any(s == "class:md.strong" and t == "strong" for s, t in spans)


@pytest.mark.parametrize("width", [24, 40, 60, 100])
def test_wrapped_prose_respects_the_budget(width: int):
    body = "- a bullet with `code` and **strong** text repeated " * 4
    for line in prose_plain(body, width=width, indent="  ").split("\n"):
        assert display_width(line) < width


def test_blank_lines_never_collect_the_indent():
    for line in prose_plain("a\n\nb", indent="  ").split("\n"):
        assert line == line.rstrip()


# --- streaming / finalize parity -----------------------------------------


MD = (
    "Intro.\n\n### Plan\n\n- read `a.py`\n- edit it\n\n"
    "```python\nx = 1\n```\n\nDone with **that**."
)


@pytest.mark.parametrize("width", [0, 40, 80, 200])
def test_markdown_streaming_and_finalized_text_agree(width: int):
    """Divergence reflows the transcript the moment a response completes."""
    finalized = "".join(
        t for _, t in finalize_markdown_fragments(MD, width=width, indent="  ")
    )
    assert finalized == render_assistant_streaming(MD, width=width, indent="  ")


# --- one header grammar ---------------------------------------------------


def _cell(kind, status=CellStatus.SUCCESS, **kw):
    c = make_cell(kind, **kw)
    c.status = status
    return c


def test_success_headers_do_not_restate_what_the_mark_said():
    c = _cell(CellKind.COMMAND_RUN, title="pytest -q")
    c.meta = {"exit_code": 0}
    head = format_cell(c).splitlines()[0]
    assert head.startswith("✓ command · pytest -q")
    assert "completed" not in head


def test_command_header_puts_the_subject_before_the_evidence():
    c = _cell(CellKind.COMMAND_RUN, title="pytest -q")
    c.meta = {"exit_code": 0}
    head = format_cell(c).splitlines()[0]
    assert head.index("pytest -q") < head.index("exit 0")


def test_completion_does_not_say_done_twice():
    c = _cell(CellKind.COMPLETION, summary="done")
    assert format_cell(c).splitlines()[0] == "✓ complete"


def test_outcome_words_the_mark_cannot_carry_are_kept():
    """✗ covers failed / cancelled / stale alike, so the word still earns space."""
    for status, word in (
        (CellStatus.CANCELLED, "cancelled"),
        (CellStatus.DENIED, "denied"),
    ):
        c = _cell(CellKind.COMMAND_RUN, status, title="sleep 9")
        assert word in format_cell(c).splitlines()[0]


def test_edit_result_keeps_applied_because_it_is_evidence():
    c = _cell(CellKind.EDIT_RESULT, title="a.py", summary="applied")
    assert "applied" in format_cell(c).splitlines()[0]


def test_tool_group_without_steps_reports_its_evidence():
    c = _cell(CellKind.TOOL_GROUP, title="read_file")
    c.details = "utils.py · 42 lines"
    head = format_cell(c).splitlines()[0]
    assert head == "✓ read_file · utils.py · 42 lines"
    assert "tools" not in head, "a group with no steps has no count to report"


def test_tool_group_with_steps_still_reports_the_count():
    c = _cell(CellKind.TOOL_GROUP, CellStatus.ACTIVE, title="Inspecting")
    c.steps = [
        {"tool": "grep", "label": "grep rate", "status": "success"},
        {"tool": "read_file", "label": "read_file a.py", "status": "running"},
    ]
    assert "2 tools · Inspecting" in format_cell(c)


# --- turn grouping --------------------------------------------------------


def _transcript() -> UIState:
    s = UIState()
    for cell in (
        _cell(CellKind.USER_TASK, body="add a greet function"),
        _cell(CellKind.ASSISTANT_RESPONSE, body="On it."),
        _cell(CellKind.TOOL_GROUP, title="read_file"),
        _cell(CellKind.COMMAND_RUN, title="pytest -q"),
        _cell(CellKind.COMPLETION, summary="done"),
        _cell(CellKind.USER_TASK, body="now add a test"),
    ):
        s.committed_cells.append(cell)
    return s


def test_speakers_hold_the_margin_and_work_hangs_under_them():
    rows = format_committed_history(_transcript(), width=100).split("\n")
    heads = [r for r in rows if r.strip()]
    assert heads[0].startswith("you"), "a speaker starts at column 0"
    assert any(r.startswith("xsimon") for r in heads)
    work = [r for r in heads if r.lstrip().startswith(("✓", "✦", "◆"))]
    assert work, "expected work cells"
    for row in work:
        assert row.startswith(TURN_WORK_INDENT)


def test_work_cells_cluster_but_a_speaker_gets_air():
    text = format_committed_history(_transcript(), width=100)
    # The three receipts form one block: no blank line between them.
    assert "  ✓ read_file\n  ✓ command · pytest -q\n  ✓ complete" in text
    # A new turn is preceded by one.
    assert "\n\nyou · " in text


def test_turn_role_is_decided_by_kind():
    assert is_turn_cell(_cell(CellKind.USER_TASK))
    assert is_turn_cell(_cell(CellKind.ASSISTANT_RESPONSE))
    assert not is_turn_cell(_cell(CellKind.COMMAND_RUN))
    assert not is_turn_cell(_cell(CellKind.EDIT_PREVIEW))


def test_indenting_work_never_leaves_trailing_whitespace():
    for line in format_committed_history(_transcript(), width=100).split("\n"):
        assert line == line.rstrip()


# --- flattening: padding vs content --------------------------------------


def test_band_padding_is_dropped_when_styles_are():
    cell = _cell(CellKind.EDIT_PREVIEW, title="a.css")
    cell.details = "- a removed line that is long\n+ short"
    cell.expanded = True
    # The fragments keep the pad — it is what makes the band a rectangle.
    widths = {
        display_width(t)
        for s, t in format_cell_fragments(cell, width=76)
        if s in {"class:diff.added", "class:diff.removed"}
    }
    assert len(widths) == 1
    # The flattened text does not.
    for line in format_cell(cell, width=76).split("\n"):
        assert line == line.rstrip()


def test_content_whitespace_is_not_mistaken_for_padding():
    """A grep receipt's trailing spaces are matched file content."""
    assert fragments_to_text([("class:text.primary", "trailing space   ")]) == (
        "trailing space   "
    )


# --- degradation ----------------------------------------------------------


@pytest.mark.parametrize("theme", [XSIMON_THEME, SYSTEM_THEME, MONO_THEME])
def test_every_theme_defines_the_prose_classes(theme):
    d = theme.to_style_dict()
    for cls in ("md.heading", "md.strong", "code.inline"):
        assert cls in d


@pytest.mark.parametrize("theme", [XSIMON_THEME, SYSTEM_THEME, MONO_THEME])
def test_dropped_markers_always_leave_an_attribute_behind(theme):
    """`###`/`**` are only safe to drop while bold survives every colour depth."""
    d = theme.to_style_dict()
    assert "bold" in d["md.heading"]
    assert "bold" in d["md.strong"]


# --- per-turn telemetry lives on the status bar ---------------------------


_COMPLETED = TerminationReason.COMPLETED.value


class _Term:
    def __init__(self, rounds, tools, reason):
        self.rounds = rounds
        self.tool_calls_executed = tools
        self.reason = reason


class _Reason:
    def __init__(self, value):
        self.value = value


class _Result:
    def __init__(self, elapsed, term):
        self.elapsed_seconds = elapsed
        self.termination = term


def _agent_result(elapsed=2.05, rounds=2, tools=1, reason=_COMPLETED):
    return _Result(elapsed, _Term(rounds, tools, _Reason(reason)))


def test_turn_detail_reads_as_english_not_key_value():
    from xsimon.repl import agent_meta_detail

    assert agent_meta_detail(_Term(2, 1, _Reason(_COMPLETED))) == ["2 rounds", "1 tool"]
    assert agent_meta_detail(_Term(1, 3, _Reason(_COMPLETED))) == ["1 round", "3 tools"]


def test_a_plain_reply_reports_no_turn_detail():
    from xsimon.repl import agent_meta_detail

    assert agent_meta_detail(_Term(1, 0, _Reason(_COMPLETED))) == []


def test_turn_meta_reaches_the_footer_and_not_the_transcript():
    import io

    from xsimon.repl import _meta_agent
    from xsimon.ui.plain import PlainPresentation

    p = PlainPresentation(stdout=io.StringIO(), stderr=io.StringIO())
    before = len(p.state.committed_cells)
    _meta_agent(_agent_result(), p)
    assert len(p.state.committed_cells) == before, "telemetry must not be a cell"
    assert p.state.status_meta.get("turn") == "2.05s · 2 rounds · 1 tool"


def test_footer_shows_the_turn_summary_while_idle():
    from xsimon.ui.shell import format_shell_footer
    from xsimon.ui.state import StatusState

    s = UIState()
    s.set_status(StatusState.IDLE, turn="2.05s · 2 rounds · 1 tool")
    footer = format_shell_footer(s, unicode=True, home=False)
    assert "2.05s · 2 rounds · 1 tool" in footer
    assert footer.rstrip().endswith("idle")


def test_the_next_turn_clears_the_previous_turns_numbers():
    from xsimon.ui.shell import format_shell_footer
    from xsimon.ui.state import StatusState

    s = UIState()
    s.set_status(StatusState.IDLE, turn="2.05s · 2 rounds · 1 tool")
    s.set_status(StatusState.THINKING, round=1, max_rounds=8)
    assert "turn" not in s.status_meta
    footer = format_shell_footer(s, unicode=True, home=False)
    assert "2.05s" not in footer
    assert "round 1/8" in footer


def test_live_round_and_finished_summary_never_share_the_width():
    from xsimon.ui.shell import format_shell_footer
    from xsimon.ui.state import StatusState

    s = UIState()
    s.set_status(StatusState.THINKING, round=2, max_rounds=8)
    s.set_status(StatusState.IDLE, turn="2.05s · 2 rounds · 1 tool")
    footer = format_shell_footer(s, unicode=True, home=False)
    assert "2.05s" in footer
    assert "round 2/8" not in footer


def test_plain_mode_still_reports_timing():
    from xsimon.ui.renderables import status_line
    from xsimon.ui.state import StatusState

    s = UIState()
    s.set_status(StatusState.IDLE, turn="2.05s · 2 rounds · 1 tool")
    assert "2.05s" in status_line(s, unicode=True)


# --- degradation under failure -------------------------------------------


def test_a_shaper_crash_still_delivers_the_text(monkeypatch):
    """The fallback must not re-enter the thing it is catching for.

    It used to call the markdown shaper again, so if that was what raised, the
    handler raised the same exception and it escaped the guard entirely.
    """

    def boom(*a, **kw):
        raise RuntimeError("shaper exploded")

    monkeypatch.setattr("xsimon.ui.syntax.prose_spans", boom)
    out = "".join(t for _, t in finalize_markdown_fragments("hello there", indent="  "))
    assert "hello there" in out


def test_the_fallback_still_sanitizes():
    """Giving up on shaping must not give up on stripping control characters."""
    from xsimon.ui.syntax import _prose_fallback

    text = "".join(t for _, t in _prose_fallback("a\x1b[31mb\x07c", ""))
    assert "\x1b" not in text and "\x07" not in text


@pytest.mark.parametrize(
    "text",
    [
        "#",
        "###",
        "### ",
        "- ",
        "-",
        "1.",
        "1. ",
        "`",
        "`unclosed",
        "**",
        "****",
        "** **",
        "a **b",
        "```",
        "\n\n\n",
        "\t\ttabbed",
        "   ",
        "•" * 200,
        "**" + "x" * 300 + "**",
        "- " + "`code` " * 60,
    ],
)
@pytest.mark.parametrize("width", [0, 1, 19, 20, 40])
def test_pathological_markdown_never_raises(text: str, width: int):
    from xsimon.ui.markdown import prose_plain, prose_spans

    spans = prose_spans(text, width=width, indent="  ")
    assert "".join(t for _, t in spans) == prose_plain(text, width=width, indent="  ")


# --- tool step outcomes land on the right row ----------------------------


def _group_after(events):
    from xsimon.ui.state import reduce_event

    s = UIState()
    for kind, data in events:
        reduce_event(s, kind, data)
    cell = s.active_cell or (s.committed_cells[-1] if s.committed_cells else None)
    return cell


def test_two_tools_started_before_either_finishes_both_resolve():
    """`tool.completed` used to resolve steps[-1] whatever tool it was for.

    Start two reads before either reports back and the second completion landed
    on the row the first had already claimed, leaving step one "running" forever
    inside a group whose header had resolved to ✓.
    """
    cell = _group_after(
        [
            ("tool.started", {"tool": "read_file", "path": "a.py"}),
            ("tool.started", {"tool": "read_file", "path": "b.py"}),
            ("tool.completed", {"tool": "read_file", "summary": "a.py 10 lines"}),
            ("tool.completed", {"tool": "read_file", "summary": "b.py 20 lines"}),
        ]
    )
    assert cell is not None and len(cell.steps) == 2
    assert [s["status"] for s in cell.steps] == ["success", "success"]


def test_an_outcome_matches_its_own_tool_when_they_interleave():
    cell = _group_after(
        [
            ("tool.started", {"tool": "grep", "path": "x"}),
            ("tool.started", {"tool": "read_file", "path": "y"}),
            ("tool.completed", {"tool": "read_file", "summary": "y read"}),
        ]
    )
    by_tool = {s["tool"]: s for s in cell.steps}
    assert by_tool["read_file"]["status"] == "success"
    assert by_tool["grep"]["status"] != "success", "grep never reported"


def test_enrichment_follows_the_claimed_step_not_the_last_one():
    """The quiet half of the same bug.

    The per-tool label enrichment re-derived ``steps[-1]`` and guarded on the
    tool name. When a second tool started first, the guard simply failed and the
    step that did complete kept its bare label — no crash, no wrong data, just
    silently missing evidence.
    """
    cell = _group_after(
        [
            ("tool.started", {"tool": "grep", "path": "x"}),
            ("tool.started", {"tool": "read_file", "path": "y"}),
            ("tool.completed", {"tool": "grep", "summary": "3 matches"}),
        ]
    )
    grep_step = next(s for s in cell.steps if s["tool"] == "grep")
    assert grep_step["status"] == "success"
    assert grep_step["label"].startswith("grep · "), (
        f"claimed step never enriched: {grep_step['label']!r}"
    )


def test_a_finished_group_shows_no_running_step():
    cell = _group_after(
        [
            ("tool.started", {"tool": "read_file", "path": "a.py"}),
            ("tool.started", {"tool": "read_file", "path": "b.py"}),
            ("tool.completed", {"tool": "read_file", "summary": "a"}),
            ("tool.completed", {"tool": "read_file", "summary": "b"}),
        ]
    )
    cell.status = CellStatus.SUCCESS
    assert "running" not in format_cell(cell, unicode=True)


# --- one containment glyph -----------------------------------------------


def test_tool_rows_use_the_same_rail_as_a_code_block():
    from xsimon.ui.symbols import get_symbols

    cell = _cell(CellKind.TOOL_GROUP, title="Exploring")
    cell.steps = [
        {"tool": "grep", "label": "grep x", "status": "success"},
        {"tool": "read_file", "label": "read_file y", "status": "failed"},
    ]
    rail = get_symbols(unicode=True).block_rail
    rows = format_cell(cell, unicode=True).splitlines()[1:]
    assert rows and all(r.startswith(f"{rail} ") for r in rows)
    assert "├─" not in "".join(rows) and "╰─" not in "".join(rows)


def test_the_dead_tree_glyphs_are_gone_from_the_vocabulary():
    from xsimon.ui.symbols import SignalSymbols

    fields = set(SignalSymbols.__dataclass_fields__)
    assert not fields & {"rail_mid", "rail_end", "user_top", "user_mid", "user_bot"}
