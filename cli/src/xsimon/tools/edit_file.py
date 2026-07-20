"""edit_file — exact unique-anchor edit (prepare only; apply via MutationService)."""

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
            "description": "Existing workspace-relative UTF-8 file.",
            "minLength": 1,
        },
        "old_text": {
            "type": "string",
            "description": "Exact unique substring to replace (must match once).",
            "minLength": 1,
        },
        "new_text": {
            "type": "string",
            "description": "Replacement text.",
        },
    },
    "required": ["path", "old_text", "new_text"],
    "additionalProperties": False,
}

DESCRIPTION = (
    "Replace one exact unique substring in an existing file. "
    "Fails if zero or multiple matches. Prefer over whole-file rewrites."
)


def run(
    call: ToolCall,
    args: Mapping[str, Any],
    workspace: Workspace,
    *,
    mutations: MutationService | None = None,
) -> ToolResult | PreparedMutation:
    """Prepare an edit. Returns PreparedMutation on success or ToolResult on failure."""
    if mutations is None:
        mutations = MutationService(workspace)
    return mutations.prepare_edit(
        call,
        path=str(args["path"]),
        old_text=str(args["old_text"]),
        new_text=str(args["new_text"]),
    )
