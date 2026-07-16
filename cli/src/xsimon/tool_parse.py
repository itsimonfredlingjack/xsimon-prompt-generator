"""Shared helpers for building ToolCall objects from native stream fragments."""

from __future__ import annotations

import json
from typing import Any

from xsimon.protocol import ToolCall, ToolCallSource


def tool_calls_from_native_fragments(
    fragments: dict[int, dict[str, Any]],
) -> list[ToolCall]:
    """Convert accumulated stream fragments (by index) into ToolCall list."""
    calls: list[ToolCall] = []
    for index in sorted(fragments):
        frag = fragments[index]
        name = str(frag.get("name") or "")
        args_raw = str(frag.get("arguments") or "")
        call_id = str(frag.get("id") or f"call_{index}")
        parsed: dict[str, Any] | None = None
        if args_raw:
            try:
                value = json.loads(args_raw)
                if isinstance(value, dict):
                    parsed = value
            except json.JSONDecodeError:
                parsed = None
        calls.append(
            ToolCall(
                id=call_id,
                name=name,
                arguments_raw=args_raw,
                arguments=parsed,
                source=ToolCallSource.NATIVE,
                index=index,
            )
        )
    return calls


def call_signature(name: str, arguments: dict[str, Any] | None, raw: str) -> str:
    """Canonical signature for identical-failure tracking."""
    if arguments is not None:
        try:
            canon = json.dumps(arguments, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            canon = raw
    else:
        canon = raw
    return f"{name}:{canon}"
