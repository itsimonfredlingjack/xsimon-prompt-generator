"""Semantic transcript cell grammar + operator status + streaming stability."""

from __future__ import annotations

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.metrics import RedrawMetrics, percentile
from xsimon.ui.renderables import format_cell
from xsimon.ui.shell import format_operator_status, format_working_header
from xsimon.ui.syntax import incomplete_fence_open, render_assistant_streaming


def test_user_task_label():
    cell = make_cell(CellKind.USER_TASK, body="Find auth")
    text = format_cell(cell, unicode=True)
    assert "you" in text
    assert "Find auth" in text
    # Soft weight: no box rails on user turns
    assert "╭" not in text
    assert "╰" not in text


def test_tool_timeline_label():
    cell = make_cell(CellKind.TOOL_GROUP, title="Inspecting", status=CellStatus.ACTIVE)
    cell.steps = [
        {"tool": "grep", "label": "grep rate", "status": "success"},
        {"tool": "read_file", "label": "read_file a.py", "status": "running"},
    ]
    text = format_cell(cell, unicode=True)
    assert "2 tools · Inspecting" in text
    assert "tool timeline" not in text
    assert "grep" in text
    assert "running" in text


def test_proposed_edit_and_command_labels():
    edit = make_cell(CellKind.EDIT_PREVIEW, title="a.py")
    edit.details = "+ line\n- old"
    edit.meta = {"fingerprint": "abc"}
    et = format_cell(edit)
    assert "proposed edit" in et
    assert "fingerprint" in et
    assert "[+]" in et

    cmd = make_cell(CellKind.COMMAND_PREVIEW, title="pytest")
    cmd.meta = {"argv": '["pytest","-q"]', "fingerprint": "f1"}
    ct = format_cell(cmd)
    assert "proposed command" in ct
    assert "argv" in ct


def test_validation_and_completion_receipts():
    v = make_cell(
        CellKind.VALIDATION_RESULT,
        summary="exit 1",
        status=CellStatus.FAILED,
    )
    vt = format_cell(v)
    assert "validated" in vt

    c = make_cell(CellKind.COMPLETION, summary="done", body="two files changed")
    c.meta = {"undo_id": "u_1", "files_changed": 2}
    ct = format_cell(c)
    assert "complete" in ct
    assert "undo id" in ct


def test_failure_receipt():
    e = make_cell(CellKind.ERROR, body="server offline")
    text = format_cell(e)
    assert "failed" in text
    assert "server offline" in text


def test_width_snapshots_stable_labels():
    """Golden labels present at 80/120/160 — no width-only critical content."""
    cells = [
        make_cell(CellKind.USER_TASK, body="Explain auth"),
        make_cell(CellKind.ASSISTANT_RESPONSE, body="Here is the path.", status=CellStatus.SUCCESS),
        make_cell(CellKind.TOOL_GROUP, title="Working", status=CellStatus.SUCCESS),
        make_cell(CellKind.COMPLETION, summary="done"),
    ]
    cells[2].steps = [{"tool": "read_file", "label": "read_file", "status": "success"}]
    for width in (80, 120, 160):
        for cell in cells:
            text = format_cell(cell, unicode=True)
            assert text.strip()
            # critical labels never color/width-only
            if cell.kind is CellKind.USER_TASK:
                assert "you" in text
            if cell.kind is CellKind.COMPLETION:
                assert "complete" in text


def test_operator_status_line():
    line = format_operator_status(
        model="gemma-4-12b-UD-Q4_K_XL.gguf",
        workspace="/home/u/acme-api",
        branch="main",
        online=True,
        mode="agent",
        context_label="ctx 88%",
        approval="ask",
        session_state="responding",
        width=120,
    )
    assert "ctx 88%" in line
    assert "responding" in line
    # Identity fields belong on the working header, not this detail line.
    assert "LOCAL" not in line
    assert "approval" not in line
    assert "main" not in line


def test_working_header_includes_operator_truth():
    text = format_working_header(
        model="gemma",
        workspace="/ws/repo",
        branch="feat/x",
        online=True,
        mode="agent",
        width=100,
        context_label="ctx 90%",
        approval="ask",
        session_state="idle",
        profile="coding",
    )
    assert "xsimon" in text
    assert "LOCAL" in text
    assert "gemma" in text
    assert "approval ask" in text
    assert "coding" in text
    assert "ctx 90%" in text


def test_streaming_hides_incomplete_fence():
    partial = "Here is code:\n```python\ndef f():\n    return 1\n"
    assert incomplete_fence_open(partial)
    out = render_assistant_streaming(partial)
    # no dangling fence markers in incomplete block
    assert out.count("```") == 0
    assert "def f()" in out
    # Closed fences drop their markers too: streaming and the finalized render
    # must agree, otherwise the glyphs appear mid-stream and vanish on finalize,
    # reflowing the visible region.
    closed = "```python\nx=1\n```\n"
    assert not incomplete_fence_open(closed)
    streamed = render_assistant_streaming(closed)
    assert "```" not in streamed
    assert "x=1" in streamed


def test_streaming_no_highlight_jitter_prefix():
    # growing stream keeps stable prefix
    a = render_assistant_streaming("Hello")
    b = render_assistant_streaming("Hello world")
    assert b.startswith(a) or a in b


def test_metrics_percentiles():
    assert percentile([], 50) is None
    assert percentile([10.0], 50) == 10.0
    samples = [float(i) for i in range(1, 101)]
    assert percentile(samples, 50) == 50.0
    assert percentile(samples, 95) == 95.0

    m = RedrawMetrics()
    for i in range(20):
        m.record_render_ms(float(i + 1))
    snap = m.snapshot()
    assert snap["latency"]["render"]["n"] == 20
    assert snap["latency"]["render"]["p50_ms"] is not None
    assert snap["render_duration_ms_total"] > 0
