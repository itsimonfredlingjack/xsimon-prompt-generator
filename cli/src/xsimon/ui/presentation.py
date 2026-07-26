"""Semantic presentation metadata for Signal Console cells (Phase 2).

Typed view models for renderer dispatch. Stored in ``cell.meta["presentation"]``
as plain dicts — never ANSI, theme tokens, or layout caches.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

from xsimon.ui.cells import Cell, CellKind, CellStatus

PRESENTATION_SCHEMA_VERSION = "sc-p1"


class PresentationKind(StrEnum):
    """Semantic presentation kind — drives renderer dispatch."""

    ASSISTANT_TEXT = "assistant_text"
    FILE_LIST = "file_list"
    FILE_CONTENT = "file_content"
    SEARCH_RESULTS = "search_results"
    CODE = "code"
    DIFF = "diff"
    COMMAND = "command"
    COMMAND_OUTPUT = "command_output"
    TOOL_STEP = "tool_step"
    APPROVAL = "approval"
    VERIFICATION = "verification"
    WARNING = "warning"
    ERROR = "error"
    # Structural kinds that share the same dispatch surface
    USER_TASK = "user_task"
    SYSTEM_NOTICE = "system_notice"


class ContentSource(StrEnum):
    """Whether content was model-generated or returned by a tool."""

    MODEL = "model"
    TOOL = "tool"
    SYSTEM = "system"


@dataclass
class CellPresentation:
    """Presentation-neutral metadata for renderer selection."""

    kind: PresentationKind
    title: str = ""
    label: str = ""
    source: ContentSource = ContentSource.TOOL
    status: str = ""
    path: str = ""
    language: str = ""
    line_start: int | None = None
    line_end: int | None = None
    command: str = ""
    exit_code: int | None = None
    duration_ms: float | None = None
    provenance: str = ""
    schema_version: str = PRESENTATION_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["kind"] = self.kind.value
        d["source"] = self.source.value
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CellPresentation | None:
        if not isinstance(data, dict):
            return None
        kind_raw = data.get("kind")
        if not kind_raw:
            return None
        try:
            kind = PresentationKind(str(kind_raw))
        except ValueError:
            return None
        source_raw = data.get("source") or ContentSource.TOOL.value
        try:
            source = ContentSource(str(source_raw))
        except ValueError:
            source = ContentSource.TOOL

        def _int_or_none(v: Any) -> int | None:
            if v is None or v == "":
                return None
            try:
                return int(v)
            except (TypeError, ValueError):
                return None

        def _float_or_none(v: Any) -> float | None:
            if v is None or v == "":
                return None
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        return cls(
            kind=kind,
            title=str(data.get("title") or ""),
            label=str(data.get("label") or ""),
            source=source,
            status=str(data.get("status") or ""),
            path=str(data.get("path") or ""),
            language=str(data.get("language") or ""),
            line_start=_int_or_none(data.get("line_start")),
            line_end=_int_or_none(data.get("line_end")),
            command=str(data.get("command") or ""),
            exit_code=_int_or_none(data.get("exit_code")),
            duration_ms=_float_or_none(data.get("duration_ms")),
            provenance=str(data.get("provenance") or ""),
            schema_version=str(data.get("schema_version") or PRESENTATION_SCHEMA_VERSION),
        )


def _looks_like_diff(text: str) -> bool:
    if not text:
        return False
    for line in text.splitlines()[:12]:
        if line.startswith(("+++", "---", "@@")):
            return True
        if line.startswith("+") or line.startswith("-"):
            return True
    return False


def _last_tool_name(cell: Cell) -> str:
    if cell.steps:
        return str(cell.steps[-1].get("tool") or "")
    return str(cell.meta.get("tool") or cell.meta.get("name") or "")


def _file_list_is_solo(cell: Cell) -> bool:
    """True when ``cell`` represents exactly one list_files operation."""
    steps = cell.steps or []
    if not steps:
        return True
    if len(steps) != 1:
        return False
    return str(steps[0].get("tool") or "") == "list_files"


def _solo_tool_cell(cell: Cell, tool_name: str) -> bool:
    """True when ``cell`` represents exactly one operation of given tool."""
    steps = cell.steps or []
    if not steps:
        return True
    if len(steps) != 1:
        return False
    return str(steps[0].get("tool") or "") == tool_name


def infer_presentation_kind(cell: Cell) -> PresentationKind:
    """Derive semantic presentation kind from structural cell fields."""
    fl_raw = cell.meta.get("file_list")
    if isinstance(fl_raw, dict) and _file_list_is_solo(cell):
        return PresentationKind.FILE_LIST

    k = cell.kind
    if k is CellKind.USER_TASK:
        return PresentationKind.USER_TASK
    if k is CellKind.ASSISTANT_RESPONSE:
        if cell.meta.get("language"):
            return PresentationKind.CODE
        return PresentationKind.ASSISTANT_TEXT
    if k is CellKind.TOOL_GROUP:
        steps = cell.steps or []
        if len(steps) == 1:
            tool = str(steps[0].get("tool") or "")
            if tool == "list_files" and cell.meta.get("file_list"):
                return PresentationKind.FILE_LIST
            if tool == "read_file" and cell.meta.get("file_content"):
                return PresentationKind.FILE_CONTENT
            if tool == "grep" and cell.meta.get("grep"):
                return PresentationKind.SEARCH_RESULTS
        return PresentationKind.TOOL_STEP
    if k in {CellKind.EDIT_PREVIEW, CellKind.EDIT_RESULT}:
        detail = cell.details or cell.body or ""
        if _looks_like_diff(detail):
            return PresentationKind.DIFF
        if k is CellKind.EDIT_PREVIEW:
            return PresentationKind.APPROVAL
        return PresentationKind.DIFF
    if k is CellKind.COMMAND_PREVIEW:
        return PresentationKind.COMMAND
    if k is CellKind.COMMAND_RUN:
        if cell.stdout or cell.stderr or cell.status is not CellStatus.ACTIVE:
            return PresentationKind.COMMAND_OUTPUT
        return PresentationKind.COMMAND
    if k is CellKind.CONFIRMATION:
        return PresentationKind.APPROVAL
    if k is CellKind.VALIDATION_RESULT:
        return PresentationKind.VERIFICATION
    if k is CellKind.ERROR:
        return PresentationKind.ERROR
    if k is CellKind.COMPLETION:
        return PresentationKind.VERIFICATION
    if k is CellKind.SYSTEM_NOTICE:
        return PresentationKind.WARNING
    return PresentationKind.ASSISTANT_TEXT


def _status_value(cell: Cell) -> str:
    return cell.status.value if isinstance(cell.status, CellStatus) else str(cell.status or "")


def _exit_code_from_cell(cell: Cell) -> int | None:
    raw = cell.meta.get("exit_code")
    if raw is None and cell.summary:
        # Legacy "exit=N" and current "… · exit N" summaries
        summary = cell.summary.strip()
        if summary.startswith("exit="):
            try:
                return int(summary.split("=", 1)[1].split()[0])
            except ValueError:
                pass
        if " exit " in f" {summary}":
            try:
                tail = summary.rsplit(" exit ", 1)[1]
                return int(tail.split()[0])
            except (ValueError, IndexError):
                pass
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def build_presentation(cell: Cell) -> CellPresentation:
    """Build presentation metadata from a cell's current semantic fields."""
    fl = cell.meta.get("file_list")
    if isinstance(fl, dict) and _file_list_is_solo(cell):
        from xsimon.ui.file_list import (
            FileListObservation,
            compact_scope,
            format_count_label,
        )

        obs = FileListObservation.from_meta(fl)
        if obs is not None:
            return CellPresentation(
                kind=PresentationKind.FILE_LIST,
                title=cell.title or "inspect workspace",
                label=format_count_label(obs),
                source=ContentSource.TOOL,
                status=_status_value(cell),
                path=compact_scope(obs.scope),
                provenance=obs.tool,
                duration_ms=obs.duration_ms,
            )

    fc = cell.meta.get("file_content")
    if isinstance(fc, dict) and _solo_tool_cell(cell, "read_file"):
        from xsimon.ui.file_content import (
            FileReadObservation,
            format_file_label,
        )

        obs = FileReadObservation.from_meta(fc)
        if obs is not None:
            return CellPresentation(
                kind=PresentationKind.FILE_CONTENT,
                title=cell.title or obs.path or "file",
                label=format_file_label(obs),
                source=ContentSource.TOOL,
                status=_status_value(cell),
                path=obs.path,
                provenance=obs.tool,
                duration_ms=obs.duration_ms,
                line_start=obs.start_line,
                line_end=obs.end_line,
            )

    gr = cell.meta.get("grep")
    if isinstance(gr, dict) and _solo_tool_cell(cell, "grep"):
        from xsimon.ui.grep_results import (
            GrepObservation,
            format_count_label,
        )

        obs = GrepObservation.from_meta(gr)
        if obs is not None:
            return CellPresentation(
                kind=PresentationKind.SEARCH_RESULTS,
                title=cell.title or f"grep · {obs.pattern}" if obs.pattern else "grep",
                label=format_count_label(obs),
                source=ContentSource.TOOL,
                status=_status_value(cell),
                path=obs.scope,
                provenance=obs.tool,
                duration_ms=obs.duration_ms,
            )

    kind = infer_presentation_kind(cell)
    tool = _last_tool_name(cell)
    path = str(
        cell.meta.get("path")
        or cell.meta.get("target")
        or cell.title
        or ""
    )
    if cell.kind in {CellKind.EDIT_PREVIEW, CellKind.EDIT_RESULT} and cell.summary:
        path = path or str(cell.summary)

    source = ContentSource.TOOL
    if cell.kind is CellKind.ASSISTANT_RESPONSE:
        source = ContentSource.MODEL
    elif cell.kind in {CellKind.SYSTEM_NOTICE, CellKind.ERROR}:
        source = ContentSource.SYSTEM
    elif cell.kind is CellKind.USER_TASK:
        source = ContentSource.MODEL

    command = ""
    argv = cell.meta.get("argv")
    if isinstance(argv, (list, tuple)):
        command = " ".join(str(x) for x in argv)
    elif cell.title and cell.kind in {CellKind.COMMAND_PREVIEW, CellKind.COMMAND_RUN}:
        command = cell.title

    label = cell.title or cell.summary or tool or kind.value.replace("_", " ")
    if kind is PresentationKind.TOOL_STEP and cell.steps:
        last = cell.steps[-1]
        label = str(last.get("label") or label)

    duration_ms = cell.meta.get("duration_ms")
    if duration_ms is None and cell.meta.get("elapsed") is not None:
        try:
            duration_ms = float(cell.meta["elapsed"]) * 1000.0
        except (TypeError, ValueError):
            duration_ms = None

    return CellPresentation(
        kind=kind,
        title=cell.title,
        label=label,
        source=source,
        status=_status_value(cell),
        path=path,
        language=str(cell.meta.get("language") or ""),
        line_start=cell.meta.get("line_start"),
        line_end=cell.meta.get("line_end"),
        command=command,
        exit_code=_exit_code_from_cell(cell),
        duration_ms=float(duration_ms) if duration_ms is not None else None,
        provenance=tool or str(cell.meta.get("provenance") or ""),
    )


