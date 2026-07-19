"""Presentation-neutral UI state reducer (no ANSI, no terminal I/O).

Phase 9: committed_cells + active_cell are primary. scrollback/live remain
for backward compatibility with tests and plain reconstructors.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from xsimon.ui.cells import Cell, CellKind, CellStatus, make_cell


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
    """Application-owned presentation state (Signal Console)."""

    # Primary Phase 9 model
    committed_cells: list[Cell] = field(default_factory=list)
    active_cell: Cell | None = None
    selected_cell_id: str | None = None
    transcript_cells: list[Cell] = field(default_factory=list)  # full semantic reconstruct

    # Compatibility scroll model (synced from cells)
    scrollback: list[ScrollItem] = field(default_factory=list)
    live: LiveActivity | None = None

    status: StatusState = StatusState.IDLE
    status_meta: dict[str, Any] = field(default_factory=dict)
    mode: Literal["agent", "chat"] = "agent"
    model_label: str = ""
    workspace_label: str = ""
    online: bool = True
    profile: str = "coding"  # coding | operator (presentation only)
    follow_bottom: bool = True
    new_activity_while_scrolled: bool = False
    busy: bool = False
    max_scrollback: int = 500
    max_live_history_lines: int = 1000
    awaiting_confirmation: bool = False
    confirmation_choices: str = ""
    theme_id: str = "xsimon"
    density: str = "comfortable"
    animations: str = "auto"
    show_timestamps: bool = True
    transcript_open: bool = False

    def append_item(self, item: ScrollItem) -> None:
        self.scrollback.append(item)
        if len(self.scrollback) > self.max_scrollback:
            overflow = len(self.scrollback) - self.max_scrollback
            del self.scrollback[:overflow]
        if not self.follow_bottom:
            self.new_activity_while_scrolled = True

    def commit_cell(self, cell: Cell) -> None:
        """Append a finalized cell to committed history (presentation only)."""
        if cell.is_active():
            cell.finalize(status=CellStatus.SUCCESS)
        self.committed_cells.append(cell)
        self._trim_live_history()
        # Mirror to scrollback for compatibility
        self.append_item(_cell_to_scroll(cell))
        if not self.follow_bottom:
            self.new_activity_while_scrolled = True

    def _trim_live_history(self) -> None:
        """Bound main viewport by cell count proxy for line budget."""
        # Approximate: keep enough cells for live_history_lines (avg ~4 lines/cell)
        max_cells = max(32, self.max_live_history_lines // 3)
        if len(self.committed_cells) > max_cells:
            # Drop oldest from live view only; transcript_cells retains full if set
            overflow = len(self.committed_cells) - max_cells
            dropped = self.committed_cells[:overflow]
            del self.committed_cells[:overflow]
            # Preserve dropped in transcript archive
            if not self.transcript_cells:
                self.transcript_cells = []
            # Only prepend dropped if not already archived
            for c in dropped:
                if all(t.cell_id != c.cell_id for t in self.transcript_cells):
                    self.transcript_cells.append(c)

    def clear_live(self) -> None:
        self.live = None

    def clear_active(self) -> None:
        self.active_cell = None
        self.clear_live()

    def set_status(self, state: StatusState, **meta: Any) -> None:
        self.status = state
        if meta:
            self.status_meta = {**self.status_meta, **meta}

    def scroll_to_bottom(self) -> None:
        self.follow_bottom = True
        self.new_activity_while_scrolled = False

    def scroll_away(self) -> None:
        self.follow_bottom = False

    def expandable_cells(self) -> list[Cell]:
        cells = list(self.committed_cells)
        if self.active_cell and self.active_cell.expandable:
            cells.append(self.active_cell)
        return [c for c in cells if c.expandable]

    def select_next_expandable(self) -> Cell | None:
        cells = self.expandable_cells()
        if not cells:
            return None
        if self.selected_cell_id is None:
            self.selected_cell_id = cells[-1].cell_id
            return cells[-1]
        ids = [c.cell_id for c in cells]
        try:
            i = ids.index(self.selected_cell_id)
            nxt = cells[(i + 1) % len(cells)]
        except ValueError:
            nxt = cells[-1]
        self.selected_cell_id = nxt.cell_id
        return nxt

    def select_prev_expandable(self) -> Cell | None:
        cells = self.expandable_cells()
        if not cells:
            return None
        if self.selected_cell_id is None:
            self.selected_cell_id = cells[-1].cell_id
            return cells[-1]
        ids = [c.cell_id for c in cells]
        try:
            i = ids.index(self.selected_cell_id)
            prev = cells[(i - 1) % len(cells)]
        except ValueError:
            prev = cells[-1]
        self.selected_cell_id = prev.cell_id
        return prev

    def toggle_selected_expand(self) -> Cell | None:
        cells = self.expandable_cells()
        if not cells:
            return None
        cell = None
        if self.selected_cell_id:
            for c in cells:
                if c.cell_id == self.selected_cell_id:
                    cell = c
                    break
        if cell is None:
            cell = cells[-1]
            self.selected_cell_id = cell.cell_id
        cell.expanded = not cell.expanded
        cell.bump()
        return cell

    def all_cells_for_transcript(self) -> list[Cell]:
        """Full presentation history for transcript overlay (semantic reconstruct + live)."""
        seen: set[str] = set()
        out: list[Cell] = []
        for c in self.transcript_cells + self.committed_cells:
            if c.cell_id not in seen:
                seen.add(c.cell_id)
                out.append(c)
        if self.active_cell and self.active_cell.cell_id not in seen:
            out.append(self.active_cell)
        return out


def _cell_to_scroll(cell: Cell) -> ScrollItem:
    kind_map = {
        CellKind.USER_TASK: ItemKind.USER,
        CellKind.ASSISTANT_RESPONSE: ItemKind.ASSISTANT,
        CellKind.TOOL_GROUP: ItemKind.TOOL,
        CellKind.EDIT_PREVIEW: ItemKind.MUTATION,
        CellKind.EDIT_RESULT: ItemKind.MUTATION,
        CellKind.COMMAND_PREVIEW: ItemKind.COMMAND,
        CellKind.COMMAND_RUN: ItemKind.COMMAND,
        CellKind.CONFIRMATION: ItemKind.INFO,
        CellKind.VALIDATION_RESULT: ItemKind.INFO,
        CellKind.ERROR: ItemKind.ERROR,
        CellKind.COMPLETION: ItemKind.INFO,
        CellKind.SYSTEM_NOTICE: ItemKind.SYSTEM,
    }
    status = ""
    if cell.status is CellStatus.SUCCESS:
        status = "success"
    elif cell.status is CellStatus.FAILED:
        status = "failed"
    elif cell.status is CellStatus.DENIED:
        status = "denied"
    elif cell.status is CellStatus.CANCELLED:
        status = "cancelled"
    body = cell.body or cell.summary or cell.details
    return ScrollItem(
        kind=kind_map.get(cell.kind, ItemKind.INFO),
        title=cell.title or cell.kind.value,
        body=body,
        meta=dict(cell.meta),
        status=status,
    )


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


def _tool_verb(name: str) -> str:
    return {
        "read_file": "read",
        "list_files": "list",
        "edit_file": "edit",
        "write_file": "write",
        "shell": "shell",
        "grep": "grep",
    }.get(name, name)


def _tool_step_label(name: str, data: dict[str, Any]) -> str:
    path = data.get("path") or data.get("target") or ""
    if name == "grep":
        q = data.get("pattern") or data.get("query") or ""
        matches = data.get("match_count") or data.get("matches")
        base = f'grep   "{q}"' if q else "grep  "
        if matches is not None:
            base += f" · {matches} matches"
        return base
    short = _tool_verb(name)
    # Fixed-width verb column for timeline alignment
    verb = f"{short:6}"
    if path:
        return f"{verb} {path}"
    return verb.rstrip()


def _human_tool_group_title(steps: list[dict[str, Any]], current_name: str) -> str:
    """Human title for a multi-step tool group (presentation only)."""
    if len(steps) >= 2:
        return "Inspecting workspace"
    verb = _tool_verb(current_name)
    if verb in {"read", "list", "grep"}:
        return "Inspecting workspace"
    if verb in {"edit", "write"}:
        return "Preparing change"
    if verb == "shell":
        return "Running command"
    return "Working"


def _finalize_active_tool_group(state: UIState, *, status: CellStatus = CellStatus.SUCCESS) -> None:
    if state.active_cell and state.active_cell.kind is CellKind.TOOL_GROUP:
        cell = state.active_cell
        cell.finalize(status=status)
        if not cell.summary and cell.steps:
            last = cell.steps[-1]
            cell.summary = str(last.get("label") or last.get("summary") or "")
        state.commit_cell(cell)
        state.active_cell = None


def reduce_event(state: UIState, kind: str, data: dict[str, Any] | None = None) -> UIState:
    """Pure-ish reducer: mutates and returns the same state object for efficiency."""
    data = data or {}
    if kind == "model.requested":
        state.busy = True
        state.set_status(StatusState.THINKING, round=data.get("round"))
        state.live = LiveActivity(kind="thinking", title="Thinking…", meta=dict(data))
        # Active thinking cell if no assistant yet
        if state.active_cell is None or state.active_cell.kind not in {
            CellKind.ASSISTANT_RESPONSE,
            CellKind.TOOL_GROUP,
            CellKind.COMMAND_RUN,
            CellKind.CONFIRMATION,
        }:
            state.active_cell = make_cell(
                CellKind.ASSISTANT_RESPONSE,
                title="Thinking…",
                status=CellStatus.ACTIVE,
                meta=dict(data),
            )
    elif kind == "model.completed":
        if data.get("tool_call_count"):
            state.set_status(StatusState.THINKING, round=data.get("round"))
    elif kind == "tool.requested" or kind == "tool.started":
        name = str(data.get("tool") or data.get("name") or "tool")
        state.set_status(status_from_tool_name(name), tool=name)
        path = data.get("path") or data.get("target") or ""
        title = f"{name}"
        if path:
            title = f"{name} {path}"
        state.live = LiveActivity(kind="tool", title=title, meta=dict(data))
        # Group tools into one active tool_group cell
        if state.active_cell and state.active_cell.kind is CellKind.ASSISTANT_RESPONSE:
            # Finalize streaming assistant before tools
            if state.active_cell.body:
                state.active_cell.finalize(status=CellStatus.SUCCESS)
                state.commit_cell(state.active_cell)
            state.active_cell = None
        if state.active_cell is None or state.active_cell.kind is not CellKind.TOOL_GROUP:
            state.active_cell = make_cell(
                CellKind.TOOL_GROUP,
                title="Inspecting workspace",
                status=CellStatus.ACTIVE,
                expandable=True,
            )
        step = {
            "tool": name,
            "label": _tool_step_label(name, data),
            "status": "active",
            "path": path,
        }
        state.active_cell.steps.append(step)
        state.active_cell.title = _human_tool_group_title(state.active_cell.steps, name)
        state.active_cell.bump()
    elif kind == "tool.completed":
        name = str(data.get("tool") or data.get("name") or "tool")
        summary = str(data.get("summary") or "completed")
        if state.active_cell and state.active_cell.kind is CellKind.TOOL_GROUP:
            if state.active_cell.steps:
                prev = state.active_cell.steps[-1]
                prev["status"] = "success"
                prev["summary"] = summary
                # Keep path/pattern from the started step when completion omits them
                merged = {**prev, **data, "path": data.get("path") or prev.get("path")}
                base = _tool_step_label(name, merged)
                if summary and summary not in {"completed", "ok"}:
                    prev["label"] = f"{base} · {summary}"
                elif summary == "ok" and prev.get("path"):
                    prev["label"] = base  # path already carries meaning
                else:
                    prev["label"] = (
                        f"{base} · {summary}" if summary and summary != "completed" else base
                    )
            state.active_cell.summary = summary
            state.active_cell.bump()
            # Compatibility: one scroll item per tool completion
            state.append_item(
                ScrollItem(
                    kind=ItemKind.TOOL,
                    title=name,
                    body=summary,
                    status="success",
                    meta=dict(data),
                )
            )
        else:
            cell = make_cell(
                CellKind.TOOL_GROUP,
                title=name,
                summary=summary,
                status=CellStatus.SUCCESS,
                expandable=True,
                meta=dict(data),
            )
            cell.steps = [
                {
                    "tool": name,
                    "label": _tool_step_label(name, data),
                    "status": "success",
                    "summary": summary,
                }
            ]
            cell.finalize(status=CellStatus.SUCCESS)
            state.commit_cell(cell)
        state.clear_live()
    elif kind == "tool.failed":
        name = str(data.get("tool") or data.get("name") or "tool")
        summary = str(data.get("summary") or data.get("error_code") or "failed")
        if state.active_cell and state.active_cell.kind is CellKind.TOOL_GROUP:
            if state.active_cell.steps:
                state.active_cell.steps[-1]["status"] = "failed"
                state.active_cell.steps[-1]["summary"] = summary
            state.active_cell.finalize(status=CellStatus.FAILED)
            state.commit_cell(state.active_cell)
            state.active_cell = None
        else:
            cell = make_cell(
                CellKind.TOOL_GROUP,
                title=name,
                summary=summary,
                status=CellStatus.FAILED,
                meta=dict(data),
            )
            cell.finalize(status=CellStatus.FAILED)
            state.commit_cell(cell)
        state.clear_live()
    elif kind in {"mutation.previewed", "permission.confirmation_created"} and data.get(
        "category"
    ) in {None, "WRITE", "write"}:
        path = str(data.get("path") or data.get("target") or "")
        state.set_status(StatusState.AWAITING_APPROVAL)
        state.awaiting_confirmation = True
        preview = str(data.get("preview") or "")
        state.live = LiveActivity(
            kind="mutation",
            title=f"Edit awaiting approval · {path}",
            body=preview,
            meta=dict(data),
        )
        _finalize_active_tool_group(state)
        state.active_cell = make_cell(
            CellKind.EDIT_PREVIEW,
            title=f"Edit · {path}",
            body=preview,
            summary=path,
            status=CellStatus.ACTIVE,
            expandable=True,
            meta=dict(data),
        )
        state.active_cell.details = preview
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
        if state.active_cell and state.active_cell.kind in {
            CellKind.EDIT_PREVIEW,
            CellKind.CONFIRMATION,
        }:
            state.active_cell.kind = CellKind.EDIT_RESULT
            state.active_cell.title = f"Mutation · {path}"
            state.active_cell.summary = str(
                data.get("summary") or data.get("operation") or "applied"
            )
            state.active_cell.finalize(status=CellStatus.SUCCESS)
            state.commit_cell(state.active_cell)
            state.active_cell = None
        else:
            cell = make_cell(
                CellKind.EDIT_RESULT,
                title=f"Mutation · {path}",
                summary=str(data.get("summary") or "applied"),
                status=CellStatus.SUCCESS,
                meta=dict(data),
            )
            cell.finalize(status=CellStatus.SUCCESS)
            state.commit_cell(cell)
        state.clear_live()
    elif kind in {"mutation.denied", "mutation.cancelled", "mutation.failed", "mutation.stale"}:
        path = str(data.get("path") or "")
        st = "denied" if "denied" in kind else ("cancelled" if "cancel" in kind else "failed")
        cst = {
            "denied": CellStatus.DENIED,
            "cancelled": CellStatus.CANCELLED,
            "failed": CellStatus.FAILED,
        }.get(st, CellStatus.FAILED)
        if "stale" in kind:
            cst = CellStatus.STALE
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
        if state.active_cell and state.active_cell.kind in {
            CellKind.EDIT_PREVIEW,
            CellKind.CONFIRMATION,
        }:
            state.active_cell.kind = CellKind.EDIT_RESULT
            state.active_cell.finalize(status=cst)
            state.active_cell.summary = kind
            state.commit_cell(state.active_cell)
            state.active_cell = None
        else:
            cell = make_cell(
                CellKind.EDIT_RESULT,
                title=f"Mutation · {path}",
                summary=kind,
                status=cst,
                meta=dict(data),
            )
            cell.finalize(status=cst)
            state.commit_cell(cell)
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
        _finalize_active_tool_group(state)
        state.active_cell = make_cell(
            CellKind.COMMAND_PREVIEW,
            title=cmd or "command",
            body=str(data.get("preview") or ""),
            summary="approval required",
            status=CellStatus.ACTIVE,
            expandable=True,
            meta=dict(data),
        )
        state.active_cell.details = str(data.get("preview") or "")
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
        if state.active_cell and state.active_cell.kind is CellKind.COMMAND_PREVIEW:
            state.active_cell.kind = CellKind.COMMAND_RUN
            state.active_cell.title = cmd
            state.active_cell.summary = "running"
            state.active_cell.status = CellStatus.ACTIVE
            state.active_cell.bump()
        else:
            _finalize_active_tool_group(state)
            state.active_cell = make_cell(
                CellKind.COMMAND_RUN,
                title=cmd or "command",
                summary="running",
                status=CellStatus.ACTIVE,
                expandable=True,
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
            cst = CellStatus.SUCCESS
        elif "denied" in kind or "blocked" in kind:
            st = "denied"
            cst = CellStatus.DENIED
        elif "cancel" in kind:
            st = "cancelled"
            cst = CellStatus.CANCELLED
        else:
            st = "failed"
            cst = CellStatus.FAILED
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
        if state.active_cell and state.active_cell.kind in {
            CellKind.COMMAND_RUN,
            CellKind.COMMAND_PREVIEW,
        }:
            cell = state.active_cell
            cell.kind = CellKind.COMMAND_RUN
            cell.title = cmd or cell.title
            cell.summary = body
            if state.live:
                cell.stdout = state.live.stdout
                cell.stderr = state.live.stderr
            cell.finalize(status=cst)
            state.commit_cell(cell)
            state.active_cell = None
        else:
            cell = make_cell(
                CellKind.COMMAND_RUN,
                title=cmd or "command",
                summary=body,
                status=cst,
                expandable=True,
                meta=dict(data),
            )
            cell.finalize(status=cst)
            state.commit_cell(cell)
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
        cell = make_cell(
            CellKind.VALIDATION_RESULT,
            title="Validation",
            summary=str(result),
            status=CellStatus.SUCCESS if result == "PASSED" else CellStatus.FAILED,
            meta=dict(data),
        )
        cell.finalize(status=cell.status)
        state.commit_cell(cell)
    elif kind == "agent.terminated":
        state.busy = False
        state.awaiting_confirmation = False
        reason = str(data.get("reason") or "")
        if reason in {"cancelled"}:
            state.set_status(StatusState.IDLE)
        elif reason in {"model_unavailable"}:
            state.set_status(StatusState.OFFLINE)
            state.online = False
        elif reason in {"model_error", "internal_error"}:
            state.set_status(StatusState.FAILED)
        else:
            state.set_status(StatusState.IDLE)
        # Finalize any open active cell
        if state.active_cell is not None:
            if reason == "cancelled":
                state.active_cell.finalize(status=CellStatus.CANCELLED)
            else:
                state.active_cell.finalize(status=CellStatus.SUCCESS)
            state.commit_cell(state.active_cell)
            state.active_cell = None
        state.clear_live()
    return state


def append_assistant_fragment(state: UIState, text: str) -> None:
    if state.live is None or state.live.kind != "assistant":
        state.live = LiveActivity(kind="assistant", title="Assistant", body=text)
    else:
        state.live.body += text
    # Active cell
    if state.active_cell is None or state.active_cell.kind is not CellKind.ASSISTANT_RESPONSE:
        # Close tool group if open
        if state.active_cell and state.active_cell.kind is CellKind.TOOL_GROUP:
            state.active_cell.finalize(status=CellStatus.SUCCESS)
            state.commit_cell(state.active_cell)
        state.active_cell = make_cell(
            CellKind.ASSISTANT_RESPONSE,
            title="",
            body=text,
            status=CellStatus.ACTIVE,
        )
    else:
        state.active_cell.body += text
        state.active_cell.bump()


def finalize_assistant(state: UIState, *, cancelled: bool = False) -> None:
    # Prefer cell path (commit_cell mirrors scrollback once).
    if state.active_cell and state.active_cell.kind is CellKind.ASSISTANT_RESPONSE:
        st = CellStatus.CANCELLED if cancelled else CellStatus.SUCCESS
        if state.live is not None and state.live.kind == "assistant" and not state.active_cell.body:
            state.active_cell.body = state.live.body
        state.active_cell.finalize(status=st)
        state.commit_cell(state.active_cell)
        state.active_cell = None
        state.clear_live()
    elif state.active_cell and state.active_cell.kind is CellKind.TOOL_GROUP:
        st = CellStatus.CANCELLED if cancelled else CellStatus.SUCCESS
        state.active_cell.finalize(status=st)
        state.commit_cell(state.active_cell)
        state.active_cell = None
        state.clear_live()
    elif state.live is not None and state.live.kind == "assistant":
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
        if len(state.live.stdout) > 32_000:
            state.live.stdout = state.live.stdout[-32_000:]
    else:
        state.live.stderr += text
        if len(state.live.stderr) > 16_000:
            state.live.stderr = state.live.stderr[-16_000:]
    if state.active_cell and state.active_cell.kind is CellKind.COMMAND_RUN:
        if stream == "stdout":
            state.active_cell.stdout = state.live.stdout
        else:
            state.active_cell.stderr = state.live.stderr
        state.active_cell.bump()


def append_user_task(state: UIState, text: str) -> Cell:
    """Create a committed user task cell."""
    cell = make_cell(
        CellKind.USER_TASK,
        title="YOU",
        body=text,
        status=CellStatus.SUCCESS,
    )
    cell.finalize(status=CellStatus.SUCCESS)
    state.commit_cell(cell)
    return cell


def append_error_cell(state: UIState, message: str) -> Cell:
    cell = make_cell(
        CellKind.ERROR,
        title="error",
        body=message,
        summary=message,
        status=CellStatus.FAILED,
    )
    cell.finalize(status=CellStatus.FAILED)
    state.commit_cell(cell)
    return cell


def append_notice_cell(state: UIState, message: str) -> Cell:
    cell = make_cell(
        CellKind.SYSTEM_NOTICE,
        title="info",
        body=message,
        summary=message,
        status=CellStatus.IDLE,
    )
    cell.finalize(status=CellStatus.IDLE)
    state.commit_cell(cell)
    return cell
