"""Presentation interfaces between core execution and terminal rendering."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

ConfirmationChoice = Literal["approve", "deny", "cancel", "grant"]
ConfirmationKind = Literal["mutation", "command"]


@dataclass(frozen=True, slots=True)
class ConfirmationRequest:
    """Logical confirmation request — bound action already stored in core."""

    kind: ConfirmationKind
    preview_text: str
    allow_grant: bool = False
    confirmation_id: str | None = None
    summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class PresentationSink(Protocol):
    """Semantic facts and transient stream updates for renderers."""

    def publish_event(self, kind: str, **data: Any) -> None:
        """Observe a semantic event (already ledgered by core)."""

    def assistant_fragment(self, text: str) -> None:
        """Transient assistant token/text fragment (not ledgered)."""

    def command_stdout(self, text: str) -> None:
        """Transient command stdout fragment."""

    def command_stderr(self, text: str) -> None:
        """Transient command stderr fragment."""

    def set_status(self, state: str, **meta: Any) -> None:
        """Set active status label and optional metadata."""

    def clear_status(self) -> None:
        """Clear active status."""

    def finalize_activity(self, *, cancelled: bool = False) -> None:
        """Finalize the current live activity into stable scrollback."""

    def show_error(self, message: str) -> None:
        """User-facing error message."""

    def show_info(self, message: str) -> None:
        """User-facing informational message."""

    def show_user_message(self, text: str) -> None:
        """Record a submitted user message in the presentation history."""

    def show_tool_summary(self, name: str, summary: str) -> None:
        """Concise tool completion summary for the UI."""

    def show_preview(self, text: str) -> None:
        """Show a mutation or command preview before confirmation."""

    def notify_cancelled(self) -> None:
        """Notify that cancellation is in progress or completed."""


@runtime_checkable
class LiveUpdateSink(Protocol):
    def command_stdout(self, text: str) -> None: ...

    def command_stderr(self, text: str) -> None: ...


@runtime_checkable
class ConfirmationPort(Protocol):
    def request_confirmation(self, request: ConfirmationRequest) -> ConfirmationChoice:
        """Block until user decides; never reconstructs the action."""


class NullPresentation:
    """No-op presentation sink for headless tests."""

    def publish_event(self, kind: str, **data: Any) -> None:
        return

    def assistant_fragment(self, text: str) -> None:
        return

    def command_stdout(self, text: str) -> None:
        return

    def command_stderr(self, text: str) -> None:
        return

    def set_status(self, state: str, **meta: Any) -> None:
        return

    def clear_status(self) -> None:
        return

    def finalize_activity(self, *, cancelled: bool = False) -> None:
        return

    def show_error(self, message: str) -> None:
        return

    def show_info(self, message: str) -> None:
        return

    def show_user_message(self, text: str) -> None:
        return

    def show_tool_summary(self, name: str, summary: str) -> None:
        return

    def show_preview(self, text: str) -> None:
        return

    def notify_cancelled(self) -> None:
        return


class InputFnConfirmation:
    """Confirmation port backed by a simple input function (tests / plain)."""

    def __init__(
        self,
        input_fn: Callable[[str], str],
        *,
        on_message: Callable[[str], None] | None = None,
    ) -> None:
        self._input_fn = input_fn
        self._on_message = on_message

    def request_confirmation(self, request: ConfirmationRequest) -> ConfirmationChoice:
        from xsimon.confirm_ui import parse_confirmation_choice

        try:
            raw = self._input_fn("confirm> ")
        except KeyboardInterrupt:
            if self._on_message:
                self._on_message("(cancelled)")
            return "cancel"
        except EOFError:
            return "cancel"
        return parse_confirmation_choice(raw, allow_grant=request.allow_grant)
