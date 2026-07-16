"""Typed protocol structures for Phase 2 agent turns."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ToolStatus(StrEnum):
    SUCCESS = "success"
    INVALID = "invalid"
    FAILED = "failed"
    DENIED = "denied"
    CANCELLED = "cancelled"
    TRUNCATED = "truncated"
    PARTIAL = "partial"
    STALE = "stale"


class TerminationReason(StrEnum):
    COMPLETED = "COMPLETED"
    MAX_ROUNDS = "MAX_ROUNDS"
    MAX_TOOL_CALLS = "MAX_TOOL_CALLS"
    NO_PROGRESS = "NO_PROGRESS"
    CANCELLED = "CANCELLED"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    MODEL_ERROR = "MODEL_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
    CONTEXT_EXHAUSTED = "CONTEXT_EXHAUSTED"


class ToolMode(StrEnum):
    NATIVE = "native"
    FALLBACK = "fallback"
    NATIVE_WITH_FALLBACK = "native_with_fallback"


class ToolCallSource(StrEnum):
    NATIVE = "native"
    FALLBACK = "fallback"


@dataclass(frozen=True, slots=True)
class ToolCall:
    """A single tool invocation requested by the model."""

    id: str
    name: str
    arguments_raw: str
    arguments: dict[str, Any] | None = None
    source: ToolCallSource = ToolCallSource.NATIVE
    index: int = 0


@dataclass(frozen=True, slots=True)
class ToolResult:
    """Structured outcome of a tool execution or validation failure."""

    tool_call_id: str
    name: str
    status: ToolStatus
    summary: str
    model_content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    retryable: bool = False
    truncated: bool = False

    def to_message_content(self) -> str:
        """Content string for the OpenAI-compatible tool role message."""
        return self.model_content


@dataclass(frozen=True, slots=True)
class ModelResponse:
    """Normalized assistant response after streaming."""

    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: str | None = None
    model: str | None = None
    usage: dict[str, int | None] | None = None
    elapsed_seconds: float | None = None
    raw_assistant_message: dict[str, Any] | None = None

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)


@dataclass(frozen=True, slots=True)
class AgentTermination:
    reason: TerminationReason
    message: str
    rounds: int = 0
    tool_calls_executed: int = 0
    final_text: str = ""


# ActionEvent lives in xsimon.events (extended for Phase 3 JSONL / sequence).
# Re-export for backward compatibility with earlier imports.
from xsimon.events import ActionEvent as ActionEvent  # noqa: E402
