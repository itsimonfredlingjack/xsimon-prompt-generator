"""Authoritative registry for model-visible tools."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from xsimon.editing import MutationService, PreparedMutation
from xsimon.execution import ExecutionService, PreparedCommand
from xsimon.permissions import PermissionEngine
from xsimon.protocol import ToolCall, ToolResult, ToolStatus
from xsimon.tools import edit_file as edit_file_mod
from xsimon.tools import grep as grep_mod
from xsimon.tools import list_files as list_files_mod
from xsimon.tools import read_file as read_file_mod
from xsimon.tools import shell as shell_mod
from xsimon.tools import write_file as write_file_mod
from xsimon.tools.base import ToolSpec, make_error_result, parse_tool_arguments
from xsimon.tools.exposure import (
    ToolExposureMode,
    estimate_tools_tokens,
    exposed_tool_names,
    filter_openai_tools,
    normalize_exposure_mode,
)
from xsimon.workspace import Workspace

ALLOWED_MUTATION_TOOLS = frozenset({"edit_file", "write_file"})
ALLOWED_COMMAND_TOOLS = frozenset({"shell"})
ALLOWED_NON_READONLY = ALLOWED_MUTATION_TOOLS | ALLOWED_COMMAND_TOOLS

FORBIDDEN_TOOL_NAMES = frozenset(
    {
        "delete_file",
        "bash",
        "run_command",
        "subprocess",
        "exec",
        "network",
        "docker",
        "install",
        "git",
        "undo",
        "patch",
        "append",
        "move",
        "rename",
        "chmod",
        "mkdir",
        "sudo",
        "terminal",
    }
)

ECHO_VALUE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "value": {"type": "string", "description": "Value to echo back."},
    },
    "required": ["value"],
    "additionalProperties": False,
}


class ToolRegistry:
    def __init__(
        self,
        specs: Iterable[ToolSpec] | None = None,
        *,
        permissions: PermissionEngine | None = None,
        mutations: MutationService | None = None,
        execution: ExecutionService | None = None,
    ) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self.permissions = permissions
        self.mutations = mutations
        self.execution = execution
        if specs is not None:
            for spec in specs:
                self.register(spec)
        else:
            self._register_defaults()

    def _register_defaults(self) -> None:
        self.register(
            ToolSpec(
                name="list_files",
                description=list_files_mod.build_spec().description,
                parameters=list_files_mod.SCHEMA,
                executor=lambda a, w: list_files_mod.run(
                    ToolCall(id="", name="list_files", arguments_raw=""), a, w
                ),
                read_only=True,
            )
        )
        self.register(
            ToolSpec(
                name="read_file",
                description=(
                    "Read a UTF-8 text file from the workspace. "
                    "Optional start_line/end_line (1-based). Default window 240 lines."
                ),
                parameters=read_file_mod.SCHEMA,
                executor=lambda a, w: read_file_mod.run(
                    ToolCall(id="", name="read_file", arguments_raw=""), a, w
                ),
                read_only=True,
            )
        )
        self.register(
            ToolSpec(
                name="grep",
                description=(
                    "Search workspace text files with a regular expression. "
                    "Returns workspace-relative paths and line numbers."
                ),
                parameters=grep_mod.SCHEMA,
                executor=lambda a, w: grep_mod.run(
                    ToolCall(id="", name="grep", arguments_raw=""), a, w
                ),
                read_only=True,
            )
        )
        self.register(
            ToolSpec(
                name="edit_file",
                description=edit_file_mod.DESCRIPTION,
                parameters=edit_file_mod.SCHEMA,
                executor=lambda a, w: None,  # type: ignore[return-value, assignment]
                read_only=False,
            )
        )
        self.register(
            ToolSpec(
                name="write_file",
                description=write_file_mod.DESCRIPTION,
                parameters=write_file_mod.SCHEMA,
                executor=lambda a, w: None,  # type: ignore[return-value, assignment]
                read_only=False,
            )
        )
        self.register(
            ToolSpec(
                name="shell",
                description=shell_mod.DESCRIPTION,
                parameters=shell_mod.SCHEMA,
                executor=lambda a, w: None,  # type: ignore[return-value, assignment]
                read_only=False,
            )
        )

    def register(self, spec: ToolSpec) -> None:
        if spec.name in FORBIDDEN_TOOL_NAMES:
            raise ValueError(f"Forbidden tool: {spec.name}")
        if not spec.read_only and spec.name not in ALLOWED_NON_READONLY:
            raise ValueError(f"Only read-only or allowed tools: {spec.name}")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> tuple[str, ...]:
        """All registered backend tool names (not filtered by exposure)."""
        return tuple(sorted(self._tools))

    def openai_tools(
        self,
        *,
        exposure: str | ToolExposureMode | None = None,
    ) -> list[dict[str, Any]]:
        """Model-facing schemas, optionally filtered by exposure mode.

        Backend registry is unchanged — only the list sent to the model shrinks.
        Shell schema/description adapt to host vs strict policy when execution is set.
        """
        host = bool(getattr(self.execution, "is_host_policy", False))
        all_tools: list[dict[str, Any]] = []
        for n in sorted(self._tools):
            if n == "shell":
                policy = "host" if host else "strict"
                all_tools.append(
                    {
                        "type": "function",
                        "function": {
                            "name": "shell",
                            "description": shell_mod.description_for_policy(policy),
                            "parameters": shell_mod.schema_for_policy(policy),
                        },
                    }
                )
            else:
                all_tools.append(self._tools[n].openai_tool())
        if exposure is None:
            return all_tools
        return filter_openai_tools(all_tools, exposure)

    def exposed_names(
        self,
        exposure: str | ToolExposureMode | None = None,
    ) -> tuple[str, ...]:
        allowed = exposed_tool_names(exposure)
        return tuple(n for n in sorted(self._tools) if n in allowed)

    def tools_token_estimate(
        self,
        *,
        exposure: str | ToolExposureMode | None = None,
    ) -> int:
        return estimate_tools_tokens(self.openai_tools(exposure=exposure))

    def is_exposed(
        self,
        name: str,
        exposure: str | ToolExposureMode | None = None,
    ) -> bool:
        mode = normalize_exposure_mode(exposure)
        return name in exposed_tool_names(mode) and name in self._tools

    def has_forbidden_tools(self) -> bool:
        return bool(FORBIDDEN_TOOL_NAMES.intersection(self._tools))

    def has_write_or_shell(self) -> bool:
        """True if dangerous non-allowed tools are registered."""
        return self.has_forbidden_tools()

    def execute(
        self,
        call: ToolCall,
        workspace: Workspace,
        *,
        permissions: PermissionEngine | None = None,
        mutations: MutationService | None = None,
        execution: ExecutionService | None = None,
    ) -> ToolResult | PreparedMutation | PreparedCommand:
        perms = permissions if permissions is not None else self.permissions
        muts = mutations if mutations is not None else self.mutations
        exec_svc = execution if execution is not None else self.execution
        spec = self._tools.get(call.name)
        if spec is None:
            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary=f"Unknown tool: {call.name}",
                error_code="unknown_tool",
                retryable=False,
            )

        # Shell: validate against policy-aware schema so operator `command` is accepted.
        parse_schema = spec.parameters
        if call.name == "shell":
            host = bool(getattr(exec_svc, "is_host_policy", False)) if exec_svc else False
            if exec_svc is None:
                host = False
            parse_schema = shell_mod.schema_for_policy("host" if host else "strict")

        args, err, _raw_used = parse_tool_arguments(call.arguments_raw, parse_schema)
        if err is not None or args is None:
            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary=err or "Invalid arguments",
                error_code="invalid_arguments",
                retryable=True,
                metadata={"raw_arguments": call.arguments_raw},
            )

        if call.name == "list_files":
            return list_files_mod.run(call, args, workspace, permissions=perms)
        if call.name == "read_file":
            return read_file_mod.run(call, args, workspace, permissions=perms)
        if call.name == "grep":
            return grep_mod.run(call, args, workspace, permissions=perms)
        if call.name == "edit_file":
            if muts is None:
                muts = MutationService(workspace, permissions=perms)
            return edit_file_mod.run(call, args, workspace, mutations=muts)
        if call.name == "write_file":
            if muts is None:
                muts = MutationService(workspace, permissions=perms)
            return write_file_mod.run(call, args, workspace, mutations=muts)
        if call.name == "shell":
            if exec_svc is None:
                exec_svc = ExecutionService(workspace, permissions=perms)
            return shell_mod.run(call, args, workspace, execution=exec_svc)
        return make_error_result(
            call,
            status=ToolStatus.INVALID,
            summary=f"Unknown tool: {call.name}",
            error_code="unknown_tool",
        )


def default_registry(
    permissions: PermissionEngine | None = None,
    mutations: MutationService | None = None,
    execution: ExecutionService | None = None,
) -> ToolRegistry:
    return ToolRegistry(
        permissions=permissions, mutations=mutations, execution=execution
    )


def echo_value_tool_definition() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "echo_value",
            "description": "Echo a string value. Harmless capability probe; no filesystem access.",
            "parameters": ECHO_VALUE_SCHEMA,
        },
    }
