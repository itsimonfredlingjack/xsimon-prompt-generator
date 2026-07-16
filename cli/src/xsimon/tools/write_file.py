"""write_file — create a new UTF-8 text file only (prepare; apply via MutationService)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from xsimon.editing import MutationService, PreparedMutation
from xsimon.protocol import ToolCall, ToolResult
from xsimon.workspace import Workspace

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": "Workspace-relative path for a new file (must not exist).",
            "minLength": 1,
        },
        "content": {
            "type": "string",
            "description": "Complete new file content (UTF-8 text).",
        },
    },
    "required": ["path", "content"],
    "additionalProperties": False,
}

DESCRIPTION = (
    "Create a new UTF-8 text file only. Never overwrites an existing path. "
    "Parent directories must already exist. Requires user approval before creation."
)


def run(
    call: ToolCall,
    args: Mapping[str, Any],
    workspace: Workspace,
    *,
    mutations: MutationService | None = None,
) -> ToolResult | PreparedMutation:
    if mutations is None:
        mutations = MutationService(workspace)
    return mutations.prepare_write(
        call,
        path=str(args["path"]),
        content=str(args["content"]),
    )
