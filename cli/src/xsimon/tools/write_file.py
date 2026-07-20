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
            "description": "New workspace-relative path (must not exist).",
            "minLength": 1,
        },
        "content": {
            "type": "string",
            "description": "Full UTF-8 file content.",
        },
    },
    "required": ["path", "content"],
    "additionalProperties": False,
}

DESCRIPTION = (
    "Create a new UTF-8 file only (never overwrite). Parents must exist."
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
