"""grep — workspace content or filename search (via Workspace, no shell)."""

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
            "description": (
                "Regex (content mode) or filename substring/glob-ish regex "
                "(filename mode)."
            ),
            "minLength": 1,
        },
        "path": {
            "type": "string",
            "description": "Workspace-relative file or directory. Default: .",
        },
        "case_insensitive": {
            "type": "boolean",
            "description": "Case-insensitive match. Default false.",
        },
        "search_mode": {
            "type": "string",
            "enum": ["content", "filename"],
            "description": (
                "content = search file bodies; filename = match path names only. "
                "Default content."
            ),
        },
    },
    "required": ["pattern"],
    "additionalProperties": False,
}

DESCRIPTION = (
    "Search workspace: content (regex on file text) or filename (regex on paths). "
    "Returns relative paths and line numbers for content matches."
)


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
    mode_raw = args.get("search_mode") or "content"
    search_mode = str(mode_raw).strip().lower()
    if search_mode not in {"content", "filename"}:
        return make_error_result(
            call,
            status=ToolStatus.INVALID,
            summary="search_mode must be content or filename",
            error_code="invalid_arguments",
        )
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

    if search_mode == "filename":
        return _filename_search(call, regex, files, pattern)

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
        "search_mode": "content",
        "skipped_files": skipped_files,
    }
    summary = f"Found {len(matches)} match(es)"
    if omitted:
        summary += f" ({omitted} omitted)"
    return make_success_result(
        call,
        summary=summary,
        model_payload=payload,
        truncated=bool(payload["truncated"]),
        metadata={"count": len(matches), "omitted": omitted},
    )


def _filename_search(
    call: ToolCall,
    regex: re.Pattern[str],
    files: list[str],
    pattern: str,
) -> ToolResult:
    matches: list[dict[str, Any]] = []
    omitted = 0
    truncated = False
    chars = 2
    for rel in files:
        base = rel.rsplit("/", 1)[-1]
        if regex.search(rel) is None and regex.search(base) is None:
            continue
        entry = {"path": rel, "line": None, "text": base}
        if len(matches) >= MAX_MATCHES:
            omitted += 1
            truncated = True
            continue
        estimate = len(rel) + 16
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
        "search_mode": "filename",
        "skipped_files": 0,
    }
    summary = f"Found {len(matches)} filename match(es)"
    if omitted:
        summary += f" ({omitted} omitted)"
    return make_success_result(
        call,
        summary=summary,
        model_payload=payload,
        truncated=bool(payload["truncated"]),
        metadata={"count": len(matches), "omitted": omitted, "search_mode": "filename"},
    )


def _collect_files(workspace: Workspace, path: str | None) -> list[str]:
    if not path or path in {".", ""}:
        paths, _total, _trunc, _skipped = workspace.iter_files(max_paths=5000)
        return paths

    resolved = workspace.resolve(str(path), must_exist=True)
    if resolved.is_regular_file or resolved.is_file:
        return [resolved.relative]
    if resolved.is_dir:
        paths, _t, _tr, _sk = workspace.iter_files(
            under=resolved.relative, max_paths=5000
        )
        return paths
    return []
