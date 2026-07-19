"""read_file — bounded UTF-8 text file reader (via Workspace only)."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from xsimon.permissions import PermissionEngine, PermissionMode
from xsimon.protocol import ToolCall, ToolResult, ToolStatus
from xsimon.redaction import redact_content_text
from xsimon.tools.base import make_error_result, make_success_result
from xsimon.workspace import Workspace, WorkspaceError

DEFAULT_MAX_LINES = 240
MAX_FILE_BYTES = 256 * 1024
MAX_MODEL_CHARS = 8000

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": "Workspace-relative UTF-8 file path.",
            "minLength": 1,
        },
        "start_line": {
            "type": "integer",
            "description": "1-based start line. Default 1.",
            "minimum": 1,
        },
        "end_line": {
            "type": "integer",
            "description": "1-based end line inclusive. Optional.",
            "minimum": 1,
        },
    },
    "required": ["path"],
    "additionalProperties": False,
}

DESCRIPTION = (
    "Read a workspace UTF-8 text file. Optional start_line/end_line (default ~240 lines)."
)

_DENIED_CODES = {
    "OUTSIDE_WORKSPACE",
    "ABSOLUTE_PATH_NOT_ALLOWED",
    "PATH_TRAVERSAL",
    "SENSITIVE_PATH",
    "IGNORED_PATH",
    "SYMLINK_ESCAPE",
    "SYMLINK_DISABLED",
    "PERMISSION_BLOCKED",
    "UNSUPPORTED_FILE_TYPE",
}


def run(
    call: ToolCall,
    args: Mapping[str, Any],
    workspace: Workspace,
    *,
    permissions: PermissionEngine | None = None,
) -> ToolResult:
    path = str(args["path"])
    start_line = int(args.get("start_line") or 1)
    end_line = args.get("end_line")
    end_line_i = int(end_line) if end_line is not None else None

    try:
        size, resolved = workspace.stat_size(path)
    except WorkspaceError as exc:
        if permissions is not None:
            permissions.evaluate_read(
                "read_file",
                path,
                denial_code=exc.code,
            )
        return make_error_result(
            call,
            status=_status_for_code(exc.code),
            summary=exc.message,
            error_code=exc.code,
            retryable=False,
        )

    if permissions is not None:
        decision = permissions.evaluate_read(
            "read_file",
            resolved.relative,
            metadata={"start_line": start_line},
        )
        if decision.mode is PermissionMode.BLOCK:
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary=decision.safe_summary,
                error_code=decision.reason_code,
            )

    if size > MAX_FILE_BYTES:
        return make_error_result(
            call,
            status=ToolStatus.DENIED,
            summary=f"File exceeds {MAX_FILE_BYTES} bytes: {resolved.relative}",
            error_code="oversized_file",
            metadata={"size": size, "max_bytes": MAX_FILE_BYTES},
        )

    try:
        raw, resolved = workspace.read_bytes(path, max_bytes=MAX_FILE_BYTES)
    except WorkspaceError as exc:
        if permissions is not None:
            permissions.evaluate_read("read_file", path, denial_code=exc.code)
        return make_error_result(
            call,
            status=_status_for_code(exc.code),
            summary=exc.message,
            error_code=exc.code,
        )

    if b"\x00" in raw[:8192]:
        return make_error_result(
            call,
            status=ToolStatus.DENIED,
            summary=f"Binary or non-text file: {resolved.relative}",
            error_code="binary_file",
        )

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return make_error_result(
            call,
            status=ToolStatus.DENIED,
            summary=f"Invalid UTF-8: {resolved.relative}",
            error_code="invalid_utf8",
        )

    # Redact high-confidence secrets before model-visible content
    text = redact_content_text(text)

    lines = text.splitlines()
    total_lines = len(lines)
    content_hash = hashlib.sha256(raw).hexdigest()[:16]

    if end_line_i is None:
        end_line_i = min(total_lines, start_line + DEFAULT_MAX_LINES - 1)
    if end_line_i < start_line:
        return make_error_result(
            call,
            status=ToolStatus.INVALID,
            summary="end_line must be >= start_line",
            error_code="invalid_range",
        )

    start_i = max(1, start_line)
    end_i = min(total_lines, end_line_i)
    if start_i > total_lines:
        return make_error_result(
            call,
            status=ToolStatus.INVALID,
            summary=f"start_line {start_i} beyond end of file ({total_lines} lines)",
            error_code="invalid_range",
        )

    selected = lines[start_i - 1 : end_i]
    truncated = False
    if len(selected) > DEFAULT_MAX_LINES:
        selected = selected[:DEFAULT_MAX_LINES]
        end_i = start_i + len(selected) - 1
        truncated = True
    if end_line_i > end_i or (
        end_line is not None and end_line_i < total_lines and end_i < end_line_i
    ):
        if end_line_i != end_i:
            truncated = True
    if end_i < min(total_lines, end_line_i if end_line is not None else total_lines):
        truncated = True

    numbered: list[str] = []
    chars = 0
    returned_end = start_i - 1
    for offset, line in enumerate(selected):
        lineno = start_i + offset
        rendered = f"{lineno:>6}|{line}\n"
        if chars + len(rendered) > MAX_MODEL_CHARS:
            truncated = True
            break
        numbered.append(rendered.rstrip("\n"))
        chars += len(rendered)
        returned_end = lineno

    content = "\n".join(numbered)
    if returned_end < end_i:
        truncated = True
        end_i = returned_end

    payload = {
        "path": resolved.relative,
        "start_line": start_i,
        "end_line": end_i,
        "requested_start": start_line,
        "requested_end": end_line_i if end_line is not None else None,
        "total_lines": total_lines,
        "content_hash": content_hash,
        "content": content,
        "truncated": truncated,
    }
    summary = f"Read {resolved.relative} lines {start_i}-{end_i}/{total_lines}"
    if truncated:
        summary += " (truncated)"
    return make_success_result(
        call,
        summary=summary,
        model_payload=payload,
        truncated=truncated,
        metadata={
            "path": resolved.relative,
            "content_hash": content_hash,
            "total_lines": total_lines,
        },
    )


def _status_for_code(code: str) -> ToolStatus:
    if code in _DENIED_CODES or code.endswith("_PATH") or "SENSITIVE" in code:
        return ToolStatus.DENIED
    if code in {
        "NOT_FOUND",
        "NOT_REGULAR_FILE",
        "NOT_DIRECTORY",
        "NUL_BYTE",
        "EMPTY_PATH",
        "BROKEN_SYMLINK",
        "SYMLINK_LOOP",
    }:
        return ToolStatus.INVALID
    return ToolStatus.FAILED
