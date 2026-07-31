"""Presentation-neutral UI state reducer (no ANSI, no terminal I/O).

Phase 9: committed_cells + active_cell are primary. scrollback/live remain
for backward compatibility with tests and plain reconstructors.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from xsimon.ui.cells import Cell, CellKind, CellStatus, make_cell
from xsimon.ui.presentation import stamp_cell_presentation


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
        stamp_cell_presentation(cell)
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
        if state is not StatusState.IDLE and "turn" in self.status_meta:
            # `turn` is the last turn's telemetry. Leaving it in place would
            # report the previous turn's timing over the one now running.
            self.status_meta = {
                k: v for k, v in self.status_meta.items() if k != "turn"
            }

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


_PENDING_STEP_STATUSES = frozenset({"", "active", "running", "pending"})


def _claim_step(cell: Cell, name: str) -> dict[str, Any] | None:
    """The step a ``tool.completed`` / ``tool.failed`` event belongs to.

    These events used to resolve ``steps[-1]`` unconditionally. When two tools
    were started before either reported back — the agent requesting a second
    read while the first is still in flight — the outcome landed on the newest
    row and the earlier step stayed "running" forever, inside a group whose own
    header had already resolved to ✓.

    Match on the tool name and take the oldest outstanding step, since the agent
    loop dispatches in order. Falling back to any outstanding step, and only
    then to the last one, keeps the previous behaviour for the single-step case.
    """
    steps = cell.steps or []
    for step in steps:
        if (
            str(step.get("tool") or "") == name
            and step.get("status") in _PENDING_STEP_STATUSES
        ):
            return step
    for step in steps:
        if step.get("status") in _PENDING_STEP_STATUSES:
            return step
    return steps[-1] if steps else None


def _finalize_active_tool_group(state: UIState, *, status: CellStatus = CellStatus.SUCCESS) -> None:
    if state.active_cell and state.active_cell.kind is CellKind.TOOL_GROUP:
        cell = state.active_cell
        cell.finalize(status=status)
        if not cell.summary and cell.steps:
            last = cell.steps[-1]
            cell.summary = str(last.get("label") or last.get("summary") or "")
        state.commit_cell(cell)
        state.active_cell = None


def _is_solo_list_files_group(cell: Cell, *, include_active: bool = False) -> bool:
    """True when ``cell`` represents exactly one list_files operation.

    This is the semantic boundary between a specialized FILE_LIST cell and a
    generic multi-tool timeline: the cell must have *exactly one* recorded
    step overall (not just exactly one list_files-named step among several),
    and that step must be list_files. Any other step present — regardless
    of its own tool name or status — means this is a multi-tool group and
    must never specialize, or the other steps would be hidden, reordered,
    or discarded.
    """
    steps = cell.steps or []
    if len(steps) != 1:
        return False
    if str(steps[0].get("tool") or "") != "list_files":
        return False
    if include_active:
        return True
    return str(steps[0].get("status") or "") in {"success", "failed"}


def _apply_list_files_semantics(
    cell: Cell, data: dict[str, Any], step: dict[str, Any] | None = None
) -> None:
    """Enrich the current list_files step, and — only when this cell is a
    solo list_files operation — the whole cell (title/status/summary/meta).

    A list_files step inside a larger multi-tool group only receives its
    own structured label/summary; the shared group title, status, and
    ``meta["file_list"]`` (which drives FILE_LIST specialization and
    duplicate-assistant suppression) are left untouched so the group keeps
    rendering as a generic tool timeline with every step intact.
    """
    from xsimon.ui.file_list import (
        apply_list_files_to_cell,
        format_count_label,
        observation_from_event_data,
    )

    obs = observation_from_event_data(data)
    # Enrich the step the outcome was claimed for. Re-deriving `steps[-1]` here
    # meant that when a second tool started before this one reported back, the
    # tool-name guard below simply failed and the correct step kept its bare
    # label -- the quiet half of the bug `_claim_step` fixes loudly.
    step = step if step is not None else (cell.steps[-1] if cell.steps else None)
    if step is not None:
        if str(step.get("tool") or "") == "list_files":
            step["label"] = f"list_files · {format_count_label(obs)}"
            step["summary"] = format_count_label(obs)
            step["file_list"] = obs.to_meta()
    if _is_solo_list_files_group(cell, include_active=True):
        apply_list_files_to_cell(cell, obs)


def _handle_list_files_failed(state: UIState, data: dict[str, Any]) -> None:
    from xsimon.ui.file_list import (
        apply_list_files_to_cell,
        observation_from_failure_data,
    )

    obs = observation_from_failure_data(data)
    if state.active_cell is None or state.active_cell.kind is not CellKind.TOOL_GROUP:
        cell = make_cell(
            CellKind.TOOL_GROUP,
            title="inspect workspace",
            status=CellStatus.FAILED,
            expandable=False,
        )
        cell.steps = [
            {
                "tool": "list_files",
                "label": "list_files · failed",
                "status": "failed",
                "summary": obs.error,
            }
        ]
        state.active_cell = cell
    apply_list_files_to_cell(state.active_cell, obs)
    if state.active_cell.steps:
        state.active_cell.steps[-1]["status"] = "failed"
        state.active_cell.steps[-1]["summary"] = obs.error
    state.active_cell.finalize(status=CellStatus.FAILED)
    state.commit_cell(state.active_cell)
    state.active_cell = None


def _is_solo_read_file_group(cell: Cell, *, include_active: bool = False) -> bool:
    steps = cell.steps or []
    if len(steps) != 1:
        return False
    if str(steps[0].get("tool") or "") != "read_file":
        return False
    if include_active:
        return True
    return str(steps[0].get("status") or "") in {"success", "failed"}


def _apply_read_file_semantics(
    cell: Cell, data: dict[str, Any], step: dict[str, Any] | None = None
) -> None:
    from xsimon.ui.file_content import (
        apply_read_file_to_cell,
        format_file_label,
        observation_from_event_data,
    )

    obs = observation_from_event_data(data)
    # Enrich the step the outcome was claimed for. Re-deriving `steps[-1]` here
    # meant that when a second tool started before this one reported back, the
    # tool-name guard below simply failed and the correct step kept its bare
    # label -- the quiet half of the bug `_claim_step` fixes loudly.
    step = step if step is not None else (cell.steps[-1] if cell.steps else None)
    if step is not None:
        if str(step.get("tool") or "") == "read_file":
            step["label"] = f"read_file · {format_file_label(obs)}"
            step["summary"] = format_file_label(obs)
            step["file_content"] = obs.to_meta()
    if _is_solo_read_file_group(cell, include_active=True):
        apply_read_file_to_cell(cell, obs)


def _is_solo_grep_group(cell: Cell, *, include_active: bool = False) -> bool:
    """True when ``cell`` represents exactly one grep operation.

    Same pattern as ``_is_solo_list_files_group`` / ``_is_solo_read_file_group``.
    A multi-step group must never specialize as SEARCH_RESULTS.
    """
    steps = cell.steps or []
    if len(steps) != 1:
        return False
    if str(steps[0].get("tool") or "") != "grep":
        return False
    if include_active:
        return True
    return str(steps[0].get("status") or "") in {"success", "failed"}


def _apply_grep_semantics(
    cell: Cell, data: dict[str, Any], step: dict[str, Any] | None = None
) -> None:
    """Enrich the current grep step, and — only when this cell is a
    solo grep operation — the whole cell (title/status/summary/meta).

    Follows the same pattern as ``_apply_list_files_semantics`` and
    ``_apply_read_file_semantics``.
    """
    from xsimon.ui.grep_results import (
        apply_grep_to_cell,
        format_count_label,
        observation_from_event_data,
    )

    obs = observation_from_event_data(data)
    # Enrich the step the outcome was claimed for. Re-deriving `steps[-1]` here
    # meant that when a second tool started before this one reported back, the
    # tool-name guard below simply failed and the correct step kept its bare
    # label -- the quiet half of the bug `_claim_step` fixes loudly.
    step = step if step is not None else (cell.steps[-1] if cell.steps else None)
    if obs is None:
        # Event data lacks authoritative grep matches — enrich step with
        # a minimal fallback label rather than fabricating a zero-match
        # result.  This can happen in tests that fire raw events without
        # going through agent.py enrichment; in production the event data
        # always comes from enrich_grep_event with well-formed matches.
        if step is not None and str(step.get("tool") or "") == "grep":
            fallback = str(data.get("summary") or "data unavailable")
            step["label"] = f"grep · {fallback}"
            step["summary"] = fallback
        return
    if step is not None:
        if str(step.get("tool") or "") == "grep":
            step["label"] = f"grep · {format_count_label(obs)}"
            step["summary"] = format_count_label(obs)
            step["grep"] = obs.to_meta()
    if _is_solo_grep_group(cell, include_active=True):
        apply_grep_to_cell(cell, obs)


def _handle_grep_failed(state: UIState, data: dict[str, Any]) -> None:
    from xsimon.ui.grep_results import (
        apply_grep_to_cell,
        observation_from_failure_data,
    )

    obs = observation_from_failure_data(data)
    if state.active_cell is None or state.active_cell.kind is not CellKind.TOOL_GROUP:
        cell = make_cell(
            CellKind.TOOL_GROUP,
            title=f"grep · {obs.pattern}" if obs.pattern else "grep",
            status=CellStatus.FAILED,
            expandable=False,
        )
        cell.steps = [
            {
                "tool": "grep",
                "label": "grep · failed",
                "status": "failed",
                "summary": obs.error,
            }
        ]
        state.active_cell = cell
    apply_grep_to_cell(state.active_cell, obs)
    if state.active_cell.steps:
        state.active_cell.steps[-1]["status"] = "failed"
        state.active_cell.steps[-1]["summary"] = obs.error
    state.active_cell.finalize(status=CellStatus.FAILED)
    state.commit_cell(state.active_cell)
    state.active_cell = None


def _handle_read_file_failed(state: UIState, data: dict[str, Any]) -> None:
    from xsimon.ui.file_content import (
        apply_read_file_to_cell,
        observation_from_failure_data,
    )

    obs = observation_from_failure_data(data)
    if state.active_cell is None or state.active_cell.kind is not CellKind.TOOL_GROUP:
        cell = make_cell(
            CellKind.TOOL_GROUP,
            title=obs.path or "file",
            status=CellStatus.FAILED,
            expandable=False,
        )
        cell.steps = [
            {
                "tool": "read_file",
                "label": "read_file · failed",
                "status": "failed",
                "summary": obs.error,
            }
        ]
        state.active_cell = cell
    apply_read_file_to_cell(state.active_cell, obs)
    if state.active_cell.steps:
        state.active_cell.steps[-1]["status"] = "failed"
        state.active_cell.steps[-1]["summary"] = obs.error
    state.active_cell.finalize(status=CellStatus.FAILED)
    state.commit_cell(state.active_cell)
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
        if len(state.active_cell.steps) > 1:
            # The group just gained a second operation — any FILE_LIST,
            # FILE_CONTENT, or SEARCH_RESULTS semantics attached while it
            # was briefly a solo operation cell are now stale (they'd
            # otherwise leak into duplicate suppression and presentation
            # inference for what is now a generic multi-tool timeline).
            # Strip them; per-step labels already carry the independent
            # grep/list_files/read_file summary.
            state.active_cell.meta.pop("file_list", None)
            state.active_cell.meta.pop("file_content", None)
            state.active_cell.meta.pop("grep", None)
        state.active_cell.bump()
    elif kind == "tool.completed":
        name = str(data.get("tool") or data.get("name") or "tool")
        summary = str(data.get("summary") or "completed")
        if state.active_cell and state.active_cell.kind is CellKind.TOOL_GROUP:
            prev = _claim_step(state.active_cell, name)
            if prev is not None:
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
            if name == "list_files":
                # Enriches the step always; only mutates the whole cell
                # (title/status/meta["file_list"]) when this is a solo
                # list_files group — see _apply_list_files_semantics.
                _apply_list_files_semantics(state.active_cell, data, prev)
            if name == "read_file":
                _apply_read_file_semantics(state.active_cell, data, prev)
            if name == "grep":
                _apply_grep_semantics(state.active_cell, data, prev)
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
            if name == "list_files":
                # A freshly-created single-step cell is always solo, so
                # this enriches the whole cell. Keep it as the active cell
                # (uncommitted) rather than auto-committing — matching the
                # tool.started -> tool.completed path above, so a following
                # assistant response can still be checked for duplicate
                # file-list prose before the cell is closed out.
                _apply_list_files_semantics(cell, data)
                state.active_cell = cell
                state.append_item(
                    ScrollItem(
                        kind=ItemKind.TOOL,
                        title=name,
                        body=summary,
                        status="success",
                        meta=dict(data),
                    )
                )
            elif name == "read_file":
                _apply_read_file_semantics(cell, data)
                state.active_cell = cell
                state.append_item(
                    ScrollItem(
                        kind=ItemKind.TOOL,
                        title=name,
                        body=summary,
                        status="success",
                        meta=dict(data),
                    )
                )
            elif name == "grep":
                _apply_grep_semantics(cell, data)
                state.active_cell = cell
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
                cell.finalize(status=CellStatus.SUCCESS)
                state.commit_cell(cell)
        state.clear_live()
    elif kind == "tool.failed":
        name = str(data.get("tool") or data.get("name") or "tool")
        summary = str(data.get("summary") or data.get("error_code") or "failed")
        if name == "list_files" and (
            state.active_cell is None
            or state.active_cell.kind is not CellKind.TOOL_GROUP
            or _is_solo_list_files_group(state.active_cell, include_active=True)
        ):
            _handle_list_files_failed(state, data)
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
            return state
        if name == "grep" and (
            state.active_cell is None
            or state.active_cell.kind is not CellKind.TOOL_GROUP
            or _is_solo_grep_group(state.active_cell, include_active=True)
        ):
            _handle_grep_failed(state, data)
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
            return state
        if name == "read_file" and (
            state.active_cell is None
            or state.active_cell.kind is not CellKind.TOOL_GROUP
            or _is_solo_read_file_group(state.active_cell, include_active=True)
        ):
            _handle_read_file_failed(state, data)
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
            return state
        if state.active_cell and state.active_cell.kind is CellKind.TOOL_GROUP:
            failed_step = _claim_step(state.active_cell, name)
            if failed_step is not None:
                failed_step["status"] = "failed"
                failed_step["summary"] = summary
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
            # Preserve completion-relevant receipt fields (path, undo_id, …)
            state.active_cell.meta = {**state.active_cell.meta, **dict(data)}
            if path:
                state.active_cell.meta["path"] = path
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
        if "denied" in kind:
            st = "denied"
            outcome = "denied"
        elif "cancel" in kind:
            st = "cancelled"
            outcome = "cancelled"
        elif "stale" in kind:
            st = "failed"
            outcome = "stale"
        else:
            st = "failed"
            outcome = "failed"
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
                body=outcome,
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
            state.active_cell.title = f"Mutation · {path}" if path else state.active_cell.title
            state.active_cell.finalize(status=cst)
            state.active_cell.summary = outcome
            state.active_cell.meta = {**state.active_cell.meta, **dict(data)}
            state.commit_cell(state.active_cell)
            state.active_cell = None
        else:
            cell = make_cell(
                CellKind.EDIT_RESULT,
                title=f"Mutation · {path}",
                summary=outcome,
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
            outcome = "completed"
        elif "denied" in kind:
            st = "denied"
            cst = CellStatus.DENIED
            outcome = "denied"
        elif "blocked" in kind:
            st = "denied"
            cst = CellStatus.DENIED
            outcome = "blocked"
        elif "cancel" in kind:
            st = "cancelled"
            cst = CellStatus.CANCELLED
            outcome = "cancelled"
        elif "timed_out" in kind:
            st = "failed"
            cst = CellStatus.FAILED
            outcome = "timed out"
        else:
            st = "failed"
            cst = CellStatus.FAILED
            outcome = "failed"
        exit_code = data.get("exit_code")
        # Human summary: prefer outcome label; include exit only for terminal run results
        if cst is CellStatus.SUCCESS and exit_code is not None:
            body = f"completed · exit {exit_code}"
        elif cst is CellStatus.FAILED and outcome == "timed out":
            body = "timed out"
        elif cst is CellStatus.FAILED and exit_code is not None:
            body = f"failed · exit {exit_code}"
        else:
            body = outcome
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
            # Merge completion fields so presentation can read exit_code/duration
            # without reverse-engineering the summary string.
            cell.meta = {**cell.meta, **dict(data)}
            if exit_code is not None:
                cell.meta["exit_code"] = exit_code
            if state.live:
                cell.stdout = state.live.stdout
                cell.stderr = state.live.stderr
            has_output = bool((cell.stdout or "").strip() or (cell.stderr or "").strip())
            cell.expandable = cell.expandable or has_output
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
            if exit_code is not None:
                cell.meta["exit_code"] = exit_code
            cell.finalize(status=cst)
            state.commit_cell(cell)
        state.clear_live()
    elif kind == "validation.completed":
        result = data.get("result", "UNKNOWN")
        detail = str(data.get("detail") or data.get("summary") or data.get("message") or "")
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
        if detail and detail != str(result):
            cell.details = detail
        cell.finalize(status=cell.status)
        state.commit_cell(cell)
    elif kind == "agent.terminated":
        state.busy = False
        reason = str(data.get("reason") or "")
        reason_n = _normalize_termination_reason(reason)
        was_awaiting = state.awaiting_confirmation
        state.awaiting_confirmation = False
        if reason_n == "CANCELLED":
            state.set_status(StatusState.IDLE)
        elif reason_n in {"MODEL_UNAVAILABLE"}:
            state.set_status(StatusState.OFFLINE)
            state.online = False
        elif reason_n in {"MODEL_ERROR", "INTERNAL_ERROR"}:
            state.set_status(StatusState.FAILED)
        else:
            state.set_status(StatusState.IDLE)
        cancelled = reason_n == "CANCELLED"
        # Route through finalize_assistant for cell types that carry
        # assistant prose and may need duplicate-content suppression
        # (Phase 3B-2: every assistant path must converge on finalize_assistant).
        if state.active_cell is not None and state.active_cell.kind in {
            CellKind.ASSISTANT_RESPONSE,
            CellKind.TOOL_GROUP,
        }:
            finalize_assistant(state, cancelled=cancelled)
        elif state.active_cell is not None:
            if cancelled:
                state.active_cell.finalize(status=CellStatus.CANCELLED)
            else:
                state.active_cell.finalize(status=CellStatus.SUCCESS)
            state.commit_cell(state.active_cell)
            state.active_cell = None
            state.clear_live()
        else:
            state.clear_live()
        # Semantic COMPLETION receipt — only for genuine successful turn-end
        # with tool/mutation/command/validation work (not pure chat).
        maybe_emit_completion_cell(
            state,
            reason=reason,
            was_awaiting_approval=was_awaiting,
        )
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
        if not cancelled:
            from xsimon.ui.file_content import normalize_assistant_after_file_content
            from xsimon.ui.file_list import normalize_assistant_after_file_list
            from xsimon.ui.grep_results import normalize_assistant_after_grep

            normalize_assistant_after_file_content(state)
            normalize_assistant_after_file_list(state)
            normalize_assistant_after_grep(state)
        if state.active_cell is None:
            state.clear_live()
            return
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


# Cell kinds that make a turn "work-backed" for COMPLETION receipts.
_COMPLETION_WORK_KINDS = frozenset(
    {
        CellKind.TOOL_GROUP,
        CellKind.EDIT_RESULT,
        CellKind.COMMAND_RUN,
        CellKind.VALIDATION_RESULT,
    }
)

# Authoritative successful terminal reason (agent TerminationReason.COMPLETED).
_COMPLETION_SUCCESS_REASONS = frozenset({"COMPLETED"})

# Explicit non-success terminal reasons — never emit COMPLETION.
_COMPLETION_BLOCKED_REASONS = frozenset(
    {
        "CANCELLED",
        "MODEL_UNAVAILABLE",
        "MODEL_ERROR",
        "INTERNAL_ERROR",
        "PENDING_CONFIRMATION",
        "MAX_ROUNDS",
        "MAX_TOOL_CALLS",
        "NO_PROGRESS",
        "CONTEXT_EXHAUSTED",
        "TIMED_OUT",
        "TIMEOUT",
        "FAILED",
        "DENIED",
        "BLOCKED",
    }
)


def _normalize_termination_reason(reason: str) -> str:
    """Normalize agent/test termination reason strings for comparison."""
    return str(reason or "").strip().upper().replace("-", "_").replace(" ", "_")


def cells_since_last_user_task(state: UIState) -> list[Cell]:
    """Committed cells after the most recent user task (current turn view)."""
    cells = list(state.committed_cells)
    last_user = -1
    for i, c in enumerate(cells):
        if c.kind is CellKind.USER_TASK:
            last_user = i
    if last_user < 0:
        return cells
    return cells[last_user + 1 :]


def should_emit_completion_cell(
    state: UIState,
    *,
    reason: str,
    was_awaiting_approval: bool = False,
) -> bool:
    """True when a successful work-backed turn should get a COMPLETION receipt.

    Uses authoritative termination reason and structural cell kinds only —
    never presentation text or rendered output.
    """
    reason_n = _normalize_termination_reason(reason)
    if reason_n in _COMPLETION_BLOCKED_REASONS:
        return False
    if reason_n not in _COMPLETION_SUCCESS_REASONS:
        return False
    if was_awaiting_approval:
        return False
    # Unfinished approval surfaces (should be rare after terminate, but honest)
    if state.active_cell is not None and state.active_cell.kind in {
        CellKind.EDIT_PREVIEW,
        CellKind.COMMAND_PREVIEW,
        CellKind.CONFIRMATION,
    }:
        return False
    if state.awaiting_confirmation:
        return False
    # No duplicate completion for the current turn
    turn = cells_since_last_user_task(state)
    if any(c.kind is CellKind.COMPLETION for c in turn):
        return False
    # Pure chat (user + assistant only) does not get a completion receipt
    if not any(c.kind in _COMPLETION_WORK_KINDS for c in turn):
        return False
    return True


def build_completion_meta_from_cells(cells: list[Cell]) -> dict[str, Any]:
    """Gather available receipt facts from structural cells — no fabrication."""
    meta: dict[str, Any] = {}
    paths: list[str] = []
    validations: list[str] = []
    commands: list[str] = []
    for c in cells:
        if c.kind is CellKind.EDIT_RESULT and c.status is CellStatus.SUCCESS:
            path = str(c.meta.get("path") or "")
            if not path and c.title.startswith("Mutation · "):
                path = c.title[len("Mutation · ") :].strip()
            if not path and c.summary and c.summary not in {"applied", "success"}:
                # title form "Edit · path" sometimes remains
                if c.title.startswith("Edit · "):
                    path = c.title[7:].strip()
            if path:
                paths.append(path)
            undo = c.meta.get("undo_id")
            if undo and "undo_id" not in meta:
                meta["undo_id"] = str(undo)
        if c.kind is CellKind.VALIDATION_RESULT:
            validations.append(str(c.summary or c.meta.get("result") or ""))
        if c.kind is CellKind.COMMAND_RUN and c.status is CellStatus.SUCCESS:
            cmd = str(c.title or c.meta.get("command") or "")
            if cmd:
                commands.append(cmd)
    if paths:
        # De-dupe preserving order
        seen: set[str] = set()
        uniq = []
        for p in paths:
            if p not in seen:
                seen.add(p)
                uniq.append(p)
        meta["changed_paths"] = uniq
        meta["files_changed"] = len(uniq)
    if validations:
        meta["validation_results"] = validations
    if commands:
        meta["commands"] = commands
    return meta


def make_completion_cell_from_turn(cells: list[Cell]) -> Cell:
    """Build a COMPLETION cell from turn work cells (semantic meta only)."""
    meta = build_completion_meta_from_cells(cells)
    n_files = meta.get("files_changed")
    if n_files:
        summary = f"{n_files} file{'s' if n_files != 1 else ''} changed"
    elif meta.get("validation_results"):
        summary = "validated"
    elif meta.get("commands"):
        summary = "commands completed"
    else:
        summary = "completed"
    body_parts: list[str] = []
    if meta.get("changed_paths"):
        body_parts.append("changed: " + ", ".join(meta["changed_paths"][:12]))
    if meta.get("validation_results"):
        body_parts.append("validation: " + ", ".join(meta["validation_results"][:6]))
    cell = make_cell(
        CellKind.COMPLETION,
        title="completion",
        summary=summary,
        body="\n".join(body_parts),
        status=CellStatus.SUCCESS,
        meta=meta,
    )
    cell.finalize(status=CellStatus.SUCCESS)
    return cell


def maybe_emit_completion_cell(
    state: UIState,
    *,
    reason: str,
    was_awaiting_approval: bool = False,
) -> Cell | None:
    """Emit at most one COMPLETION cell for a successful work-backed turn."""
    if not should_emit_completion_cell(
        state, reason=reason, was_awaiting_approval=was_awaiting_approval
    ):
        return None
    turn = cells_since_last_user_task(state)
    cell = make_completion_cell_from_turn(turn)
    state.commit_cell(cell)
    return cell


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
