"""shell — structured argv command tool (coding) or host shell (operator)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from xsimon.command_policy import DEFAULT_TIMEOUT, ShellPolicyMode, max_timeout_for_policy
from xsimon.execution import ExecutionService, PreparedCommand
from xsimon.protocol import ToolCall, ToolResult
from xsimon.workspace import Workspace

# Coding-mode schema (default ToolSpec / release integrity): argv only.
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "argv": {
            "type": "array",
            "description": (
                "Argument array for one command without an OS shell. "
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
            "description": "Timeout in seconds (1–300 coding; up to 1800 operator). Default: 60.",
            "minimum": 1,
            "maximum": 1800,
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

# Coding alias (explicit)
SCHEMA_CODING: dict[str, Any] = SCHEMA

# Operator/host: optional command string; argv not strictly required (validated in run)
SCHEMA_OPERATOR: dict[str, Any] = {
    "type": "object",
    "properties": {
        "argv": {
            "type": "array",
            "description": (
                "Argument array. argv[0] may be a bare name or absolute path. "
                "Prefer bash -lc for shell syntax, or use `command`."
            ),
            "items": {"type": "string"},
            "minItems": 1,
            "maxItems": 64,
        },
        "command": {
            "type": "string",
            "description": (
                "Run via bash -lc (pipelines, redirects, multi-step host ops). "
                "Ignored when argv is also provided (argv wins)."
            ),
        },
        "cwd": {
            "type": "string",
            "description": "Workspace-relative working directory. Default: .",
        },
        "timeout_seconds": {
            "type": "integer",
            "description": "Timeout in seconds (1–1800). Default: 60.",
            "minimum": 1,
            "maximum": 1800,
        },
    },
    "additionalProperties": False,
}


def schema_for_policy(shell_policy: str | ShellPolicyMode) -> dict[str, Any]:
    if str(shell_policy) in {ShellPolicyMode.HOST.value, "host"}:
        return dict(SCHEMA_OPERATOR)
    return dict(SCHEMA_CODING)


def description_for_policy(shell_policy: str | ShellPolicyMode) -> str:
    if str(shell_policy) in {ShellPolicyMode.HOST.value, "host"}:
        return (
            "Run one host command with full machine access (operator profile). "
            "Prefer `command` for shell syntax (pipelines, redirects); "
            "or pass argv like [\"bash\", \"-lc\", \"...\"]. "
            "High-risk (sudo, mkfs, reboot, dd to /dev, rm -rf /) requires confirmation. "
            "Report exit codes from the tool receipt only."
        )
    return (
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

    host = getattr(execution, "is_host_policy", False)
    argv_raw = args.get("argv")
    command = args.get("command")

    argv: list[str] | None = None
    if isinstance(argv_raw, list) and argv_raw:
        argv = [str(a) for a in argv_raw]
    elif isinstance(command, str) and command.strip():
        if not host:
            from xsimon.protocol import ToolStatus
            from xsimon.tools.base import make_error_result

            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary="command= is only available in operator/host shell policy",
                error_code="COMMAND_STRING_NOT_ALLOWED",
            )
        # Prefer bash -lc for login PATH; fall back to sh -c if needed at resolve time
        argv = ["bash", "-lc", command.strip()]
    else:
        from xsimon.protocol import ToolStatus
        from xsimon.tools.base import make_error_result

        return make_error_result(
            call,
            status=ToolStatus.INVALID,
            summary="Provide argv (array) or command (operator string)",
            error_code="INVALID_ARGV",
        )

    cwd = str(args.get("cwd") or ".")
    timeout = args.get("timeout_seconds")
    if timeout is None:
        timeout = DEFAULT_TIMEOUT
    # Cap to policy max at prepare() as well
    max_to = max_timeout_for_policy(
        getattr(execution, "shell_policy", ShellPolicyMode.STRICT)
    )
    try:
        timeout_i = int(timeout)
    except (TypeError, ValueError):
        timeout_i = DEFAULT_TIMEOUT
    if timeout_i > max_to:
        timeout_i = max_to

    return execution.prepare(
        call,
        argv=argv,
        cwd=cwd,
        timeout_seconds=timeout_i,
    )
