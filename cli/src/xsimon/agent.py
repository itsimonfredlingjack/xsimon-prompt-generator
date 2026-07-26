"""Bounded agent loop (Phases 2–5) — no terminal ownership."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from xsimon.client import LlamaClient, build_assistant_tool_message, build_tool_message
from xsimon.confirm_ui import format_command_preview, format_mutation_preview
from xsimon.editing import MutationService, PreparedMutation
from xsimon.errors import EmptyResponseError, HttpError, ServerLoadingError, ServerOfflineError
from xsimon.events import EventLedger
from xsimon.execution import ExecutionService, PreparedCommand
from xsimon.fallback import extract_fallback_tool_calls, strip_fallback_blocks
from xsimon.loop import GoalState, format_consequence_line, open_goal
from xsimon.permissions import ActionCategory, PermissionEngine, PermissionMode
from xsimon.probe import probe_native_tools
from xsimon.profile import AgentProfile, normalize_profile, presets_for
from xsimon.prompts import build_system_prompt
from xsimon.protocol import (
    AgentTermination,
    ModelResponse,
    TerminationReason,
    ToolCall,
    ToolCallSource,
    ToolMode,
    ToolResult,
    ToolStatus,
)
from xsimon.reporting import build_change_report, build_operator_delta
from xsimon.risk import RiskTier, risk_tier_for_mutation
from xsimon.runtime_context import (
    append_run_log,
    build_runtime_context_block,
    collapse_old_tool_messages,
    inject_runtime_context_into_system,
    should_collapse_by_turns,
)
from xsimon.sandbox import SandboxConfig
from xsimon.tool_parse import call_signature
from xsimon.tools.base import make_error_result
from xsimon.tools.exposure import ToolExposureMode, normalize_exposure_mode
from xsimon.tools.registry import ToolRegistry, default_registry
from xsimon.ui.contracts import (
    ConfirmationPort,
    ConfirmationRequest,
    InputFnConfirmation,
    NullPresentation,
    PresentationSink,
)
from xsimon.workspace import Workspace, WorkspaceSettings

DEFAULT_MAX_ROUNDS = 8
DEFAULT_MAX_TOOL_CALLS = 12
DEFAULT_MAX_IDENTICAL_FAILURES = 2
DEFAULT_MAX_NO_PROGRESS = 3
DEFAULT_MAX_WALL_SECONDS = 300.0


@dataclass
class AgentLimits:
    max_rounds: int = DEFAULT_MAX_ROUNDS
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS
    max_identical_failures: int = DEFAULT_MAX_IDENTICAL_FAILURES
    max_no_progress_rounds: int = DEFAULT_MAX_NO_PROGRESS
    max_wall_seconds: float = DEFAULT_MAX_WALL_SECONDS


@dataclass
class AgentRunResult:
    text: str
    termination: AgentTermination
    messages: list[dict[str, Any]] = field(default_factory=list)
    events: EventLedger | None = None
    elapsed_seconds: float = 0.0
    goal: GoalState | None = None


class Agent:
    """Bounded multi-round agent with read tools and Phase 4 mutations."""

    def __init__(
        self,
        client: LlamaClient,
        workspace: Workspace,
        *,
        registry: ToolRegistry | None = None,
        limits: AgentLimits | None = None,
        tool_mode: ToolMode | str | None = None,
        ledger: EventLedger | None = None,
        permissions: PermissionEngine | None = None,
        mutations: MutationService | None = None,
        execution: ExecutionService | None = None,
        interactive: bool | None = None,
        confirm_input: Callable[[str], str] | None = None,
        stdout: TextIO | None = None,
        presentation: PresentationSink | None = None,
        confirmation: ConfirmationPort | None = None,
        sandbox: SandboxConfig | None = None,
        tool_exposure: str | ToolExposureMode | None = None,
        profile: str | AgentProfile | None = None,
        hard_confirm: bool | None = None,
    ) -> None:
        self.client = client
        self.workspace = workspace
        # Profile: constructor arg > config.profile > coding
        profile_raw = profile
        if profile_raw is None:
            profile_raw = getattr(getattr(client, "config", None), "profile", None)
        self.profile = normalize_profile(profile_raw)
        self.presets = presets_for(self.profile)
        if limits is not None:
            self.limits = limits
        elif self.profile is AgentProfile.OPERATOR:
            self.limits = AgentLimits(
                max_rounds=self.presets.max_rounds,
                max_tool_calls=self.presets.max_tool_calls,
                max_no_progress_rounds=self.presets.max_no_progress_rounds,
                max_wall_seconds=self.presets.max_wall_seconds,
            )
        else:
            self.limits = AgentLimits()
        mode = tool_mode or getattr(client.config.model, "tool_mode", ToolMode.NATIVE_WITH_FALLBACK)
        self.tool_mode = ToolMode(mode) if not isinstance(mode, ToolMode) else mode
        exposure_raw = tool_exposure
        if exposure_raw is None:
            exposure_raw = getattr(
                getattr(client, "config", None) and getattr(client.config, "model", None),
                "tool_exposure",
                None,
            )
        self.tool_exposure = normalize_exposure_mode(exposure_raw)
        self.ledger = EventLedger() if ledger is None else ledger
        if permissions is not None:
            self.permissions = permissions
        else:
            self.permissions = PermissionEngine(
                workspace,
                ledger=self.ledger,
                policy=self.presets.permission_policy,
                hard_block_categories=self.presets.hard_block_categories,
            )
        self.mutations = mutations or MutationService(
            workspace, permissions=self.permissions, ledger=self.ledger
        )
        sandbox_cfg = sandbox
        if sandbox_cfg is None:
            sandbox_cfg = getattr(getattr(client, "config", None), "sandbox", None)
        if sandbox_cfg is None:
            sandbox_cfg = SandboxConfig()
        # Operator default: host execution without OS sandbox when mode is still auto.
        if (
            sandbox is None
            and self.profile is AgentProfile.OPERATOR
            and self.presets.sandbox_mode
            and getattr(sandbox_cfg, "mode", "auto") == "auto"
        ):
            from dataclasses import replace as _replace

            sandbox_cfg = _replace(sandbox_cfg, mode=self.presets.sandbox_mode)
        self.sandbox = sandbox_cfg
        # Section 4: hard-confirm nuclear tier (default True). False = YOLO for that tier.
        if hard_confirm is None:
            hard_confirm = getattr(getattr(client, "config", None), "hard_confirm", True)
            if hard_confirm is None:
                hard_confirm = True
        self.hard_confirm = bool(hard_confirm)
        self.execution = execution or ExecutionService(
            workspace,
            permissions=self.permissions,
            ledger=self.ledger,
            sandbox=sandbox_cfg,
            shell_policy=self.presets.shell_policy,
            hard_confirm=self.hard_confirm,
            profile_operator=self.profile is AgentProfile.OPERATOR,
        )
        self.registry = registry or default_registry(
            permissions=self.permissions,
            mutations=self.mutations,
            execution=self.execution,
        )
        import sys as _sys

        self.interactive = (
            interactive if interactive is not None else bool(_sys.stdin.isatty())
        )
        self.confirm_input = confirm_input
        self.stdout = stdout
        self.presentation: PresentationSink = presentation or NullPresentation()
        if confirmation is not None:
            self.confirmation: ConfirmationPort = confirmation
        elif confirm_input is not None:
            self.confirmation = InputFnConfirmation(confirm_input)
        elif presentation is not None and hasattr(presentation, "request_confirmation"):
            self.confirmation = presentation  # type: ignore[assignment]
        else:
            self.confirmation = InputFnConfirmation(
                lambda _p: (_ for _ in ()).throw(EOFError())
            )
        self._token_counter = None
        self._context_budget = None
        self.session_doc = None
        self._active_goal: GoalState | None = None

    def configure_context(self, *, token_counter=None, budget=None, session_doc=None) -> None:
        """Optional Phase 6 context budget and session binding."""
        self._token_counter = token_counter
        self._context_budget = budget
        self.session_doc = session_doc

    def _emit_consequence(
        self,
        ui: PresentationSink,
        *,
        kind: str,
        detail: str,
        tier: RiskTier | None = None,
    ) -> None:
        """Harness-owned explain-and-execute line (not for pure AUTO inspection)."""
        if tier is RiskTier.AUTO:
            return
        # Operator: always explain state changes. Coding: still useful for shell/mutations.
        if self.profile is not AgentProfile.OPERATOR and tier is None:
            return
        tier_s = tier.value if tier is not None else RiskTier.EXPLAIN_EXECUTE.value
        line = format_consequence_line(kind=kind, detail=detail)
        if tier is RiskTier.HARD_CONFIRM:
            line = f"HARD-CONFIRM · {line}"
        elif tier is RiskTier.EXPLAIN_EXECUTE or tier is None:
            line = f"Explain-and-execute · {line}"
        try:
            self.ledger.append(
                "loop.consequence",
                kind=kind,
                detail=detail,
                text=line,
                risk_tier=tier_s,
            )
            ui.publish_event(
                "loop.consequence",
                kind=kind,
                detail=detail,
                text=line,
                risk_tier=tier_s,
            )
        except Exception:
            pass
        try:
            ui.show_info(line)
        except Exception:
            pass

    def run(
        self,
        user_text: str,
        *,
        history: list[dict[str, Any]] | None = None,
        on_token: Callable[[str], Any] | None = None,
        on_event: Callable[[str], Any] | None = None,
        cancel_flag: list[bool] | None = None,
        stderr: TextIO | None = None,
        presentation: PresentationSink | None = None,
    ) -> AgentRunResult:
        started = time.perf_counter()
        cancel_flag = cancel_flag if cancel_flag is not None else [False]
        ui = presentation or self.presentation
        goal: GoalState | None = None
        if self.presets.loop_controller:
            goal = open_goal(user_text)
            self._active_goal = goal
            try:
                self.ledger.append("goal.opened", **goal.to_event_dict())
                ui.publish_event("goal.opened", **goal.to_event_dict())
            except Exception:
                pass
        else:
            self._active_goal = None
        messages: list[dict[str, Any]] = []
        if history:
            messages.extend(history)
        else:
            messages.append(
                {
                    "role": "system",
                    "content": build_system_prompt(
                        workspace_label=str(self.workspace.root),
                        workspace=self.workspace.root,
                        tool_exposure=self.tool_exposure,
                        profile=self.profile,
                    ),
                }
            )
        messages.append({"role": "user", "content": user_text})
        # Section 5: always inject cwd/profile/recent shell header
        messages = self._with_runtime_context(messages)

        use_native = self._decide_native()
        tools = (
            self.registry.openai_tools(exposure=self.tool_exposure)
            if use_native
            else None
        )
        try:
            self.ledger.append(
                "tools.exposure",
                mode=self.tool_exposure.value,
                count=len(tools or []),
                tokens=self.registry.tools_token_estimate(exposure=self.tool_exposure),
                names=list(self.registry.exposed_names(self.tool_exposure)),
            )
            self.ledger.append(
                "agent.profile",
                profile=self.profile.value,
                shell_policy=self.presets.shell_policy,
                loop_controller=self.presets.loop_controller,
            )
            self.ledger.append(
                "context.runtime_header",
                profile=self.profile.value,
                workspace=str(self.workspace.root),
            )
        except Exception:
            pass

        rounds = 0
        tool_calls_executed = 0
        failure_counts: dict[str, int] = {}
        blocked_signatures: set[str] = set()
        no_progress = 0
        last_result_key: str | None = None
        final_text = ""

        def emit(kind: str, **data: Any) -> None:
            self.ledger.append(kind, **data)
            try:
                ui.publish_event(kind, **data)
            except Exception:
                pass
            if on_event is not None:
                on_event(kind)

        def emit_token(chunk: str) -> None:
            try:
                ui.assistant_fragment(chunk)
            except Exception:
                pass
            if on_token is not None:
                on_token(chunk)

        while True:
            if cancel_flag[0]:
                term = AgentTermination(
                    reason=TerminationReason.CANCELLED,
                    message="Cancelled by user.",
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                    final_text=final_text,
                )
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text=final_text,
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )

            if time.perf_counter() - started > self.limits.max_wall_seconds:
                term = AgentTermination(
                    reason=TerminationReason.MAX_ROUNDS,
                    message="Wall-time limit reached.",
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                    final_text=final_text,
                )
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text=final_text or term.message,
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )

            if rounds >= self.limits.max_rounds:
                term = AgentTermination(
                    reason=TerminationReason.MAX_ROUNDS,
                    message=f"Reached maximum model rounds ({self.limits.max_rounds}).",
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                    final_text=final_text,
                )
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text=final_text or term.message,
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )

            rounds += 1

            # Phase 6: interaction integrity + context budget before model call
            prepared_msgs, exhausted = self._prepare_context_for_model(
                messages, tools=tools, emit=emit
            )
            messages = prepared_msgs
            if exhausted:
                term = AgentTermination(
                    reason=TerminationReason.CONTEXT_EXHAUSTED,
                    message=(
                        "Context exhausted: composed request exceeds the safe input "
                        "budget. Narrow the task or start a focused new session."
                    ),
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                    final_text=final_text,
                )
                emit("context.exhausted", rounds=rounds)
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text=final_text or term.message,
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )

            emit("model.requested", round=rounds, native=bool(tools))
            try:
                ui.set_status("Thinking", round=rounds, max_rounds=self.limits.max_rounds)
            except Exception:
                pass
            try:
                # Do not stream tokens live during tool rounds: fallback protocol
                # embeds <tool_call> JSON in text, and native tool args must not
                # appear as assistant prose. Final text is published via ui.
                response = self.client.complete(
                    messages,
                    tools=tools,
                    tool_choice="auto" if tools else None,
                    on_token=None,
                    cancel_flag=cancel_flag,
                    parallel_tool_calls=False,
                )
            except KeyboardInterrupt:
                cancel_flag[0] = True
                term = AgentTermination(
                    reason=TerminationReason.CANCELLED,
                    message="Cancelled by user.",
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                    final_text=final_text,
                )
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text=final_text,
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )
            except ServerOfflineError as exc:
                term = AgentTermination(
                    reason=TerminationReason.MODEL_UNAVAILABLE,
                    message=str(exc),
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                )
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text="",
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )
            except ServerLoadingError as exc:
                term = AgentTermination(
                    reason=TerminationReason.MODEL_UNAVAILABLE,
                    message=str(exc),
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                )
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text="",
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )
            except (HttpError, EmptyResponseError) as exc:
                # Empty response with no tools may still be error; allow empty with tools
                if isinstance(exc, EmptyResponseError):
                    # complete() does not raise EmptyResponseError currently
                    pass
                term = AgentTermination(
                    reason=TerminationReason.MODEL_ERROR,
                    message=str(exc),
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                    final_text=final_text,
                )
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text=final_text,
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )
            except Exception as exc:  # noqa: BLE001
                term = AgentTermination(
                    reason=TerminationReason.INTERNAL_ERROR,
                    message=str(exc),
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                    final_text=final_text,
                )
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text=final_text,
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )

            if cancel_flag[0]:
                term = AgentTermination(
                    reason=TerminationReason.CANCELLED,
                    message="Cancelled by user.",
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                    final_text=final_text,
                )
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text=final_text,
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )

            emit(
                "model.completed",
                round=rounds,
                finish_reason=response.finish_reason,
                tool_call_count=len(response.tool_calls),
            )

            calls, multi_error = self._resolve_tool_calls(response, use_native=bool(tools))

            # Visible text (without raw tool JSON / fallback blocks when tools used)
            visible = response.text or ""
            if calls and any(c.source is ToolCallSource.FALLBACK for c in calls):
                visible = strip_fallback_blocks(visible)
            if not calls and not multi_error:
                # Operator loop gates: inspect-first / verify-after-act
                if goal is not None:
                    nudge = goal.should_nudge_inspect(has_tool_calls=False)
                    if nudge is None:
                        nudge = goal.should_nudge_verify(has_tool_calls=False)
                    if nudge is not None:
                        messages.append({"role": "assistant", "content": visible or ""})
                        messages.append({"role": "user", "content": nudge})
                        nudge_kind = (
                            "inspect" if "inspect" in nudge.lower() else "verify"
                        )
                        emit(
                            "loop.nudge",
                            nudge_kind=nudge_kind,
                            phase=goal.phase.value,
                            text=nudge,
                        )
                        try:
                            ui.publish_event(
                                "loop.nudge",
                                nudge_kind=nudge_kind,
                                text=nudge,
                            )
                        except Exception:
                            pass
                        no_progress += 1
                        if no_progress >= self.limits.max_no_progress_rounds:
                            # fall through to completion with incomplete flags
                            pass
                        else:
                            continue

                final_text = visible
                if goal is not None:
                    goal.mark_done()
                    report = build_operator_delta(
                        ledger=self.ledger,
                        goal=goal,
                        mutations=self.mutations,
                        execution=self.execution,
                        model_text=final_text,
                    )
                else:
                    report = build_change_report(
                        ledger=self.ledger,
                        mutations=self.mutations,
                        execution=self.execution,
                        model_text=final_text,
                    )
                if final_text:
                    emit_token(final_text)
                # Append deterministic ledger report for mutation/command turns
                # (always for operator; coding keeps prior behavior)
                should_report = goal is not None or any(
                    e.kind.startswith("mutation.")
                    or e.kind.startswith("command.")
                    or e.kind.startswith("validation.")
                    or e.kind == "file.changed"
                    for e in self.ledger.all()
                )
                if should_report and report:
                    final_text = (final_text.rstrip() + "\n\n" + report).strip()
                    emit_token("\n\n" + report)
                try:
                    ui.finalize_activity()
                except Exception:
                    pass
                term = AgentTermination(
                    reason=TerminationReason.COMPLETED,
                    message="Completed without pending tool calls.",
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                    final_text=final_text,
                )
                self._record_run_log(
                    user_text=user_text,
                    goal=goal,
                    tool_calls=tool_calls_executed,
                    rounds=rounds,
                    verified=not bool(
                        goal and getattr(goal, "verification_incomplete", False)
                    ),
                    reason=term.reason.value,
                    emit=emit,
                )
                emit("agent.terminated", reason=term.reason.value)
                messages.append({"role": "assistant", "content": final_text})
                return AgentRunResult(
                    text=final_text,
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                    goal=goal,
                )

            if multi_error:
                # Do not execute any; return structured error to model
                err_content = json.dumps(
                    {
                        "ok": False,
                        "error_code": multi_error,
                        "error": "Multiple tool calls are not supported. Choose exactly one.",
                    }
                )
                # Synthesize a single failed pairing if native multi calls present
                if response.tool_calls:
                    messages.append(
                        build_assistant_tool_message(response.text, response.tool_calls)
                    )
                    for tc in response.tool_calls:
                        messages.append(build_tool_message(tc.id, err_content))
                        emit(
                            "tool.failed",
                            round=rounds,
                            tool=tc.name,
                            error_code=multi_error,
                        )
                else:
                    messages.append({"role": "assistant", "content": response.text})
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"Tool protocol error ({multi_error}): "
                                "emit exactly one tool call."
                            ),
                        }
                    )
                no_progress += 1
                if no_progress >= self.limits.max_no_progress_rounds:
                    term = AgentTermination(
                        reason=TerminationReason.NO_PROGRESS,
                        message="No progress after repeated multi-call errors.",
                        rounds=rounds,
                        tool_calls_executed=tool_calls_executed,
                        final_text=final_text,
                    )
                    emit("agent.terminated", reason=term.reason.value)
                    return AgentRunResult(
                        text=final_text or term.message,
                        termination=term,
                        messages=messages,
                        events=self.ledger,
                        elapsed_seconds=time.perf_counter() - started,
                    )
                continue

            # Exactly one call path (or zero handled above)
            if len(calls) != 1:
                # Should not happen
                no_progress += 1
                continue

            call = calls[0]
            # Exposure gate: registered backend tool that is hidden from this mode
            # (unknown names still fall through to execute → unknown_tool).
            if (
                self.registry.get(call.name) is not None
                and not self.registry.is_exposed(call.name, self.tool_exposure)
            ):
                err_content = (
                    f"Tool {call.name!r} is not available in tool_exposure="
                    f"{self.tool_exposure.value}. Available: "
                    f"{', '.join(self.registry.exposed_names(self.tool_exposure))}."
                )
                if call.source is ToolCallSource.NATIVE:
                    messages.append(
                        build_assistant_tool_message(response.text, (call,))
                    )
                else:
                    messages.append({"role": "assistant", "content": response.text})
                messages.append(build_tool_message(call.id, err_content))
                emit(
                    "tool.failed",
                    round=rounds,
                    tool=call.name,
                    error_code="tool_not_exposed",
                )
                no_progress += 1
                if no_progress >= self.limits.max_no_progress_rounds:
                    term = AgentTermination(
                        reason=TerminationReason.NO_PROGRESS,
                        message="No progress after repeated unavailable-tool calls.",
                        rounds=rounds,
                        tool_calls_executed=tool_calls_executed,
                        final_text=final_text,
                    )
                    emit("agent.terminated", reason=term.reason.value)
                    return AgentRunResult(
                        text=final_text or term.message,
                        termination=term,
                        messages=messages,
                        events=self.ledger,
                        elapsed_seconds=time.perf_counter() - started,
                    )
                continue

            if tool_calls_executed >= self.limits.max_tool_calls:
                term = AgentTermination(
                    reason=TerminationReason.MAX_TOOL_CALLS,
                    message=f"Reached maximum tool calls ({self.limits.max_tool_calls}).",
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                    final_text=final_text,
                )
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text=final_text or term.message,
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )

            # Append assistant message with tool call before execution
            if call.source is ToolCallSource.NATIVE:
                messages.append(build_assistant_tool_message(response.text, (call,)))
            else:
                messages.append({"role": "assistant", "content": response.text})

            emit(
                "tool.requested",
                round=rounds,
                tool=call.name,
                arguments_raw=call.arguments_raw,
                source=call.source.value,
            )

            # Signature / block check
            parsed_args = call.arguments
            if parsed_args is None:
                try:
                    parsed_args = json.loads(call.arguments_raw) if call.arguments_raw else None
                    if not isinstance(parsed_args, dict):
                        parsed_args = None
                except json.JSONDecodeError:
                    parsed_args = None
            sig = call_signature(call.name, parsed_args, call.arguments_raw)

            if sig in blocked_signatures:
                result = make_error_result(
                    call,
                    status=ToolStatus.DENIED,
                    summary="This tool call signature is blocked after repeated failures.",
                    error_code="signature_blocked",
                    retryable=False,
                )
            else:
                emit("tool.started", round=rounds, tool=call.name)
                t0 = time.perf_counter()
                try:
                    if cancel_flag[0]:
                        result = make_error_result(
                            call,
                            status=ToolStatus.CANCELLED,
                            summary="Cancelled before tool execution.",
                            error_code="cancelled",
                        )
                    else:
                        raw_result = self.registry.execute(
                            call,
                            self.workspace,
                            permissions=self.permissions,
                            mutations=self.mutations,
                            execution=self.execution,
                        )
                        result = self._finalize_tool_result(
                            call,
                            raw_result,
                            cancel_flag=cancel_flag,
                            ui=ui,
                        )
                except KeyboardInterrupt:
                    cancel_flag[0] = True
                    result = make_error_result(
                        call,
                        status=ToolStatus.CANCELLED,
                        summary="Cancelled during tool execution.",
                        error_code="cancelled",
                    )
                duration = time.perf_counter() - t0

                emit_common = {
                    "round": rounds,
                    "tool": call.name,
                    "duration": duration,
                    "truncated": result.truncated,
                }
                if call.name == "list_files":
                    from xsimon.ui.file_list import enrich_list_files_event

                    scope = "."
                    if isinstance(parsed_args, dict):
                        scope = str(parsed_args.get("path") or ".")
                    emit_common.update(
                        enrich_list_files_event(
                            result.model_content,
                            scope=scope,
                            duration=duration,
                            truncated=result.truncated,
                        )
                    )

                if call.name == "read_file":
                    from xsimon.ui.file_content import enrich_read_file_event

                    emit_common.update(
                        enrich_read_file_event(
                            result.model_content,
                            duration=duration,
                            truncated=result.truncated,
                        )
                    )

                if call.name == "grep":
                    from xsimon.ui.grep_results import enrich_grep_event

                    grep_pattern = ""
                    grep_scope = "."
                    grep_ci = False
                    if isinstance(parsed_args, dict):
                        grep_pattern = str(parsed_args.get("pattern") or "")
                        grep_scope = str(parsed_args.get("path") or ".")
                        grep_ci = bool(parsed_args.get("case_insensitive") or False)
                    emit_common.update(
                        enrich_grep_event(
                            result.model_content,
                            pattern=grep_pattern,
                            scope=grep_scope,
                            case_insensitive=grep_ci,
                            duration=duration,
                            truncated=result.truncated,
                        )
                    )

                if result.status in {
                    ToolStatus.SUCCESS,
                    ToolStatus.TRUNCATED,
                    ToolStatus.PARTIAL,
                }:
                    emit(
                        "tool.completed",
                        status=result.status.value,
                        summary=result.summary,
                        **emit_common,
                    )
                    failure_counts.pop(sig, None)
                else:
                    emit(
                        "tool.failed",
                        status=result.status.value,
                        summary=result.summary,
                        error_code=result.error_code,
                        **emit_common,
                    )
                    if result.status is ToolStatus.CANCELLED:
                        messages.append(
                            build_tool_message(call.id, result.model_content)
                            if call.source is ToolCallSource.NATIVE
                            else {
                                "role": "user",
                                "content": f"Tool {call.name} cancelled: {result.summary}",
                            }
                        )
                        term = AgentTermination(
                            reason=TerminationReason.CANCELLED,
                            message="Cancelled during tool round.",
                            rounds=rounds,
                            tool_calls_executed=tool_calls_executed,
                            final_text=final_text,
                        )
                        emit("agent.terminated", reason=term.reason.value)
                        return AgentRunResult(
                            text=final_text,
                            termination=term,
                            messages=messages,
                            events=self.ledger,
                            elapsed_seconds=time.perf_counter() - started,
                        )
                    if result.error_code == "PENDING_CONFIRMATION":
                        messages.append(
                            build_tool_message(call.id, result.model_content)
                            if call.source is ToolCallSource.NATIVE
                            else {
                                "role": "user",
                                "content": (
                                    f"Tool result for {call.name}:\n{result.model_content}"
                                ),
                            }
                        )
                        tool_calls_executed += 1
                        term = AgentTermination(
                            reason=TerminationReason.PENDING_CONFIRMATION,
                            message=result.summary,
                            rounds=rounds,
                            tool_calls_executed=tool_calls_executed,
                            final_text=final_text or result.summary,
                        )
                        emit("agent.terminated", reason=term.reason.value)
                        return AgentRunResult(
                            text=term.final_text,
                            termination=term,
                            messages=messages,
                            events=self.ledger,
                            elapsed_seconds=time.perf_counter() - started,
                        )
                    failure_counts[sig] = failure_counts.get(sig, 0) + 1
                    if failure_counts[sig] >= self.limits.max_identical_failures:
                        blocked_signatures.add(sig)

            tool_calls_executed += 1

            # Pair tool result
            if call.source is ToolCallSource.NATIVE:
                messages.append(build_tool_message(call.id, result.model_content))
            else:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Tool result for {call.name} "
                            f"(status={result.status.value}):\n{result.model_content}"
                        ),
                    }
                )

            # Operator goal tracking (inspect / act / verify)
            if goal is not None:
                classification = None
                if isinstance(result.metadata, dict):
                    classification = result.metadata.get("classification")
                if classification is None:
                    # Prefer last command classification from ledger
                    for ev in reversed(list(self.ledger.all())):
                        if ev.kind == "command.classified":
                            classification = ev.data.get("category")
                            break
                goal.note_tool_result(
                    call.name, result, classification=str(classification or "")
                )
                try:
                    emit("goal.updated", **goal.to_event_dict())
                except Exception:
                    pass

            # Section 5: collapse long older tool outputs every K tool turns
            if should_collapse_by_turns(tool_calls_executed):
                messages, n_col = collapse_old_tool_messages(messages)
                if n_col:
                    try:
                        emit(
                            "context.observations_collapsed",
                            collapsed=n_col,
                            tool_calls_executed=tool_calls_executed,
                        )
                    except Exception:
                        pass
            # Refresh runtime header with latest shell receipts
            messages = self._with_runtime_context(messages)

            # Progress tracking
            result_key = f"{call.name}:{result.status.value}:{result.error_code}:{result.summary}"
            if result_key == last_result_key and result.status not in {
                ToolStatus.SUCCESS,
                ToolStatus.TRUNCATED,
            }:
                no_progress += 1
            elif result.status in {ToolStatus.SUCCESS, ToolStatus.TRUNCATED, ToolStatus.PARTIAL}:
                no_progress = 0
            else:
                no_progress += 1
            last_result_key = result_key

            if no_progress >= self.limits.max_no_progress_rounds:
                term = AgentTermination(
                    reason=TerminationReason.NO_PROGRESS,
                    message="No progress across consecutive rounds.",
                    rounds=rounds,
                    tool_calls_executed=tool_calls_executed,
                    final_text=final_text,
                )
                emit("agent.terminated", reason=term.reason.value)
                return AgentRunResult(
                    text=final_text or term.message,
                    termination=term,
                    messages=messages,
                    events=self.ledger,
                    elapsed_seconds=time.perf_counter() - started,
                )

    def _finalize_tool_result(
        self,
        call: ToolCall,
        raw: ToolResult | PreparedMutation | PreparedCommand,
        *,
        cancel_flag: list[bool],
        ui: PresentationSink,
    ) -> ToolResult:
        """Turn prepare/apply path into exactly one ToolResult for this call id."""
        if isinstance(raw, ToolResult):
            return raw
        if isinstance(raw, PreparedCommand):
            return self._finalize_command(call, raw, cancel_flag=cancel_flag, ui=ui)

        prepared = raw
        decision = self.mutations.evaluate_write_permission(prepared)

        if decision.mode is PermissionMode.BLOCK:
            self.ledger.append(
                "mutation.denied",
                path=prepared.path,
                reason_code=decision.reason_code,
            )
            ui.publish_event(
                "mutation.denied", path=prepared.path, reason_code=decision.reason_code
            )
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary=decision.safe_summary,
                error_code=decision.reason_code or "PERMISSION_BLOCKED",
            )

        # AUTO (narrow grant / operator write policy) — apply immediately
        if decision.mode is PermissionMode.AUTO:
            mut_tier = risk_tier_for_mutation(prepared.operation.value)
            self._emit_consequence(
                ui,
                kind=prepared.operation.value,
                detail=f"path={prepared.path}",
                tier=mut_tier,
            )
            self.mutations.register_pending(prepared, confirmation_id=None)
            applied = self.mutations.apply_prepared(prepared)
            if isinstance(applied, ToolResult):
                return applied
            self.ledger.append(
                "mutation.approved",
                path=prepared.path,
                via="grant" if decision.matched_grant_id else "auto",
                grant_id=decision.matched_grant_id,
            )
            return self.mutations.tool_result_from_applied(call, applied)

        # CONFIRM required
        confirm_id = decision.confirmation_id
        if confirm_id is None and self.permissions is not None:
            from xsimon.permissions import PermissionRequest

            req = PermissionRequest(
                category=ActionCategory.WRITE,
                operation=prepared.operation.value,
                workspace_identity=prepared.workspace_identity,
                target=prepared.path,
                metadata={"fingerprint": prepared.fingerprint},
            )
            rec = self.permissions.create_confirmation(req)
            confirm_id = rec.confirmation_id

        self.mutations.register_pending(prepared, confirmation_id=confirm_id)
        preview = format_mutation_preview(prepared, decision)
        self.ledger.append(
            "mutation.previewed",
            path=prepared.path,
            operation=prepared.operation.value,
            confirmation_id=confirm_id,
        )
        ui.publish_event(
            "mutation.previewed",
            path=prepared.path,
            operation=prepared.operation.value,
            preview=preview,
        )

        if not self.interactive:
            self.ledger.append(
                "mutation.cancelled",
                path=prepared.path,
                reason="non_interactive",
            )
            try:
                ui.show_preview(preview)
                ui.show_info(
                    "Non-interactive session: mutation not applied. "
                    "Re-run in an interactive terminal to approve."
                )
            except Exception:
                pass
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary="Pending confirmation; interactive terminal required",
                error_code="PENDING_CONFIRMATION",
                metadata={
                    "path": prepared.path,
                    "preview": prepared.preview_diff,
                    "confirmation_id": confirm_id,
                },
            )

        allow_grant = prepared.operation.value == "edit_file"
        conf_req = ConfirmationRequest(
            kind="mutation",
            preview_text=preview,
            allow_grant=allow_grant,
            confirmation_id=confirm_id,
            summary=f"{prepared.operation.value} {prepared.path}",
            metadata={"path": prepared.path, "fingerprint": prepared.fingerprint},
        )
        try:
            choice = self.confirmation.request_confirmation(conf_req)
        except KeyboardInterrupt:
            cancel_flag[0] = True
            choice = "cancel"
        except Exception:
            # UI failure must not imply approval
            choice = "cancel"

        if choice == "cancel" or cancel_flag[0]:
            if confirm_id and self.permissions is not None:
                try:
                    self.permissions.deny_confirmation(confirm_id)
                except Exception:
                    pass
            self.ledger.append("mutation.cancelled", path=prepared.path)
            ui.publish_event("mutation.cancelled", path=prepared.path)
            return make_error_result(
                call,
                status=ToolStatus.CANCELLED,
                summary="Mutation cancelled by user",
                error_code="cancelled",
            )
        if choice == "deny":
            if confirm_id and self.permissions is not None:
                try:
                    self.permissions.deny_confirmation(confirm_id)
                except Exception:
                    pass
            self.ledger.append("mutation.denied", path=prepared.path)
            ui.publish_event("mutation.denied", path=prepared.path)
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary="Mutation denied by user",
                error_code="denied",
            )
        if choice == "grant" and allow_grant:
            if confirm_id and self.permissions is not None:
                try:
                    self.permissions.approve_confirmation(
                        confirm_id,
                        expected_workspace=prepared.workspace_identity,
                    )
                except Exception as exc:
                    return make_error_result(
                        call,
                        status=ToolStatus.FAILED,
                        summary=f"Confirmation failed: {exc}",
                        error_code="confirmation_failed",
                    )
                try:
                    self.permissions.create_grant(
                        ActionCategory.WRITE,
                        prepared.path,
                        subtree=False,
                        ttl_seconds=3600.0,
                        operation="edit_file",
                    )
                except Exception:
                    pass
            self.ledger.append("mutation.approved", path=prepared.path, via="grant_once")
            applied = self.mutations.apply_prepared(prepared)
            if isinstance(applied, ToolResult):
                return applied
            return self.mutations.tool_result_from_applied(call, applied)

        if choice != "approve":
            # Unrecognized / non-approval must not apply
            if confirm_id and self.permissions is not None:
                try:
                    self.permissions.deny_confirmation(confirm_id)
                except Exception:
                    pass
            self.ledger.append("mutation.denied", path=prepared.path)
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary="Mutation denied by user",
                error_code="denied",
            )

        # approve once
        if confirm_id and self.permissions is not None:
            try:
                self.permissions.approve_confirmation(
                    confirm_id,
                    expected_workspace=prepared.workspace_identity,
                )
            except Exception as exc:
                return make_error_result(
                    call,
                    status=ToolStatus.FAILED,
                    summary=f"Confirmation failed: {exc}",
                    error_code="confirmation_failed",
                )
        self.ledger.append("mutation.approved", path=prepared.path, via="once")
        applied = self.mutations.apply_prepared(prepared)
        if isinstance(applied, ToolResult):
            return applied
        return self.mutations.tool_result_from_applied(call, applied)

    def _stream_callbacks(self, ui: PresentationSink) -> tuple[
        Callable[[str], Any], Callable[[str], Any]
    ]:
        def on_out(text: str) -> None:
            try:
                ui.command_stdout(text)
            except Exception:
                pass

        def on_err(text: str) -> None:
            try:
                ui.command_stderr(text)
            except Exception:
                pass

        return on_out, on_err

    def _finalize_command(
        self,
        call: ToolCall,
        prepared: PreparedCommand,
        *,
        cancel_flag: list[bool],
        ui: PresentationSink,
    ) -> ToolResult:
        """Confirm and run a prepared command; exactly one tool result."""
        decision = self.execution.evaluate_permission(prepared)
        on_out, on_err = self._stream_callbacks(ui)

        if decision.mode is PermissionMode.BLOCK:
            self.ledger.append(
                "command.denied",
                argv=list(prepared.argv),
                reason_code=decision.reason_code,
            )
            ui.publish_event(
                "command.denied",
                argv=list(prepared.argv),
                reason_code=decision.reason_code,
            )
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary=decision.safe_summary,
                error_code=decision.reason_code or "PERMISSION_BLOCKED",
            )

        if decision.mode is PermissionMode.AUTO:
            cmd_tier = self.execution.risk_tier(prepared)
            self._emit_consequence(
                ui,
                kind="shell",
                detail=prepared.display_command[:500],
                tier=cmd_tier,
            )
            self.execution.register_pending(prepared, confirmation_id=None)
            self.ledger.append(
                "command.approved",
                argv=list(prepared.argv),
                via="grant" if decision.matched_grant_id else "auto",
                grant_id=decision.matched_grant_id,
            )
            ui.publish_event("command.started", argv=list(prepared.argv))
            try:
                ui.set_status("Running")
            except Exception:
                pass
            cmd_result = self.execution.run_prepared(
                prepared,
                cancel_flag=cancel_flag,
                on_stdout=on_out,
                on_stderr=on_err,
            )
            return self.execution.tool_result_from_command(call, cmd_result)

        confirm_id = decision.confirmation_id
        if confirm_id is None and self.permissions is not None:
            from xsimon.permissions import PermissionRequest

            req = PermissionRequest(
                category=ActionCategory.SHELL,
                operation="shell",
                workspace_identity=prepared.workspace_identity,
                target=prepared.cwd_relative,
                metadata={
                    "fingerprint": prepared.fingerprint,
                    "argv": list(prepared.argv),
                },
            )
            rec = self.permissions.create_confirmation(req)
            confirm_id = rec.confirmation_id

        self.execution.register_pending(prepared, confirmation_id=confirm_id)
        preview = format_command_preview(prepared, decision)
        self.ledger.append(
            "command.previewed",
            argv=list(prepared.argv),
            cwd=prepared.cwd_relative,
            confirmation_id=confirm_id,
        )
        ui.publish_event(
            "command.previewed",
            argv=list(prepared.argv),
            cwd=prepared.cwd_relative,
            preview=preview,
        )

        if not self.interactive:
            self.ledger.append(
                "command.cancelled",
                argv=list(prepared.argv),
                reason="non_interactive",
            )
            try:
                ui.show_preview(preview)
                ui.show_info(
                    "Non-interactive session: command not run. "
                    "Re-run in an interactive terminal to approve."
                )
            except Exception:
                pass
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary="Pending confirmation; interactive terminal required",
                error_code="PENDING_CONFIRMATION",
                metadata={
                    "argv": list(prepared.argv),
                    "cwd": prepared.cwd_relative,
                    "confirmation_id": confirm_id,
                },
            )

        conf_req = ConfirmationRequest(
            kind="command",
            preview_text=preview,
            allow_grant=True,
            confirmation_id=confirm_id,
            summary=prepared.display_command,
            metadata={
                "argv": list(prepared.argv),
                "fingerprint": prepared.fingerprint,
            },
        )
        try:
            choice = self.confirmation.request_confirmation(conf_req)
        except KeyboardInterrupt:
            cancel_flag[0] = True
            choice = "cancel"
        except Exception:
            choice = "cancel"

        if choice == "cancel" or cancel_flag[0]:
            if confirm_id and self.permissions is not None:
                try:
                    self.permissions.deny_confirmation(confirm_id)
                except Exception:
                    pass
            self.ledger.append("command.cancelled", argv=list(prepared.argv))
            ui.publish_event("command.cancelled", argv=list(prepared.argv))
            return make_error_result(
                call,
                status=ToolStatus.CANCELLED,
                summary="Command cancelled by user",
                error_code="cancelled",
            )
        if choice == "deny":
            if confirm_id and self.permissions is not None:
                try:
                    self.permissions.deny_confirmation(confirm_id)
                except Exception:
                    pass
            self.ledger.append("command.denied", argv=list(prepared.argv))
            ui.publish_event("command.denied", argv=list(prepared.argv))
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary="Command denied by user",
                error_code="denied",
            )

        if choice == "grant":
            if confirm_id and self.permissions is not None:
                try:
                    self.permissions.approve_confirmation(
                        confirm_id,
                        expected_workspace=prepared.workspace_identity,
                    )
                except Exception as exc:
                    return make_error_result(
                        call,
                        status=ToolStatus.FAILED,
                        summary=f"Confirmation failed: {exc}",
                        error_code="confirmation_failed",
                    )
                try:
                    self.permissions.create_grant(
                        ActionCategory.SHELL,
                        f"cmd:{prepared.fingerprint}",
                        subtree=False,
                        ttl_seconds=3600.0,
                        operation="shell",
                    )
                except Exception:
                    pass
            self.ledger.append("command.approved", argv=list(prepared.argv), via="grant")
        elif choice == "approve":
            if confirm_id and self.permissions is not None:
                try:
                    self.permissions.approve_confirmation(
                        confirm_id,
                        expected_workspace=prepared.workspace_identity,
                    )
                except Exception as exc:
                    return make_error_result(
                        call,
                        status=ToolStatus.FAILED,
                        summary=f"Confirmation failed: {exc}",
                        error_code="confirmation_failed",
                    )
            self.ledger.append("command.approved", argv=list(prepared.argv), via="once")
        else:
            if confirm_id and self.permissions is not None:
                try:
                    self.permissions.deny_confirmation(confirm_id)
                except Exception:
                    pass
            self.ledger.append("command.denied", argv=list(prepared.argv))
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary="Command denied by user",
                error_code="denied",
            )

        ui.publish_event("command.started", argv=list(prepared.argv))
        try:
            ui.set_status("Running")
        except Exception:
            pass
        cmd_result = self.execution.run_prepared(
            prepared,
            cancel_flag=cancel_flag,
            on_stdout=on_out,
            on_stderr=on_err,
        )
        return self.execution.tool_result_from_command(call, cmd_result)

    def _prepare_context_for_model(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None,
        emit: Callable[..., None],
    ) -> tuple[list[dict[str, Any]], bool]:
        """Validate pairs; resolve runtime budget; compact/reject as needed.

        Returns (messages, exhausted).
        Always enforces the effective runtime ceiling — never trusts configured
        8192-era limits alone when the server is smaller.
        """
        from xsimon.context import (
            ContextBudget,
            RuntimeContextTooSmallError,
            TokenCounter,
            compact_working_context,
            inject_capsule_into_messages,
            resolve_effective_budget,
        )
        from xsimon.session import assert_valid_history, sanitize_tool_history

        # Sanitize malformed tool envelopes + pair unpaired calls (llama.cpp safe)
        messages, sanitize_notes = sanitize_tool_history(messages)
        if sanitize_notes:
            try:
                emit(
                    "session.history_sanitized",
                    notes=sanitize_notes[:24],
                    note_count=len(sanitize_notes),
                )
            except Exception:
                pass
        try:
            assert_valid_history(messages, repair=True)
        except Exception:
            emit("session.schema_rejected", reason="interaction_integrity")
            return messages, True

        counter = self._token_counter
        if counter is None:
            counter = TokenCounter(tokenize_fn=self.client.tokenize)
            self._token_counter = counter

        # Resolve effective budget against live runtime (slots/props).
        configured = self._context_budget or ContextBudget(
            context_window=getattr(self.client.config.model, "context_window", 8192),
            max_output_tokens=getattr(
                self.client.config.model, "max_output_tokens", 768
            ),
        )
        effective_meta = None
        try:
            runtime = self.client.discover_runtime_capabilities()
            emit(
                "runtime.capabilities_discovered",
                **runtime.to_safe_dict(),
            )
            if runtime.context_mismatch or runtime.warnings:
                emit(
                    "context.runtime_mismatch",
                    **runtime.to_safe_dict(),
                )
            effective_meta = resolve_effective_budget(configured, runtime)
            effective_budget = effective_meta.as_context_budget()
            emit("context.budget_resolved", **effective_meta.to_safe_dict())
            if effective_meta.clamped_fields:
                emit("context.budget_clamped", **effective_meta.to_safe_dict())
            self._context_budget = effective_budget
        except RuntimeContextTooSmallError as exc:
            emit(
                "context.request_rejected",
                reason="RUNTIME_CONTEXT_TOO_SMALL",
                message=str(exc),
                overhead=getattr(exc, "overhead", 0),
            )
            return messages, True
        except Exception:
            # Offline / malformed metadata: fall back to configured if valid
            try:
                configured.validate()
                effective_budget = configured
            except ValueError:
                emit(
                    "context.request_rejected",
                    reason="RUNTIME_CONTEXT_TOO_SMALL",
                    message="cannot resolve safe budget",
                )
                return messages, True

        budget: ContextBudget = effective_budget

        capsule: dict[str, Any] = {}
        if self.session_doc is not None:
            capsule = dict(getattr(self.session_doc, "state_capsule", None) or {})
            existing_summary = str(getattr(self.session_doc, "summary", "") or "")
            # Record runtime metadata on session for resume evidence
            try:
                self.session_doc.model_metadata = {
                    **dict(self.session_doc.model_metadata or {}),
                    "configured_context_window": getattr(
                        self.client.config.model, "context_window", 8192
                    ),
                    "effective_context_window": budget.context_window,
                    "effective_max_input_tokens": budget.max_input_tokens,
                    "context_source": (
                        effective_meta.context_source
                        if effective_meta is not None
                        else "configured"
                    ),
                }
                self.session_doc.token_accounting = {
                    **dict(self.session_doc.token_accounting or {}),
                    "effective_max_input": budget.max_input_tokens,
                    "effective_context": budget.context_window,
                }
            except Exception:
                pass
        else:
            existing_summary = ""

        # Refresh runtime header; collapse fat tool payloads before measure when heavy
        messages = self._with_runtime_context(messages)
        messages, n_pre = collapse_old_tool_messages(messages)
        if n_pre:
            emit("context.observations_collapsed", collapsed=n_pre, phase="pre_measure")

        est = counter.count_messages(messages, tools=tools)
        emit(
            "context.measured",
            tokens=est.tokens,
            method=est.method,
            exact=est.exact,
            max_input=budget.max_input_tokens,
            effective_context=budget.context_window,
        )

        working = messages
        if est.tokens >= budget.receipt_threshold:
            result = compact_working_context(
                working,
                capsule=capsule or {"objective": ""},
                counter=counter,
                tools=tools,
                budget=budget,
                existing_summary=existing_summary,
            )
            working = result.working_context
            for ev in result.events:
                kind = ev.pop("kind", "context.compacted")
                emit(kind, **ev)
            if self.session_doc is not None:
                self.session_doc.working_context = list(working)
                self.session_doc.summary = result.summary or self.session_doc.summary
                self.session_doc.compaction_state = {"tier": result.tier}
                if self.session_doc.state_capsule is not None:
                    self.session_doc.state_capsule["current_compaction_tier"] = result.tier
                    self.session_doc.state_capsule["token_estimate"] = result.after_tokens
                self.session_doc.dirty = True

        if capsule:
            working = inject_capsule_into_messages(working, capsule)

        final_est = counter.count_messages(working, tools=tools)
        if final_est.tokens > budget.max_input_tokens:
            result = compact_working_context(
                working,
                capsule=capsule or {"objective": ""},
                counter=counter,
                tools=tools,
                budget=budget,
                force_tier=3,
                existing_summary=existing_summary,
            )
            working = result.working_context
            if capsule:
                working = inject_capsule_into_messages(working, capsule)
            final_est = counter.count_messages(working, tools=tools)
            for ev in result.events:
                kind = ev.pop("kind", "context.compacted")
                emit(kind, **ev)
            if final_est.tokens > budget.max_input_tokens:
                emit(
                    "context.request_rejected",
                    reason="CONTEXT_EXHAUSTED",
                    tokens=final_est.tokens,
                    max_input=budget.max_input_tokens,
                    effective_context=budget.context_window,
                )
                return working, True
        return working, False

    def _with_runtime_context(
        self, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        block = build_runtime_context_block(
            workspace=str(self.workspace.root),
            profile=self.profile.value,
            ledger=self.ledger,
        )
        return inject_runtime_context_into_system(messages, block)

    def _record_run_log(
        self,
        *,
        user_text: str,
        goal: GoalState | None,
        tool_calls: int,
        rounds: int,
        verified: bool,
        reason: str,
        emit: Callable[..., None] | None = None,
    ) -> None:
        """Append goal→actions→verification entry to session capsule."""
        if self.session_doc is None:
            try:
                if emit:
                    emit(
                        "run_log.recorded",
                        goal=(user_text or "")[:200],
                        tools=tool_calls,
                        verified=verified,
                        session=False,
                    )
            except Exception:
                pass
            return
        try:
            capsule = dict(getattr(self.session_doc, "state_capsule", None) or {})
            goal_text = (
                goal.user_goal
                if goal is not None and getattr(goal, "user_goal", None)
                else user_text
            )
            capsule = append_run_log(
                capsule,
                goal=goal_text or "",
                tool_calls=tool_calls,
                verified=verified,
                rounds=rounds,
                reason=reason,
            )
            capsule.setdefault("workspace", str(self.workspace.root))
            capsule.setdefault("objective", (goal_text or "")[:500])
            self.session_doc.state_capsule = capsule
            self.session_doc.dirty = True
            if emit:
                emit(
                    "run_log.recorded",
                    goal=(goal_text or "")[:200],
                    tools=tool_calls,
                    verified=verified,
                    session=True,
                )
        except Exception:
            pass

    def _decide_native(self) -> bool:
        if self.tool_mode is ToolMode.NATIVE:
            return True
        if self.tool_mode is ToolMode.FALLBACK:
            return False
        # native_with_fallback
        result = probe_native_tools(self.client)
        if result is True:
            return True
        if result is False:
            return False
        # unavailable — use fallback path without claiming probe success
        return False

    def _resolve_tool_calls(
        self,
        response: ModelResponse,
        *,
        use_native: bool,
    ) -> tuple[list[ToolCall], str | None]:
        """Return (calls, multi_error_code)."""
        native = list(response.tool_calls)
        if len(native) > 1:
            return [], "MULTIPLE_TOOL_CALLS_UNSUPPORTED"
        if len(native) == 1:
            return native, None

        # Fallback protocol from text
        if self.tool_mode in {ToolMode.FALLBACK, ToolMode.NATIVE_WITH_FALLBACK} or not use_native:
            calls, err = extract_fallback_tool_calls(response.text or "")
            if err == "MULTIPLE_TOOL_CALLS_UNSUPPORTED":
                return [], err
            if calls:
                # invalid json still returns a ToolCall with empty name sometimes
                return calls, None
        return [], None


def resolve_workspace(
    config_workspace: Path | None,
    cwd: Path | None = None,
    *,
    settings: WorkspaceSettings | None = None,
) -> Workspace:
    root = config_workspace if config_workspace is not None else (cwd or Path.cwd())
    return Workspace(root, original=root, settings=settings)
