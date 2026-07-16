"""grep — pure-Python workspace text search via Workspace (no subprocess)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from xsimon.permissions import PermissionEngine, PermissionMode
from xsimon.protocol import ToolCall, ToolResult, ToolStatus
from xsimon.redaction import redact_content_text
from xsimon.tools.base import make_error_result, make_success_result
from xsimon.workspace import Workspace, WorkspaceError

MAX_MATCHES = 80
MAX_MODEL_CHARS = 8000
MAX_FILE_BYTES = 256 * 1024

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "pattern": {
            "type": "string",
            "description": "Regular expression pattern to search for.",
            "minLength": 1,
        },
        "path": {
            "type": "string",
            "description": "Optional workspace-relative file or directory to search under.",
        },
        "case_insensitive": {
            "type": "boolean",
            "description": "If true, match without regard to case. Default false.",
        },
    },
    "required": ["pattern"],
    "additionalProperties": False,
}


def run(
    call: ToolCall,
    args: Mapping[str, Any],
    workspace: Workspace,
    *,
    permissions: PermissionEngine | None = None,
) -> ToolResult:
    pattern = str(args["pattern"])
    path = args.get("path")
    case_insensitive = bool(args.get("case_insensitive") or False)
    target = str(path) if isinstance(path, str) and path else "."

    flags = re.MULTILINE
    if case_insensitive:
        flags |= re.IGNORECASE
    try:
        regex = re.compile(pattern, flags)
    except re.error as exc:
        return make_error_result(
            call,
            status=ToolStatus.INVALID,
            summary=f"Invalid search pattern: {exc}",
            error_code="invalid_pattern",
            retryable=False,
        )

    if permissions is not None:
        decision = permissions.evaluate_read("grep", target)
        if decision.mode is PermissionMode.BLOCK:
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary=decision.safe_summary,
                error_code=decision.reason_code,
            )

    try:
        files = _collect_files(workspace, path if isinstance(path, str) else None)
    except WorkspaceError as exc:
        if permissions is not None:
            permissions.evaluate_read("grep", target, denial_code=exc.code)
        status = (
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
        )
        return make_error_result(
            call,
            status=status,
            summary=exc.message,
            error_code=exc.code,
        )

    matches: list[dict[str, Any]] = []
    omitted = 0
    truncated = False
    chars = 2
    skipped_files = 0

    for rel in files:
        try:
            size, _resolved = workspace.stat_size(rel)
            if size > MAX_FILE_BYTES:
                skipped_files += 1
                continue
            raw, _r = workspace.read_bytes(rel)
        except WorkspaceError:
            skipped_files += 1
            continue
        if b"\x00" in raw[:8192]:
            skipped_files += 1
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            skipped_files += 1
            continue

        text = redact_content_text(text)

        for lineno, line in enumerate(text.splitlines(), start=1):
            if regex.search(line) is None:
                continue
            entry = {
                "path": rel,
                "line": lineno,
                "text": line[:400],
            }
            if len(matches) >= MAX_MATCHES:
                omitted += 1
                truncated = True
                continue
            estimate = len(rel) + len(line) + 32
            if chars + estimate > MAX_MODEL_CHARS:
                omitted += 1
                truncated = True
                continue
            matches.append(entry)
            chars += estimate

    payload = {
        "matches": matches,
        "count": len(matches),
        "omitted": omitted,
        "truncated": truncated or omitted > 0,
        "pattern": pattern,
        "skipped_files": skipped_files,
    }
    summary = f"Found {len(matches)} match(es)"
    if omitted:
        summary += f" ({omitted} omitted)"
    return make_success_result(
        call,
        summary=summary,
        model_payload=payload,
        truncated=bool(truncated or omitted > 0),
        metadata={
            "match_count": len(matches),
            "omitted": omitted,
            "skipped_files": skipped_files,
        },
    )


def _collect_files(workspace: Workspace, path: str | None) -> list[str]:
    if not path or path in {".", ""}:
        paths, _total, _trunc, _skipped = workspace.iter_files(max_paths=5000)
        return paths

    resolved = workspace.resolve(str(path), must_exist=True)
    if resolved.is_regular_file or resolved.is_file:
        return [resolved.relative]
    if resolved.is_dir:
        paths, _t, _tr, _sk = workspace.iter_files(under=resolved.relative, max_paths=5000)
        return paths
    return []
