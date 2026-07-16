"""UI state reducer tests (no terminal I/O)."""

from __future__ import annotations

from xsimon.ui.renderables import format_diff_view, format_scroll_item, strip_ansi
from xsimon.ui.state import (
    ItemKind,
    ScrollItem,
    StatusState,
    UIState,
    append_assistant_fragment,
    append_command_stream,
    finalize_assistant,
    reduce_event,
)


def test_initial_idle():
    s = UIState()
    assert s.status is StatusState.IDLE
    assert s.scrollback == []
    assert s.live is None
    assert not s.busy


def test_thinking_and_idle_cycle():
    s = UIState()
    reduce_event(s, "model.requested", {"round": 1})
    assert s.status is StatusState.THINKING
    assert s.busy
    assert s.live is not None
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    assert s.status is StatusState.IDLE
    assert not s.busy
    assert s.live is None


def test_assistant_fragments_coalesce():
    s = UIState()
    append_assistant_fragment(s, "Hel")
    append_assistant_fragment(s, "lo")
    assert s.live is not None
    assert s.live.body == "Hello"
    finalize_assistant(s)
    assert s.live is None
    assert len(s.scrollback) == 1
    assert s.scrollback[0].body == "Hello"
    assert s.scrollback[0].kind is ItemKind.ASSISTANT


def test_live_updates_do_not_duplicate_completed():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "a.py"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    assert len([i for i in s.scrollback if i.kind is ItemKind.TOOL]) == 2


def test_command_stream_updates_one_live_item():
    s = UIState()
    reduce_event(s, "command.started", {"argv": ["pytest", "-q"]})
    append_command_stream(s, stream="stdout", text="....")
    append_command_stream(s, stream="stderr", text="warn\n")
    assert s.live is not None
    assert "...." in s.live.stdout
    assert "warn" in s.live.stderr
    reduce_event(
        s, "command.completed", {"argv": ["pytest", "-q"], "exit_code": 0}
    )
    assert s.live is None
    assert s.scrollback[-1].status == "success"


def test_scroll_follow_and_new_activity_indicator():
    s = UIState()
    s.scroll_away()
    s.append_item(ScrollItem(kind=ItemKind.INFO, title="x", body="y"))
    assert s.new_activity_while_scrolled
    s.scroll_to_bottom()
    assert not s.new_activity_while_scrolled
    assert s.follow_bottom


def test_bounded_scrollback():
    s = UIState(max_scrollback=5)
    for i in range(10):
        s.append_item(ScrollItem(kind=ItemKind.INFO, title=str(i), body=str(i)))
    assert len(s.scrollback) == 5
    assert s.scrollback[0].title == "5"


def test_no_ansi_in_view_models():
    s = UIState()
    s.append_item(
        ScrollItem(kind=ItemKind.ASSISTANT, title="A", body="plain text only")
    )
    text = format_scroll_item(s.scrollback[0])
    assert "\x1b" not in text
    assert strip_ansi(text) == text


def test_diff_view_marks_add_remove():
    diff = "--- a\n+++ b\n@@\n-old\n+new\n"
    view = format_diff_view(
        operation="edit_file",
        path="f.py",
        before_hash="aaa",
        after_hash="bbb",
        diff=diff,
        approval_state="pending",
    )
    assert "[+] " in view or "[+]" in view
    assert "[-] " in view or "[-]" in view
    assert "f.py" in view
    assert "\x1b" not in view


def test_mutation_preview_event():
    s = UIState()
    reduce_event(
        s,
        "mutation.previewed",
        {"path": "x.py", "preview": "diff here"},
    )
    assert s.status is StatusState.AWAITING_APPROVAL
    assert s.awaiting_confirmation
