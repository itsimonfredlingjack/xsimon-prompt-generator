"""Presentation cell model for the xsimon Signal Console (Phase 9).

Cells are presentation-state only. They may reference semantic event/receipt
IDs but never store ANSI, FormattedText, or model authority.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class CellKind(StrEnum):
    USER_TASK = "user_task"
    ASSISTANT_RESPONSE = "assistant_response"
    TOOL_GROUP = "tool_group"
    EDIT_PREVIEW = "edit_preview"
    EDIT_RESULT = "edit_result"
    COMMAND_PREVIEW = "command_preview"
    COMMAND_RUN = "command_run"
    CONFIRMATION = "confirmation"
    VALIDATION_RESULT = "validation_result"
    ERROR = "error"
    COMPLETION = "completion"
    SYSTEM_NOTICE = "system_notice"


class CellStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    SUCCESS = "success"
    FAILED = "failed"
    DENIED = "denied"
    CANCELLED = "cancelled"
    STALE = "stale"
    IDLE = "idle"


RENDERER_VERSION = "sc-1"


def new_cell_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class Cell:
    """Presentation-neutral cell view model (not semantic authority)."""

    cell_id: str
    kind: CellKind
    revision: int = 0
    status: CellStatus = CellStatus.ACTIVE
    created_at: float = field(default_factory=time.time)
    completed_at: float | None = None
    title: str = ""
    summary: str = ""
    details: str = ""
    expandable: bool = False
    expanded: bool = False
    semantic_refs: list[str] = field(default_factory=list)
    # Structured presentation data (plain Python only — no ANSI/FormattedText)
    steps: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""
    body: str = ""  # assistant / user text

    def bump(self) -> None:
        self.revision += 1

    def finalize(
        self,
        *,
        status: CellStatus = CellStatus.SUCCESS,
        completed_at: float | None = None,
    ) -> None:
        self.status = status
        self.completed_at = completed_at if completed_at is not None else time.time()
        self.bump()

    def is_active(self) -> bool:
        return self.status is CellStatus.ACTIVE or self.status is CellStatus.PENDING

    def to_plain_dict(self) -> dict[str, Any]:
        """Serialize for tests/diagnostics — never for session persistence."""
        return {
            "cell_id": self.cell_id,
            "kind": self.kind.value,
            "revision": self.revision,
            "status": self.status.value,
            "title": self.title,
            "summary": self.summary,
            "details": self.details,
            "expandable": self.expandable,
            "expanded": self.expanded,
            "semantic_refs": list(self.semantic_refs),
            "steps": list(self.steps),
            "meta": dict(self.meta),
            "body": self.body,
            "stdout": self.stdout,
            "stderr": self.stderr,
        }


def make_cell(
    kind: CellKind,
    *,
    title: str = "",
    summary: str = "",
    body: str = "",
    status: CellStatus = CellStatus.ACTIVE,
    expandable: bool = False,
    meta: dict[str, Any] | None = None,
    semantic_refs: list[str] | None = None,
) -> Cell:
    return Cell(
        cell_id=new_cell_id(),
        kind=kind,
        title=title,
        summary=summary,
        body=body,
        status=status,
        expandable=expandable,
        meta=dict(meta or {}),
        semantic_refs=list(semantic_refs or []),
    )
