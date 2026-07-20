"""Plain-terminal presentation: sequential line output, no cursor control."""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any, TextIO

from xsimon.confirm_ui import parse_confirmation_choice
from xsimon.ui.contracts import ConfirmationChoice, ConfirmationRequest
from xsimon.ui.renderables import format_live, format_scroll_item, status_line, use_unicode
from xsimon.ui.state import (
    StatusState,
    UIState,
    append_assistant_fragment,
    append_command_stream,
    append_error_cell,
    append_notice_cell,
    append_user_task,
    finalize_assistant,
    reduce_event,
)
from xsimon.ui.symbols import get_symbols


class PlainPresentation:
    """Line-oriented renderer implementing PresentationSink + ConfirmationPort."""

    def __init__(
        self,
        *,
        stdout: TextIO | None = None,
        stderr: TextIO | None = None,
        input_fn: Callable[[str], str] | None = None,
        unicode: bool = True,
        color: bool = True,
        model_label: str = "",
        mode: str = "agent",
    ) -> None:
        self.stdout = stdout or sys.stdout
        self.stderr = stderr or sys.stderr
        self._input_fn = input_fn
        self.unicode = use_unicode(enabled=unicode)
        self.color = color
        self.state = UIState(mode=mode if mode in {"agent", "chat"} else "agent")
        if model_label:
            self.state.model_label = model_label
        self._last_status: str | None = None
        self._assistant_open = False

    # --- PresentationSink ---

    def publish_event(self, kind: str, **data: Any) -> None:
        reduce_event(self.state, kind, data)
        # Selective plain-mode announcements
        if kind in {
            "tool.completed",
            "tool.failed",
            "command.completed",
            "command.failed",
            "command.timed_out",
            "command.denied",
            "command.cancelled",
            "mutation.completed",
            "mutation.denied",
            "mutation.cancelled",
            "file.changed",
            "validation.completed",
        }:
            if self.state.scrollback:
                item = self.state.scrollback[-1]
                self._write(format_scroll_item(item, unicode=self.unicode) + "\n")

    def assistant_fragment(self, text: str) -> None:
        if not text:
            return
        append_assistant_fragment(self.state, text)
        self._assistant_open = True
        self.stdout.write(text)
        self.stdout.flush()

    def command_stdout(self, text: str) -> None:
        append_command_stream(self.state, stream="stdout", text=text)
        self.stdout.write(text)
        self.stdout.flush()

    def command_stderr(self, text: str) -> None:
        append_command_stream(self.state, stream="stderr", text=text)
        self.stderr.write(text)
        self.stderr.flush()

    def set_status(self, state: str, **meta: Any) -> None:
        try:
            st = StatusState(state) if state in {s.value for s in StatusState} else None
        except ValueError:
            st = None
        if st is None:
            # Map common keys
            mapping = {
                "thinking": StatusState.THINKING,
                "idle": StatusState.IDLE,
                "running": StatusState.RUNNING,
                "cancelling": StatusState.CANCELLING,
                "awaiting": StatusState.AWAITING_APPROVAL,
                "awaiting approval": StatusState.AWAITING_APPROVAL,
                "offline": StatusState.OFFLINE,
                "failed": StatusState.FAILED,
                "reading": StatusState.READING,
                "searching": StatusState.SEARCHING,
            }
            st = mapping.get(state.lower(), StatusState.THINKING)
        self.state.set_status(st, **meta)
        line = status_line(self.state, unicode=self.unicode)
        if line != self._last_status:
            self._last_status = line
            # Status to stderr so stdout stays clean for piping
            self.stderr.write(f"[{line}]\n")
            self.stderr.flush()

    def clear_status(self) -> None:
        self.state.set_status(StatusState.IDLE)
        self._last_status = None

    def finalize_activity(self, *, cancelled: bool = False) -> None:
        if self._assistant_open:
            if not cancelled:
                self.stdout.write("\n")
                self.stdout.flush()
            finalize_assistant(self.state, cancelled=cancelled)
            self._assistant_open = False
        elif self.state.live is not None:
            live_txt = format_live(self.state, unicode=self.unicode)
            if live_txt and self.state.live.kind not in {"assistant"}:
                # Already streamed or announced; just clear
                pass
            self.state.clear_live()

    def show_error(self, message: str) -> None:
        append_error_cell(self.state, message)
        sym = get_symbols(unicode=self.unicode)
        self.stderr.write(f"{sym.failed} error: {message}\n")
        self.stderr.flush()

    def show_info(self, message: str) -> None:
        append_notice_cell(self.state, message)
        sym = get_symbols(unicode=self.unicode)
        self.stdout.write(f"{sym.ready} {message}\n")
        self.stdout.flush()

    def show_user_message(self, text: str) -> None:
        append_user_task(self.state, text)

    def show_tool_summary(self, name: str, summary: str) -> None:
        reduce_event(
            self.state, "tool.completed", {"tool": name, "summary": summary}
        )
        sym = get_symbols(unicode=self.unicode)
        self.stderr.write(f"{sym.step} {name}: {summary}\n")
        self.stderr.flush()

    def show_preview(self, text: str) -> None:
        sym = get_symbols(unicode=self.unicode)
        self.stdout.write(f"{sym.decision} Approval required\n")
        self.stdout.write(text.rstrip("\n") + "\n")
        self.stdout.flush()

    def notify_cancelled(self) -> None:
        self.state.set_status(StatusState.CANCELLING)
        sym = get_symbols(unicode=self.unicode)
        self.stderr.write(f"{sym.failed} interrupted\n")
        self.stderr.flush()

    # --- ConfirmationPort ---

    def request_confirmation(self, request: ConfirmationRequest) -> ConfirmationChoice:
        self.show_preview(request.preview_text)
        self.set_status("Awaiting approval")
        self.state.awaiting_confirmation = True
        read = self._input_fn
        if read is None:

            def _read(prompt: str) -> str:
                self.stdout.write(prompt)
                self.stdout.flush()
                line = sys.stdin.readline()
                if line == "":
                    raise EOFError
                return line.rstrip("\n")

            read = _read
        try:
            raw = read("confirm> ")
        except KeyboardInterrupt:
            self.stderr.write("\n(cancelled)\n")
            self.stderr.flush()
            self.state.awaiting_confirmation = False
            return "cancel"
        except EOFError:
            self.state.awaiting_confirmation = False
            return "cancel"
        choice = parse_confirmation_choice(raw, allow_grant=request.allow_grant)
        self.state.awaiting_confirmation = False
        return choice

    def _write(self, text: str) -> None:
        self.stdout.write(text)
        self.stdout.flush()
