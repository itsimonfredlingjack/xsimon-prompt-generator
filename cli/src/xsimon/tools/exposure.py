"""Model-facing tool exposure modes for the 8K context budget.

Backend tools remain fully registered and executable. Only the schemas
sent to the model change by mode — this reduces prompt tokens and tool
confusion without changing permission or execution semantics.
"""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Any

# Ordered for stable openai_tools output
_READ_TOOLS: tuple[str, ...] = ("grep", "list_files", "read_file")
_EDIT_TOOLS: tuple[str, ...] = (*_READ_TOOLS, "edit_file")
_WRITE_TOOLS: tuple[str, ...] = (*_EDIT_TOOLS, "write_file")
_FULL_TOOLS: tuple[str, ...] = (*_WRITE_TOOLS, "shell")


class ToolExposureMode(StrEnum):
    """Which tool schemas the model may see this turn."""

    FULL = "full"  # all six tools (default; non-breaking)
    EXPLORE = "explore"  # list_files, read_file, grep
    EDIT = "edit"  # explore + edit_file
    WRITE = "write"  # edit + write_file
    VERIFY = "verify"  # write + shell (alias of full for coding agents)
    READ_ONLY = "read_only"  # same surface as explore; name for policy clarity


VALID_TOOL_EXPOSURE_MODES: frozenset[str] = frozenset(m.value for m in ToolExposureMode)

# Mode → allowed model-facing names (sorted at expose time)
EXPOSURE_SETS: dict[ToolExposureMode, frozenset[str]] = {
    ToolExposureMode.FULL: frozenset(_FULL_TOOLS),
    ToolExposureMode.VERIFY: frozenset(_FULL_TOOLS),
    ToolExposureMode.WRITE: frozenset(_WRITE_TOOLS),
    ToolExposureMode.EDIT: frozenset(_EDIT_TOOLS),
    ToolExposureMode.EXPLORE: frozenset(_READ_TOOLS),
    ToolExposureMode.READ_ONLY: frozenset(_READ_TOOLS),
}


def normalize_exposure_mode(value: str | ToolExposureMode | None) -> ToolExposureMode:
    if value is None or value == "":
        return ToolExposureMode.FULL
    if isinstance(value, ToolExposureMode):
        return value
    key = str(value).strip().lower().replace("-", "_")
    try:
        return ToolExposureMode(key)
    except ValueError as exc:
        raise ValueError(
            f"tool_exposure must be one of {sorted(VALID_TOOL_EXPOSURE_MODES)}, got {value!r}"
        ) from exc


def exposed_tool_names(mode: str | ToolExposureMode | None) -> frozenset[str]:
    m = normalize_exposure_mode(mode)
    return EXPOSURE_SETS[m]


def filter_openai_tools(
    tools: list[dict[str, Any]],
    mode: str | ToolExposureMode | None,
) -> list[dict[str, Any]]:
    """Keep only schemas whose function.name is in the exposure set."""
    allowed = exposed_tool_names(mode)
    out: list[dict[str, Any]] = []
    for t in tools:
        if not isinstance(t, dict):
            continue
        fn = t.get("function") if isinstance(t.get("function"), dict) else {}
        name = str(fn.get("name") or t.get("name") or "")
        if name in allowed:
            out.append(t)
    return out


def estimate_tools_tokens(tools: list[dict[str, Any]]) -> int:
    """Rough token estimate for tool schemas (chars/4, minimum 1 per tool)."""
    if not tools:
        return 0
    raw = json.dumps(tools, ensure_ascii=False, separators=(",", ":"))
    return max(len(tools), (len(raw) + 3) // 4)


def exposure_footprint(tools: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare full vs filtered footprints for diagnostics/tests."""
    full_n = estimate_tools_tokens(tools)
    rows: dict[str, Any] = {"full_tokens": full_n, "full_count": len(tools), "modes": {}}
    for mode in ToolExposureMode:
        filtered = filter_openai_tools(tools, mode)
        rows["modes"][mode.value] = {
            "count": len(filtered),
            "tokens": estimate_tools_tokens(filtered),
            "names": sorted(
                str((t.get("function") or {}).get("name") or "")
                for t in filtered
                if isinstance(t, dict)
            ),
        }
    return rows


def prompt_tool_list(mode: str | ToolExposureMode | None) -> str:
    """Comma-separated tool names for the system prompt."""
    names = sorted(exposed_tool_names(mode))
    return ", ".join(names)
