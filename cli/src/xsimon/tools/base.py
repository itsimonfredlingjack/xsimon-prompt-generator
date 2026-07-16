"""Tool base types and argument parsing."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from xsimon.protocol import ToolCall, ToolResult, ToolStatus
from xsimon.schema_validate import SchemaValidationError, validate_schema
from xsimon.workspace import Workspace

ToolExecutor = Callable[[Mapping[str, Any], Workspace], ToolResult]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    executor: ToolExecutor
    read_only: bool = True

    def openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*\n?(.*?)\n?```\s*$",
    re.DOTALL | re.IGNORECASE,
)


def repair_json_syntax(raw: str) -> str:
    """Apply at most the permitted deterministic syntax repairs."""
    text = raw.strip()
    m = _FENCE_RE.match(text)
    if m:
        text = m.group(1).strip()
    # trailing comma before } or ]
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    return text


def parse_tool_arguments(
    raw: str,
    schema: dict[str, Any],
    *,
    allow_repair: bool = True,
) -> tuple[dict[str, Any] | None, str | None, str]:
    """Strict JSON parse + schema validate.

    Returns (arguments, error_message, raw_used).
    Never substitutes {}.
    """
    candidates = [raw]
    if allow_repair:
        repaired = repair_json_syntax(raw)
        if repaired != raw:
            candidates.append(repaired)

    last_err = "invalid JSON"
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_err = f"JSON parse error: {exc.msg}"
            continue
        if not isinstance(parsed, dict):
            last_err = "arguments must be a JSON object"
            continue
        try:
            validate_schema(parsed, schema)
        except SchemaValidationError as exc:
            last_err = f"schema validation failed: {exc.message}"
            continue
        return parsed, None, candidate
    return None, last_err, raw


def make_error_result(
    call: ToolCall,
    *,
    status: ToolStatus,
    summary: str,
    error_code: str,
    retryable: bool = False,
    metadata: dict[str, Any] | None = None,
) -> ToolResult:
    meta = dict(metadata or {})
    meta.setdefault("raw_arguments", call.arguments_raw)
    return ToolResult(
        tool_call_id=call.id,
        name=call.name,
        status=status,
        summary=summary,
        model_content=json.dumps(
            {
                "ok": False,
                "error": summary,
                "error_code": error_code,
                "tool": call.name,
            },
            ensure_ascii=False,
        ),
        metadata=meta,
        error_code=error_code,
        retryable=retryable,
        truncated=False,
    )


def make_success_result(
    call: ToolCall,
    *,
    summary: str,
    model_payload: dict[str, Any],
    truncated: bool = False,
    metadata: dict[str, Any] | None = None,
    status: ToolStatus | None = None,
) -> ToolResult:
    st = status or (ToolStatus.TRUNCATED if truncated else ToolStatus.SUCCESS)
    payload = dict(model_payload)
    payload.setdefault("ok", True)
    if truncated:
        payload["truncated"] = True
    return ToolResult(
        tool_call_id=call.id,
        name=call.name,
        status=st,
        summary=summary,
        model_content=json.dumps(payload, ensure_ascii=False),
        metadata=dict(metadata or {}),
        error_code=None,
        retryable=False,
        truncated=truncated,
    )