def read_cell_presentation(cell: Cell) -> CellPresentation:
    """Read explicit presentation metadata or infer from cell fields."""
    raw = cell.meta.get("presentation")
    if isinstance(raw, dict):
        parsed = CellPresentation.from_dict(raw)
        if parsed is not None:
            return parsed
    return build_presentation(cell)


def stamp_cell_presentation(cell: Cell) -> None:
    """Persist inferred presentation metadata on the cell (semantic, not render state)."""
    pres = build_presentation(cell)
    cell.meta["presentation"] = pres.to_dict()


def cell_from_plain_dict(data: dict[str, Any]) -> Cell:
    """Rehydrate a cell from a plain dict (tests / future session restore)."""
    from xsimon.ui.cells import make_cell

    kind_raw = data.get("kind") or CellKind.SYSTEM_NOTICE.value
    try:
        kind = CellKind(str(kind_raw))
    except ValueError:
        kind = CellKind.SYSTEM_NOTICE
    try:
        status = CellStatus(str(data.get("status") or CellStatus.SUCCESS.value))
    except ValueError:
        status = CellStatus.SUCCESS

    cell = make_cell(
        kind,
        title=str(data.get("title") or ""),
        summary=str(data.get("summary") or ""),
        body=str(data.get("body") or ""),
        status=status,
        expandable=bool(data.get("expandable")),
        meta=dict(data.get("meta") or {}),
        semantic_refs=list(data.get("semantic_refs") or []),
    )
    cell.cell_id = str(data.get("cell_id") or cell.cell_id)
    cell.revision = int(data.get("revision") or 0)
    cell.expanded = bool(data.get("expanded"))
    cell.details = str(data.get("details") or "")
    cell.stdout = str(data.get("stdout") or "")
    cell.stderr = str(data.get("stderr") or "")
    cell.steps = list(data.get("steps") or [])
    if not cell.meta.get("presentation"):
        stamp_cell_presentation(cell)
    return cell
