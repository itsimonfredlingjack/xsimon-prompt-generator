"""Presentation-neutral UI state reducer (no ANSI, no terminal I/O)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal


class StatusState(StrEnum):
    IDLE = "Idle"
    THINKING = "Thinking"
    READING = "Reading"
    SEARCHING = "Searching"
    PREPARING_EDIT = "Preparing edit"
    RUNNING = "Running"
    AWAITING_APPROVAL = "Awaiting approval"
    CANCELLING = "Cancelling"
    OFFLINE = "Offline"
    FAILED = "Failed"


class ItemKind(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"
    MUTATION = "mutation"
    COMMAND = "command"
    ERROR = "error"
    INFO = "info"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True)
class ScrollItem:
    """Stable scrollback entry — presentation-neutral view model."""

    kind: ItemKind
    title: str
    body: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    status: str = ""  # success | failed | denied | cancelled | pending | ""


@dataclass
class LiveActivity:
    kind: str = ""  # thinking | assistant | tool | command | mutation | confirm
    title: str = ""
    body: str = ""
    stdout: str = ""
    stderr: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class UIState:
    """Application-owned presentation state."""

    scrollback: list[ScrollItem] = field(default_factory=list)
    live: LiveActivity | None = None
    status: StatusState = StatusState.IDLE
    status_meta: dict[str, Any] = field(default_factory=dict)
    mode: Literal["agent", "chat"] = "agent"
    model_label: str = ""
    follow_bottom: bool = True
    new_activity_while_scrolled: bool = False
    busy: bool = False
    max_scrollback: int = 500
    awaiting_confirmation: bool = False
    confirmation_choices: str = ""

    def append_item(self, item: ScrollItem) -> None:
        self.scrollback.append(item)
        if len(self.scrollback) > self.max_scrollback:
            # Drop oldest presentation items only
            overflow = len(self.scrollback) - self.max_scrollback
            del self.scrollback[:overflow]
        if not self.follow_bottom:
            self.new_activity_while_scrolled = True

    def clear_live(self) -> None:
        self.live = None

    def set_status(self, state: StatusState, **meta: Any) -> None:
        self.status = state
        if meta:
            self.status_meta = {**self.status_meta, **meta}
        else:
            # Keep existing meta keys that are session-level
            pass

    def scroll_to_bottom(self) -> None:
        self.follow_bottom = True
        self.new_activity_while_scrolled = False

    def scroll_away(self) -> None:
        self.follow_bottom = False


def status_from_tool_name(name: str) -> StatusState:
    if name in {"read_file", "list_files"}:
        return StatusState.READING
    if name == "grep":
        return StatusState.SEARCHING
    if name in {"edit_file", "write_file"}:
        return StatusState.PREPARING_EDIT
    if name == "shell":
        return StatusState.RUNNING
    return StatusState.THINKING


def reduce_event(state: UIState, kind: str, data: dict[str, Any] | None = None) -> UIState:
    """Pure-ish reducer: mutates and returns the same state object for efficiency."""
    data = data or {}
    if kind == "model.requested":
        state.busy = True
        state.set_status(
            StatusState.THINKING,
            round=data.get("round"),
        )
        state.live = LiveActivity(kind="thinking", title="Thinking…", meta=dict(data))
    elif kind == "model.completed":
        if not data.get("tool_call_count"):
            # Final text handled via assistant fragments
            pass
        else:
            state.set_status(StatusState.THINKING, round=data.get("round"))
    elif kind == "tool.requested" or kind == "tool.started":
        name = str(data.get("tool") or data.get("name") or "tool")
        state.set_status(status_from_tool_name(name), tool=name)
        path = data.get("path") or data.get("target") or ""
        title = f"{name}"
        if path:
            title = f"{name} {path}"
        state.live = LiveActivity(kind="tool", title=title, meta=dict(data))
    elif kind == "tool.completed":
        name = str(data.get("tool") or data.get("name") or "tool")
        summary = str(data.get("summary") or "completed")
        state.append_item(
            ScrollItem(
                kind=ItemKind.TOOL,
                title=name,
                body=summary,
                status="success",
                meta=dict(data),
            )
        )
        state.clear_live()
    elif kind == "tool.failed":
        name = str(data.get("tool") or data.get("name") or "tool")
        summary = str(data.get("summary") or data.get("error_code") or "failed")
        state.append_item(
            ScrollItem(
                kind=ItemKind.TOOL,
                title=name,
                body=summary,
                status="failed",
                meta=dict(data),
            )
        )
        state.clear_live()
    elif kind in {"mutation.previewed", "permission.confirmation_created"} and data.get(
        "category"
    ) in {None, "WRITE", "write"}:
        path = str(data.get("path") or data.get("target") or "")
        state.set_status(StatusState.AWAITING_APPROVAL)
        state.awaiting_confirmation = True
        state.live = LiveActivity(
            kind="mutation",
            title=f"Edit awaiting approval · {path}",
            body=str(data.get("preview") or ""),
            meta=dict(data),
        )
    elif kind == "mutation.completed" or kind == "file.changed":
        path = str(data.get("path") or "")
        state.append_item(
            ScrollItem(
                kind=ItemKind.MUTATION,
                title=f"Mutation · {path}",
                body=str(data.get("summary") or data.get("operation") or "applied"),
                status="success",
                meta=dict(data),
            )
        )
        state.awaiting_confirmation = False
        state.clear_live()
    elif kind in {"mutation.denied", "mutation.cancelled", "mutation.failed", "mutation.stale"}:
        path = str(data.get("path") or "")
        st = "denied" if "denied" in kind else ("cancelled" if "cancel" in kind else "failed")
        state.append_item(
            ScrollItem(
                kind=ItemKind.MUTATION,
                title=f"Mutation · {path}",
                body=kind,
                status=st,
                meta=dict(data),
            )
        )
        state.awaiting_confirmation = False
        state.clear_live()
    elif kind == "command.previewed":
        argv = data.get("argv") or []
        cmd = " ".join(str(x) for x in argv) if isinstance(argv, list) else str(argv)
        state.set_status(StatusState.AWAITING_APPROVAL)
        state.awaiting_confirmation = True
        state.live = LiveActivity(
            kind="command",
            title=f"Command awaiting approval · {cmd}",
            body=str(data.get("preview") or ""),
            meta=dict(data),
        )
    elif kind == "command.started":
        argv = data.get("argv") or []
        cmd = " ".join(str(x) for x in argv) if isinstance(argv, list) else str(argv)
        state.set_status(StatusState.RUNNING)
        state.awaiting_confirmation = False
        state.live = LiveActivity(
            kind="command",
            title=f"Running · {cmd}",
            meta=dict(data),
        )
    elif kind in {
        "command.completed",
        "command.failed",
        "command.timed_out",
        "command.denied",
        "command.cancelled",
        "command.blocked",
    }:
        argv = data.get("argv") or []
        cmd = " ".join(str(x) for x in argv) if isinstance(argv, list) else str(argv)
        if "completed" in kind:
            st = "success"
        elif "denied" in kind or "blocked" in kind:
            st = "denied"
        elif "cancel" in kind:
            st = "cancelled"
        else:
            st = "failed"
        exit_code = data.get("exit_code")
        body = f"exit={exit_code}" if exit_code is not None else kind
        state.append_item(
            ScrollItem(
                kind=ItemKind.COMMAND,
                title=cmd or "command",
                body=body,
                status=st,
                meta=dict(data),
            )
        )
        state.awaiting_confirmation = False
        state.clear_live()
    elif kind == "validation.completed":
        result = data.get("result", "UNKNOWN")
        state.append_item(
            ScrollItem(
                kind=ItemKind.INFO,
                title="Validation",
                body=str(result),
                status="success" if result == "PASSED" else "failed",
                meta=dict(data),
            )
        )
    elif kind == "agent.terminated":
        state.busy = False
        state.awaiting_confirmation = False
        reason = str(data.get("reason") or "")
        if reason in {"cancelled"}:
            state.set_status(StatusState.IDLE)
        elif reason in {"model_unavailable"}:
            state.set_status(StatusState.OFFLINE)
        elif reason in {"model_error", "internal_error"}:
            state.set_status(StatusState.FAILED)
        else:
            state.set_status(StatusState.IDLE)
        state.clear_live()
    return state


def append_assistant_fragment(state: UIState, text: str) -> None:
    if state.live is None or state.live.kind != "assistant":
        state.live = LiveActivity(kind="assistant", title="Assistant", body=text)
    else:
        state.live.body += text


def finalize_assistant(state: UIState, *, cancelled: bool = False) -> None:
    if state.live is not None and state.live.kind == "assistant":
        state.append_item(
            ScrollItem(
                kind=ItemKind.ASSISTANT,
                title="Assistant",
                body=state.live.body,
                status="cancelled" if cancelled else "success",
            )
        )
        state.clear_live()


def append_command_stream(state: UIState, *, stream: str, text: str) -> None:
    if state.live is None:
        state.live = LiveActivity(kind="command", title="Command")
    if stream == "stdout":
        state.live.stdout += text
        # Bound live buffer for UI only
        if len(state.live.stdout) > 32_000:
            state.live.stdout = state.live.stdout[-32_000:]
    else:
        state.live.stderr += text
        if len(state.live.stderr) > 16_000:
            state.live.stderr = state.live.stderr[-16_000:]
