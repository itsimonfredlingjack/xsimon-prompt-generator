"""Structured read-file observations for read_file tool results (Phase 3B-1)."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import Any

from xsimon.ui.cells import Cell, CellKind, CellStatus, make_cell

FILE_CONTENT_META_KEY = "file_content"
FILE_CONTENT_EXPANDED_CAP = 200

_LINE_NUMBER_RE = re.compile(r"^\s*\d+\|")


@dataclass
class FileReadObservation:
    tool: str = "read_file"
    path: str = ""
    display_path: str = ""
    requested_start: int | None = None
    requested_end: int | None = None
    start_line: int = 1
    end_line: int = 0
    total_lines: int = 0
    returned_lines: int = 0
    content: str = ""
    content_hash: str = ""
    truncated: bool = False
    failed: bool = False
    error: str = ""
    binary: bool = False
    duration_ms: float | None = None

    @property
    def is_empty(self) -> bool:
        return not self.failed and self.total_lines == 0

    @property
    def needs_expand(self) -> bool:
        if self.failed or self.is_empty:
            return False
        if self.truncated:
            return True
        return self.returned_lines > 60

    def to_meta(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_meta(cls, data: dict[str, Any] | None) -> FileReadObservation | None:
        if not isinstance(data, dict):
            return None
        return cls(
            tool=str(data.get("tool") or "read_file"),
            path=str(data.get("path") or ""),
            display_path=str(data.get("display_path") or data.get("path") or ""),
            requested_start=data.get("requested_start"),
            requested_end=data.get("requested_end"),
            start_line=int(data.get("start_line") or 1),
            end_line=int(data.get("end_line") or 0),
            total_lines=int(data.get("total_lines") or 0),
            returned_lines=int(data.get("returned_lines") or 0),
            content=str(data.get("content") or ""),
            content_hash=str(data.get("content_hash") or ""),
            truncated=bool(data.get("truncated")),
            failed=bool(data.get("failed")),
            error=str(data.get("error") or ""),
            binary=bool(data.get("binary")),
            duration_ms=(
                float(data["duration_ms"])
                if data.get("duration_ms") is not None
                else None
            ),
        )


def _strip_line_numbers(text: str) -> str:
    lines = text.splitlines()
    if not lines:
        return text
    if _LINE_NUMBER_RE.match(lines[0]):
        stripped = [_LINE_NUMBER_RE.sub("", line) for line in lines]
        return "\n".join(stripped)
    return text


def observation_from_event_data(data: dict[str, Any]) -> FileReadObservation:
    path = str(data.get("path") or "")
    content = str(data.get("content") or "")
    raw_content = _strip_line_numbers(content)
    start_line = int(data.get("start_line") or data.get("line_start") or 1)
    end_line = int(data.get("end_line") or data.get("line_end") or 0)
    total_lines = int(data.get("total_lines") or 0)
    returned_lines = int(
        data.get("returned_lines")
        or (len(raw_content.splitlines()) if raw_content else 0)
    )
    truncated = bool(data.get("truncated"))
    content_hash = str(data.get("content_hash") or "")
    duration_ms = data.get("duration_ms")
    if duration_ms is None and data.get("duration") is not None:
        try:
            duration_ms = float(data["duration"]) * 1000.0
        except (TypeError, ValueError):
            duration_ms = None
    return FileReadObservation(
        tool="read_file",
        path=path,
        display_path=path,
        start_line=start_line,
        end_line=end_line,
        total_lines=total_lines,
        returned_lines=returned_lines,
        content=raw_content,
        content_hash=content_hash,
        truncated=truncated,
        failed=False,
        duration_ms=float(duration_ms) if duration_ms is not None else None,
    )


def observation_from_failure_data(data: dict[str, Any]) -> FileReadObservation:
    path = str(data.get("path") or data.get("scope") or "")
    err = str(
        data.get("summary")
        or data.get("error")
        or data.get("error_code")
        or "failed"
    )
    duration_ms = data.get("duration_ms")
    if duration_ms is None and data.get("duration") is not None:
        try:
            duration_ms = float(data["duration"]) * 1000.0
        except (TypeError, ValueError):
            duration_ms = None
    is_binary = "binary" in err.lower()
    return FileReadObservation(
        tool="read_file",
        path=path,
        display_path=path,
        failed=True,
        error=err,
        binary=is_binary,
        duration_ms=float(duration_ms) if duration_ms is not None else None,
    )


def observation_from_tool_content(
    content: str,
    *,
    path: str = "",
) -> FileReadObservation | None:
    if not content or not content.strip():
        return None
    try:
        payload = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("ok") is False:
        err = str(
            payload.get("summary")
            or payload.get("error")
            or payload.get("error_code")
            or "failed"
        )
        is_binary = "binary" in err.lower()
        return FileReadObservation(
            tool="read_file",
            path=str(payload.get("path") or path),
            display_path=str(payload.get("path") or path),
            failed=True,
            error=err,
            binary=is_binary,
        )
    raw = str(payload.get("content") or "")
    raw_content = _strip_line_numbers(raw)
    p = str(payload.get("path") or path)
    start = int(payload.get("start_line") or 1)
    end = int(payload.get("end_line") or 0)
    total = int(payload.get("total_lines") or 0)
    truncated = bool(payload.get("truncated"))
    content_hash = str(payload.get("content_hash") or "")
    returned = len(raw_content.splitlines()) if raw_content else 0
    return FileReadObservation(
        tool="read_file",
        path=p,
        display_path=p,
        requested_start=payload.get("requested_start"),
        requested_end=payload.get("requested_end"),
        start_line=start,
        end_line=end,
        total_lines=total,
        returned_lines=returned,
        content=raw_content,
        content_hash=content_hash,
        truncated=truncated,
    )


def read_file_content_observation(cell: Cell) -> FileReadObservation:
    raw = cell.meta.get(FILE_CONTENT_META_KEY)
    obs = FileReadObservation.from_meta(raw if isinstance(raw, dict) else None)
    if obs is not None:
        return obs
    return FileReadObservation(
        path=str(cell.meta.get("path") or ""),
        failed=True,
        error="file content data unavailable",
    )


def apply_read_file_to_cell(cell: Cell, obs: FileReadObservation) -> None:
    cell.meta[FILE_CONTENT_META_KEY] = obs.to_meta()
    cell.meta["tool"] = obs.tool
    cell.meta["path"] = obs.path
    cell.meta["line_start"] = obs.start_line
    cell.meta["line_end"] = obs.end_line
    if obs.duration_ms is not None:
        cell.meta["duration_ms"] = obs.duration_ms
    cell.title = obs.path or "file"
    cell.expandable = obs.needs_expand or obs.truncated or obs.returned_lines > 6
    if obs.failed:
        cell.status = CellStatus.FAILED
        cell.summary = obs.error or "failed"
    elif obs.is_empty:
        cell.summary = "empty file"
        cell.status = CellStatus.SUCCESS
    else:
        cell.summary = format_file_label(obs)
        cell.status = CellStatus.SUCCESS
    cell.meta.pop("presentation", None)
    cell.bump()


def cell_from_file_read_observation(obs: FileReadObservation) -> Cell:
    cell = make_cell(
        CellKind.TOOL_GROUP,
        title=obs.path or "file",
        summary=format_file_label(obs),
        status=CellStatus.FAILED if obs.failed else CellStatus.SUCCESS,
        expandable=obs.needs_expand or obs.truncated or obs.returned_lines > 6,
    )
    cell.steps = [
        {
            "tool": obs.tool,
            "label": f"read_file · {format_file_label(obs)}",
            "status": "failed" if obs.failed else "success",
            "summary": obs.error if obs.failed else format_file_label(obs),
        }
    ]
    apply_read_file_to_cell(cell, obs)
    cell.finalize(status=cell.status)
    return cell


def format_file_label(obs: FileReadObservation) -> str:
    if obs.failed:
        return "failed"
    if obs.is_empty:
        return "empty file"
    base = f"lines {obs.start_line}-{obs.end_line}/{obs.total_lines}"
    if obs.truncated:
        base += " (truncated)"
    return base


def enrich_read_file_event(
    model_content: str,
    *,
    duration: float | None = None,
    truncated: bool = False,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if duration is not None:
        out["duration"] = duration
        out["duration_ms"] = duration * 1000.0
    try:
        payload = json.loads(model_content)
    except (json.JSONDecodeError, TypeError):
        return out
    if not isinstance(payload, dict):
        return out
    if payload.get("ok") is False:
        out["error"] = str(
            payload.get("summary")
            or payload.get("error")
            or payload.get("error_code")
            or "failed"
        )
        return out
    out["path"] = str(payload.get("path") or "")
    out["start_line"] = int(payload.get("start_line") or 1)
    out["end_line"] = int(payload.get("end_line") or 0)
    out["total_lines"] = int(payload.get("total_lines") or 0)
    out["content_hash"] = str(payload.get("content_hash") or "")
    out["content"] = str(payload.get("content") or "")
    out["truncated"] = bool(payload.get("truncated") or truncated)
    return out


def concise_file_summary(obs: FileReadObservation) -> str:
    if obs.failed:
        return ""
    if obs.is_empty:
        return f"File {obs.path} is empty."
    return f"File {obs.path} contains {obs.total_lines} lines (showing {obs.returned_lines})."


def is_duplicate_file_content_prose(body: str, obs: FileReadObservation) -> bool:
    if obs.failed or obs.is_empty or not obs.content:
        return False
    text = (body or "").strip()
    if not text:
        return False
    content_lines = obs.content.splitlines()
    if len(content_lines) < 5:
        return False

    overlap = 0
    nontrivial = 0
    for cl in content_lines:
        stripped = cl.strip()
        if stripped:
            nontrivial += 1
            if stripped in text:
                overlap += 1

    if nontrivial < 5:
        return False
    return overlap / nontrivial > 0.80


def find_recent_file_content_cell(state: Any) -> Cell | None:
    for cell in reversed(state.committed_cells):
        if cell.meta.get(FILE_CONTENT_META_KEY):
            return cell
    if state.active_cell and state.active_cell.meta.get(FILE_CONTENT_META_KEY):
        return state.active_cell
    return None


def normalize_assistant_after_file_content(state: Any) -> None:
    active = state.active_cell
    if active is None or active.kind is not CellKind.ASSISTANT_RESPONSE:
        return
    if active.status is CellStatus.CANCELLED:
        return
    file_cell = find_recent_file_content_cell(state)
    if file_cell is None:
        return
    obs = read_file_content_observation(file_cell)
    body = active.body or ""
    if not is_duplicate_file_content_prose(body, obs):
        return
    replacement = concise_file_summary(obs)
    if replacement.strip():
        active.body = replacement
        active.bump()
    else:
        state.active_cell = None


def format_file_lines(
    lines: list[str],
    *,
    start_line: int = 1,
    unicode: bool = True,
) -> list[str]:
    """Numbered file body rows (presentation only)."""
    rail = "│" if unicode else "|"
    if not lines:
        return []
    end_line = start_line + len(lines) - 1
    width = max(1, len(str(end_line)))
    result: list[str] = []
    for i, line in enumerate(lines):
        ln = start_line + i
        result.append(f"{ln:>{width}} {rail} {line}")
    return result
