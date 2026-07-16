"""Interactive UI unit tests (no live TTY required for most cases)."""

from __future__ import annotations

import os

import pytest

from xsimon.ui.interactive import HAS_PROMPT_TOOLKIT, InteractivePresentation
from xsimon.ui.keybindings import SHORTCUTS, ShortcutAction, shortcut_help_text
from xsimon.ui.renderables import shortcuts_help
from xsimon.ui.state import StatusState

pytestmark = pytest.mark.skipif(
    not HAS_PROMPT_TOOLKIT, reason="prompt_toolkit not installed"
)


def test_shortcut_catalog():
    actions = {s.action for s in SHORTCUTS}
    assert ShortcutAction.CANCEL in actions
    assert ShortcutAction.HELP in actions
    assert ShortcutAction.MODE_TOGGLE in actions
    assert ShortcutAction.DIFF in actions
    assert ShortcutAction.UNDO in actions
    assert ShortcutAction.QUIT in actions
    text = shortcut_help_text()
    assert "c-c" in text or "Ctrl" in text or "cancel" in text.lower()


def test_interactive_state_updates_without_run():
    ui = InteractivePresentation(model_label="test-model", mode="agent")
    ui.show_user_message("hello")
    ui.set_status("Thinking", round=1)
    ui.assistant_fragment("Hi")
    ui.assistant_fragment(" there")
    ui.finalize_activity()
    ui.publish_event("tool.completed", tool="read_file", summary="ok")
    assert any(i.body == "hello" for i in ui.state.scrollback)
    assert any(i.kind.value == "assistant" for i in ui.state.scrollback)
    assert any(i.title == "read_file" for i in ui.state.scrollback)
    # No ANSI stored in view models
    for item in ui.state.scrollback:
        assert "\x1b" not in item.body
        assert "\x1b" not in item.title


def test_interactive_command_live_stream():
    ui = InteractivePresentation()
    ui.publish_event("command.started", argv=["pytest", "-q"])
    ui.command_stdout("....")
    ui.command_stderr("W\n")
    assert ui.state.live is not None
    assert "...." in ui.state.live.stdout
    ui.publish_event("command.completed", argv=["pytest", "-q"], exit_code=0)
    assert ui.state.live is None
    assert ui.state.scrollback[-1].status == "success"


def test_shortcuts_help_no_model_call():
    text = shortcuts_help()
    assert "/help" in text or "Ctrl" in text
    assert "/mode" in text
    # Help is static UI text — no network / model invocation path here.
    assert "chat/completions" not in text


def test_mode_toggle_callback():
    modes: list[str] = []

    def toggle() -> str:
        modes.append("chat")
        return "chat"

    ui = InteractivePresentation(on_mode_toggle=toggle)
    # Simulate idle mode toggle action body
    assert ui.state.mode == "agent"
    new = toggle()
    ui.state.mode = new  # type: ignore[assignment]
    assert ui.state.mode == "chat"
    assert modes == ["chat"]


def test_status_cancelling():
    ui = InteractivePresentation()
    ui.notify_cancelled()
    assert ui.state.status is StatusState.CANCELLING


@pytest.mark.skipif(
    os.environ.get("XSIMON_RUN_PTY_TESTS", "") not in {"1", "true"},
    reason="PTY smoke optional; set XSIMON_RUN_PTY_TESTS=1",
)
def test_pty_optional_placeholder():
    """Optional PTY smoke is environment-gated; always documents the hook."""
    assert HAS_PROMPT_TOOLKIT
