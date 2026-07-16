"""Plain presentation and UI mode selection tests."""

from __future__ import annotations

import io

from xsimon.ui.contracts import ConfirmationRequest
from xsimon.ui.plain import PlainPresentation
from xsimon.ui.selection import UiMode, resolve_ui_mode, terminal_capable


class _FakeIO(io.StringIO):
    def isatty(self) -> bool:  # type: ignore[override]
        return False


class _TtyIO(io.StringIO):
    def isatty(self) -> bool:  # type: ignore[override]
        return True


def test_auto_non_tty_selects_plain():
    mode = resolve_ui_mode(
        UiMode.AUTO,
        stdin=_FakeIO(),
        stdout=_FakeIO(),
        environ={"TERM": "xterm"},
    )
    assert mode is UiMode.PLAIN


def test_auto_tty_selects_interactive():
    mode = resolve_ui_mode(
        UiMode.AUTO,
        stdin=_TtyIO(),
        stdout=_TtyIO(),
        environ={"TERM": "xterm-256color"},
    )
    assert mode is UiMode.INTERACTIVE


def test_term_dumb_selects_plain():
    mode = resolve_ui_mode(
        UiMode.AUTO,
        stdin=_TtyIO(),
        stdout=_TtyIO(),
        environ={"TERM": "dumb"},
    )
    assert mode is UiMode.PLAIN


def test_oneshot_auto_is_plain():
    mode = resolve_ui_mode(
        UiMode.AUTO,
        oneshot=True,
        stdin=_TtyIO(),
        stdout=_TtyIO(),
        environ={"TERM": "xterm"},
    )
    assert mode is UiMode.PLAIN


def test_force_plain():
    mode = resolve_ui_mode(
        "plain",
        stdin=_TtyIO(),
        stdout=_TtyIO(),
        environ={"TERM": "xterm"},
    )
    assert mode is UiMode.PLAIN


def test_ci_not_capable():
    assert not terminal_capable(
        stdin=_TtyIO(),
        stdout=_TtyIO(),
        environ={"TERM": "xterm", "CI": "true"},
    )


def test_plain_streams_assistant_without_ansi_control():
    out = io.StringIO()
    err = io.StringIO()
    ui = PlainPresentation(stdout=out, stderr=err)
    ui.assistant_fragment("Hello")
    ui.assistant_fragment(" world")
    ui.finalize_activity()
    assert out.getvalue().startswith("Hello world")
    assert "\x1b[" not in out.getvalue()  # no cursor addressing


def test_plain_confirmation_empty_denies():
    out = io.StringIO()
    err = io.StringIO()
    answers = iter([""])
    ui = PlainPresentation(
        stdout=out,
        stderr=err,
        input_fn=lambda _p: next(answers),
    )
    choice = ui.request_confirmation(
        ConfirmationRequest(kind="mutation", preview_text="PREVIEW", allow_grant=False)
    )
    assert choice == "deny"
    assert "PREVIEW" in out.getvalue()


def test_plain_confirmation_approve():
    out = io.StringIO()
    err = io.StringIO()
    ui = PlainPresentation(
        stdout=out,
        stderr=err,
        input_fn=lambda _p: "a",
    )
    choice = ui.request_confirmation(
        ConfirmationRequest(kind="command", preview_text="cmd", allow_grant=True)
    )
    assert choice == "approve"


def test_plain_command_stdout_callback():
    out = io.StringIO()
    err = io.StringIO()
    ui = PlainPresentation(stdout=out, stderr=err)
    ui.command_stdout("line1\n")
    ui.command_stderr("e1\n")
    assert "line1" in out.getvalue()
    assert "e1" in err.getvalue()


def test_semantic_events_have_no_ansi():
    out = io.StringIO()
    err = io.StringIO()
    ui = PlainPresentation(stdout=out, stderr=err)
    ui.publish_event("tool.completed", tool="read_file", summary="ok")
    for item in ui.state.scrollback:
        assert "\x1b" not in item.body
        assert "\x1b" not in item.title
