"""Rigid fallback <tool_call> protocol parser."""

from __future__ import annotations

import json
import re

from xsimon.protocol import ToolCall, ToolCallSource

_TOOL_CALL_BLOCK = re.compile(
    r"<tool_call>\s*(\{.*?\})\s*</tool_call>",
    re.DOTALL,
)


def extract_fallback_tool_calls(text: str) -> tuple[list[ToolCall], str | None]:
    """Parse rigid fallback blocks from assistant text.

    Returns (calls, error_code).
    - Exactly one block expected for a valid fallback call.
    - Ordinary prose mentioning tool_call-like text without the tags does nothing.
    - Ordinary Markdown code fences are not parsed as tool calls.
    """
    if not text:
        return [], None

    matches = list(_TOOL_CALL_BLOCK.finditer(text))
    if not matches:
        return [], None
    if len(matches) > 1:
        return [], "MULTIPLE_TOOL_CALLS_UNSUPPORTED"

    raw_json = matches[0].group(1).strip()
    try:
        obj = json.loads(raw_json)
    except json.JSONDecodeError:
        return [
            ToolCall(
                id="fallback_0",
                name="",
                arguments_raw=raw_json,
                arguments=None,
                source=ToolCallSource.FALLBACK,
            )
        ], "invalid_json"

    if not isinstance(obj, dict):
        return [], "invalid_json"
    if "name" not in obj:
        return [], "missing_name"

    name = obj.get("name")
    if not isinstance(name, str) or not name:
        return [], "missing_name"

    arguments = obj.get("arguments", {})
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        # Keep raw for schema/parse path
        args_raw = json.dumps(arguments)
    else:
        args_raw = json.dumps(arguments, ensure_ascii=False)

    call = ToolCall(
        id="fallback_0",
        name=name,
        arguments_raw=args_raw,
        arguments=arguments if isinstance(arguments, dict) else None,
        source=ToolCallSource.FALLBACK,
    )
    return [call], None


def strip_fallback_blocks(text: str) -> str:
    """Remove tool_call blocks from visible assistant text."""
    return _TOOL_CALL_BLOCK.sub("", text).strip()
