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
            "description": "Workspace-relative path to an existing UTF-8 text file.",
            "minLength": 1,
        },
        "old_text": {
            "type": "string",
            "description": "Exact unique text to replace (must match once).",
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
    "Perform one exact unique-text replacement in an existing UTF-8 file. "
    "The target must already exist. Never selects among multiple matches; "
    "never fuzzy-matches. Requires user approval before any mutation. "
    "Does not overwrite whole files."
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
