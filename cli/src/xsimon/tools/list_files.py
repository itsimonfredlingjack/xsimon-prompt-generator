"""list_files — bounded repository listing (via Workspace only)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from xsimon.permissions import PermissionEngine, PermissionMode
from xsimon.protocol import ToolCall, ToolResult, ToolStatus
from xsimon.tools.base import ToolSpec, make_error_result, make_success_result
from xsimon.workspace import Workspace, WorkspaceError

MAX_PATHS = 200
MAX_MODEL_CHARS = 6000

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": "Workspace-relative directory. Default: .",
        },
        "recursive": {
            "type": "boolean",
            "description": "If false, list only this directory (no subdirs). Default true.",
        },
        "max_depth": {
            "type": "integer",
            "description": (
                "Max directory depth below path (0 = this dir only). "
                "Default: unlimited (still capped at 200 paths)."
            ),
            "minimum": 0,
            "maximum": 64,
        },
    },
    "additionalProperties": False,
}

DESCRIPTION = (
    "List workspace files under path. Optional recursive/max_depth. "
    "Returns relative paths, sorted, max 200."
)


def execute(
    args: Mapping[str, Any],
    workspace: Workspace,
    call: ToolCall,
    *,
    permissions: PermissionEngine | None = None,
) -> ToolResult:
    sub = args.get("path") or "."
    target = str(sub) if sub not in (None, "") else "."
    recursive = True if args.get("recursive") is None else bool(args.get("recursive"))
    max_depth_raw = args.get("max_depth")
    if max_depth_raw is None:
        max_depth = None  # unlimited (capped by max_paths); recursive=false → depth 0
    else:
        try:
            max_depth = int(max_depth_raw)
        except (TypeError, ValueError):
            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary="max_depth must be an integer",
                error_code="invalid_arguments",
            )

    if permissions is not None:
        decision = permissions.evaluate_read("list_files", target if target != "." else ".")
        if decision.mode is PermissionMode.BLOCK:
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary=decision.safe_summary,
                error_code=decision.reason_code,
            )

    try:
        paths, total, truncated, skipped = workspace.iter_files(
            under=target if target not in {".", ""} else ".",
            max_paths=MAX_PATHS,
            max_depth=max_depth,
            recursive=recursive,
        )
    except WorkspaceError as exc:
        if permissions is not None:
            permissions.evaluate_read("list_files", target, denial_code=exc.code)
        return make_error_result(
            call,
            status=(
                ToolStatus.DENIED
                if exc.code
                in {
                    "OUTSIDE_WORKSPACE",
                    "ABSOLUTE_PATH_NOT_ALLOWED",
                    "PATH_TRAVERSAL",
                    "SENSITIVE_PATH",
                    "IGNORED_PATH",
                    "SYMLINK_ESCAPE",
                }
                else ToolStatus.INVALID
            ),
            summary=exc.message,
            error_code=exc.code,
        )

    lines: list[str] = []
    chars = 0
    included = 0
    for p in paths:
        line = p + "\n"
        if chars + len(line) > MAX_MODEL_CHARS:
            truncated = True
            break
        lines.append(p)
        chars += len(line)
        included += 1

    if included < len(paths):
        truncated = True

    payload = {
        "paths": lines,
        "count": included,
        "total": total,
        "truncated": truncated,
        "skipped": skipped,
        "recursive": recursive,
        "max_depth": max_depth,
    }
    summary = f"Listed {included} of {total} files" + (" (truncated)" if truncated else "")
    return make_success_result(
        call,
        summary=summary,
        model_payload=payload,
        truncated=truncated,
        metadata={"total": total, "returned": included, "skipped": skipped},
    )


def build_spec() -> ToolSpec:
    def _exec(args: Mapping[str, Any], workspace: Workspace) -> ToolResult:
        raise RuntimeError("use registry.execute")

    return ToolSpec(
        name="list_files",
        description=DESCRIPTION,
        parameters=SCHEMA,
        executor=_exec,
        read_only=True,
    )


def run(
    call: ToolCall,
    args: Mapping[str, Any],
    workspace: Workspace,
    *,
    permissions: PermissionEngine | None = None,
) -> ToolResult:
    return execute(args, workspace, call, permissions=permissions)
