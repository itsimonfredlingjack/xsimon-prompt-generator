"""Semantic file-list observations for list_files tool results (Phase 3A)."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from xsimon.ui.cells import Cell, CellKind, CellStatus, make_cell

FILE_LIST_META_KEY = "file_list"
# Visible tree lines when collapsed (large / truncated lists)
FILE_LIST_COLLAPSED_VISIBLE = 0
FILE_LIST_EXPANDED_CAP = 200


@dataclass
class FileListObservation:
    """Structured list_files result — no tree glyphs or theme data."""

    scope: str = "."
    entries: list[str] = field(default_factory=list)
    displayed_count: int = 0
    total_count: int = 0
    truncated: bool = False
    failed: bool = False
    error: str = ""
    duration_ms: float | None = None
    tool: str = "list_files"

    @property
    def is_empty(self) -> bool:
        return not self.failed and self.displayed_count == 0 and self.total_count == 0

    @property
    def needs_expand(self) -> bool:
        if self.failed or self.is_empty:
            return False
        if self.truncated:
            return True
        return len(self.entries) > 12

    def to_meta(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_meta(cls, data: dict[str, Any] | None) -> FileListObservation | None:
        if not isinstance(data, dict):
            return None
        entries = data.get("entries")
        if entries is None and isinstance(data.get("paths"), list):
            entries = data["paths"]
        if not isinstance(entries, list):
            entries = []
        return cls(
            scope=str(data.get("scope") or "."),
            entries=[str(p) for p in entries],
            displayed_count=int(data.get("displayed_count") or data.get("count") or len(entries)),
            total_count=int(data.get("total_count") or data.get("total") or len(entries)),
            truncated=bool(data.get("truncated")),
            failed=bool(data.get("failed")),
            error=str(data.get("error") or ""),
            duration_ms=(
                float(data["duration_ms"])
                if data.get("duration_ms") is not None
                else None
            ),
            tool=str(data.get("tool") or "list_files"),
        )


def compact_scope(scope: str) -> str:
    s = (scope or ".").strip() or "."
    if s in {".", ""}:
        return "~"
    return s


def observation_from_event_data(data: dict[str, Any]) -> FileListObservation:
    """Build observation from tool.completed / tool.failed event payload."""
    paths = data.get("paths")
    if paths is None and isinstance(data.get("observation"), dict):
        obs = data["observation"]
        paths = obs.get("paths")
    if not isinstance(paths, list):
        paths = []
    displayed = int(data.get("count") or data.get("displayed_count") or len(paths))
    total = int(data.get("total") or data.get("total_count") or displayed)
    truncated = bool(data.get("truncated"))
    scope = str(data.get("scope") or data.get("path") or ".")
    duration_ms = data.get("duration_ms")
    if duration_ms is None and data.get("duration") is not None:
        try:
            duration_ms = float(data["duration"]) * 1000.0
        except (TypeError, ValueError):
            duration_ms = None
    return FileListObservation(
        scope=scope,
        entries=[str(p) for p in paths],
        displayed_count=displayed,
        total_count=total,
        truncated=truncated,
        failed=False,
        duration_ms=float(duration_ms) if duration_ms is not None else None,
    )


def observation_from_failure_data(data: dict[str, Any]) -> FileListObservation:
    scope = str(data.get("scope") or data.get("path") or ".")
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
    return FileListObservation(
        scope=scope,
        failed=True,
        error=err,
        duration_ms=float(duration_ms) if duration_ms is not None else None,
    )


def observation_from_tool_content(
    content: str,
    *,
    scope: str = ".",
    duration_ms: float | None = None,
) -> FileListObservation | None:
    """Reconstruct from persisted tool-role message JSON (session resume)."""
    if not content or not content.strip():
        return None
    try:
        payload = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("ok") is False:
        return FileListObservation(
            scope=scope,
            failed=True,
            error=str(payload.get("error") or payload.get("summary") or "failed"),
            duration_ms=duration_ms,
        )
    paths = payload.get("paths")
    if not isinstance(paths, list):
        return None
    return FileListObservation(
        scope=scope,
        entries=[str(p) for p in paths],
        displayed_count=int(payload.get("count") or len(paths)),
        total_count=int(payload.get("total") or payload.get("count") or len(paths)),
        truncated=bool(payload.get("truncated")),
        duration_ms=duration_ms,
    )


def read_file_list_observation(cell: Cell) -> FileListObservation:
    raw = cell.meta.get(FILE_LIST_META_KEY)
    obs = FileListObservation.from_meta(raw if isinstance(raw, dict) else None)
    if obs is not None:
        return obs
    return FileListObservation(
        scope=str(cell.meta.get("path") or "."),
        failed=True,
        error="file list data unavailable",
    )


def apply_list_files_to_cell(cell: Cell, obs: FileListObservation) -> None:
    """Attach file-list semantics to a *solo* list_files tool-group cell.

    Only call this when the cell represents exactly one list_files
    operation (see ``_file_list_is_solo`` / ``_is_solo_list_files_group``).
    Presentation kind is derived lazily by ``build_presentation`` from
    ``meta["file_list"]`` plus the current step structure — it is never
    stamped here — so a cell that later gains additional tool steps is
    re-inferred as a generic TOOL_STEP timeline instead of staying frozen
    as FILE_LIST.
    """
    cell.meta[FILE_LIST_META_KEY] = obs.to_meta()
    cell.meta["tool"] = obs.tool
    cell.meta["path"] = obs.scope
    if obs.duration_ms is not None:
        cell.meta["duration_ms"] = obs.duration_ms
    cell.title = "inspect workspace"
    cell.expandable = obs.needs_expand or obs.truncated or len(obs.entries) > 6
    if obs.failed:
        cell.status = CellStatus.FAILED
        cell.summary = obs.error or "failed"
    elif obs.is_empty:
        cell.summary = "no files found"
        cell.status = CellStatus.SUCCESS
    else:
        cell.summary = format_count_label(obs)
        cell.status = CellStatus.SUCCESS
    # Drop any previously stamped presentation snapshot so the next read
    # re-infers from the (now current) meta/steps rather than serving a
    # stale cached kind.
    cell.meta.pop("presentation", None)
    cell.bump()


def cell_from_file_list_observation(obs: FileListObservation) -> Cell:
    cell = make_cell(
        CellKind.TOOL_GROUP,
        title="inspect workspace",
        summary=format_count_label(obs),
        status=CellStatus.FAILED if obs.failed else CellStatus.SUCCESS,
        expandable=obs.needs_expand or obs.truncated or len(obs.entries) > 6,
    )
    cell.steps = [
        {
            "tool": obs.tool,
            "label": f"list_files · {format_count_label(obs)}",
            "status": "failed" if obs.failed else "success",
            "summary": obs.error if obs.failed else format_count_label(obs),
        }
    ]
    apply_list_files_to_cell(cell, obs)
    cell.finalize(status=cell.status)
    return cell


def format_count_label(obs: FileListObservation) -> str:
    if obs.failed:
        return "failed"
    if obs.is_empty:
        return "no files found"
    shown = obs.displayed_count or len(obs.entries)
    total = obs.total_count or shown
    if obs.truncated or total > shown:
        return f"{shown:,} of {total:,} files shown"
    if shown == 1:
        return "1 file"
    return f"{shown:,} files"


def concise_summary(obs: FileListObservation) -> str:
    if obs.failed:
        return ""
    scope = compact_scope(obs.scope)
    if obs.is_empty:
        return f"No files found in {scope}."
    shown = obs.displayed_count or len(obs.entries)
    total = obs.total_count or shown
    if obs.truncated or total > shown:
        return f"Found {shown:,} of {total:,} files in {scope}."
    if shown == 1:
        return f"Found 1 file in {scope}."
    return f"Found {shown:,} files in {scope}."


_BULLET_RE = re.compile(
    r"^\s*(?:[-*+]|\d+[.)])\s+(?:`([^`]+)`|'([^']+)'|\"([^\"]+)\"|(.+?))\s*$"
)
_BACKTICK_RE = re.compile(r"`([^`]+)`")


def _basename(path: str) -> str:
    p = path.strip().strip("`").strip()
    if "/" in p:
        return p.rsplit("/", 1)[-1]
    return p


def extract_listed_names_from_prose(text: str) -> set[str]:
    """Extract file-like tokens from assistant markdown bullets / backticks."""
    names: set[str] = set()
    for line in text.splitlines():
        m = _BULLET_RE.match(line)
        if m:
            token = next(g for g in m.groups() if g)
            names.add(_basename(token))
            continue
        for bm in _BACKTICK_RE.finditer(line):
            names.add(_basename(bm.group(1)))
    return {n for n in names if n and not n.startswith("#")}


def is_duplicate_file_list_prose(body: str, obs: FileListObservation) -> bool:
    """True when assistant text mostly repeats tool file names."""
    if obs.failed or obs.is_empty:
        return False
    text = (body or "").strip()
    if not text or not obs.entries:
        return False
    if is_concise_interpretation(text, obs):
        return False
    entry_names = {_basename(p) for p in obs.entries}
    if not entry_names:
        return False
    extracted = extract_listed_names_from_prose(text)
    if not extracted:
        return False
    overlap = len(extracted & entry_names)
    if overlap == 0:
        return False
    # Duplicate when most listed names appear and prose is enumeration-heavy
    if overlap >= max(2, int(0.75 * len(entry_names))):
        return True
    if overlap >= len(extracted) - 1 and len(extracted) >= 2:
        return True
    return False


def is_concise_interpretation(body: str, obs: FileListObservation) -> bool:
    """Allow short summaries that do not enumerate paths."""
    text = (body or "").strip()
    if not text:
        return False
    if len(text) > 280:
        return False
    extracted = extract_listed_names_from_prose(text)
    if len(extracted) >= 3:
        return False
    # Typical concise patterns
    lower = text.lower()
    if "found" in lower and "file" in lower:
        return True
    if "no files" in lower or "empty" in lower:
        return True
    if len(extracted) <= 1 and len(text) < 120:
        return True
    return False


def find_recent_file_list_cell(state: Any) -> Cell | None:
    for cell in reversed(state.committed_cells):
        if cell.meta.get(FILE_LIST_META_KEY):
            return cell
    if state.active_cell and state.active_cell.meta.get(FILE_LIST_META_KEY):
        return state.active_cell
    return None


def normalize_assistant_after_file_list(state: Any) -> None:
    """Drop or shorten assistant prose that duplicates a recent file list."""
    active = state.active_cell
    if active is None or active.kind is not CellKind.ASSISTANT_RESPONSE:
        return
    if active.status is CellStatus.CANCELLED:
        return
    file_cell = find_recent_file_list_cell(state)
    if file_cell is None:
        return
    obs = read_file_list_observation(file_cell)
    body = active.body or ""
    if not is_duplicate_file_list_prose(body, obs):
        return
    replacement = concise_summary(obs)
    if replacement.strip():
        active.body = replacement
        active.bump()
    else:
        state.active_cell = None


def format_tree_lines(entries: list[str], *, unicode: bool = True) -> list[str]:
    """Render flat path list with tree prefixes (presentation only)."""
    if not entries:
        return []
    branch = "├── " if unicode else "|-- "
    last_branch = "└── " if unicode else "`-- "
    lines: list[str] = []
    for i, name in enumerate(entries):
        prefix = last_branch if i == len(entries) - 1 else branch
        lines.append(f"{prefix}{name}")
    return lines


def visible_entries(cell: Cell, obs: FileListObservation, *, expanded: bool) -> list[str]:
    entries = list(obs.entries)
    if expanded:
        return entries[:FILE_LIST_EXPANDED_CAP]
    if obs.truncated or len(entries) > 12:
        return []
    return entries[:12]


def should_show_collapsed_hint(cell: Cell, obs: FileListObservation) -> bool:
    if obs.failed or obs.is_empty:
        return False
    if cell.expanded:
        return False
    if obs.truncated:
        return True
    if len(obs.entries) > 12:
        return True
    if cell.expandable and not cell.expanded and len(obs.entries) > 6:
        return True
    return False


def enrich_list_files_event(
    model_content: str,
    *,
    scope: str = ".",
    duration: float | None = None,
    truncated: bool = False,
) -> dict[str, Any]:
    """Extra fields for tool.completed / tool.failed UI events."""
    out: dict[str, Any] = {
        "scope": scope or ".",
        "path": scope or ".",
    }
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
        out["error"] = str(payload.get("error") or payload.get("summary") or "failed")
        return out
    paths = payload.get("paths")
    if isinstance(paths, list):
        out["paths"] = [str(p) for p in paths]
        out["count"] = int(payload.get("count") or len(paths))
        out["total"] = int(payload.get("total") or out["count"])
        out["truncated"] = bool(payload.get("truncated") or truncated)
    return out


def reconstruct_file_list_cell_from_transcript(
    tool_message: dict[str, Any],
    *,
    assistant_args: dict[str, Any] | None = None,
) -> Cell | None:
    """Rebuild a FILE_LIST cell from a persisted tool-role transcript message."""
    content = tool_message.get("content")
    if not isinstance(content, str):
        return None
    scope = "."
    if assistant_args:
        scope = str(assistant_args.get("path") or ".")
    obs = observation_from_tool_content(content, scope=scope)
    if obs is None:
        return None
    return cell_from_file_list_observation(obs)
