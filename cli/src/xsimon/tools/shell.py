"""shell — structured argv command tool (not an OS shell)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from xsimon.command_policy import DEFAULT_TIMEOUT
from xsimon.execution import ExecutionService, PreparedCommand
from xsimon.protocol import ToolCall, ToolResult
from xsimon.workspace import Workspace

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "argv": {
            "type": "array",
            "description": (
                "Argument array for one bounded command without a shell. "
                "argv[0] is a bare executable name (no path separators)."
            ),
            "items": {"type": "string"},
            "minItems": 1,
            "maxItems": 64,
        },
        "cwd": {
            "type": "string",
            "description": "Workspace-relative working directory. Default: .",
        },
        "timeout_seconds": {
            "type": "integer",
            "description": "Timeout in seconds (1–300). Default: 60.",
            "minimum": 1,
            "maximum": 300,
        },
    },
    "required": ["argv"],
    "additionalProperties": False,
}

DESCRIPTION = (
    "Run one bounded command as an argument array without invoking a shell. "
    "Intended for focused validation (pytest, ruff, compileall) or read-only "
    "Git inspection. Exact user approval is normally required. "
    "Shell syntax (pipelines, redirection, expansion) is unsupported. "
    "Package installation, network access, privilege escalation, Docker, "
    "and destructive Git commands are blocked."
)


def run(
    call: ToolCall,
    args: Mapping[str, Any],
    workspace: Workspace,
    *,
    execution: ExecutionService | None = None,
) -> ToolResult | PreparedCommand:
    if execution is None:
        execution = ExecutionService(workspace)
    argv = args.get("argv")
    if not isinstance(argv, list):
        from xsimon.protocol import ToolStatus
        from xsimon.tools.base import make_error_result

        return make_error_result(
            call,
            status=ToolStatus.INVALID,
            summary="argv must be an array of strings",
            error_code="INVALID_ARGV",
        )
    cwd = str(args.get("cwd") or ".")
    timeout = args.get("timeout_seconds")
    if timeout is None:
        timeout = DEFAULT_TIMEOUT
    return execution.prepare(
        call,
        argv=[str(a) for a in argv],
        cwd=cwd,
        timeout_seconds=int(timeout),
    )
