"""Harness-owned Canonical Core Loop (operator profile).

The model only reasons and emits tool calls. The harness tracks goal state,
forces inspect-first / verify-after-act when needed, and owns delta reporting.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from xsimon.protocol import ToolResult, ToolStatus


class LoopPhase(StrEnum):
    PARSE = "PARSE"
    INSPECT = "INSPECT"
    REASON = "REASON"
    ACT = "ACT"
    VERIFY = "VERIFY"
    REPORT = "REPORT"
    DONE = "DONE"


# Actionable goals should inspect first when the environment is unknown.
_ACTION_VERBS = re.compile(
    r"\b("
    r"install|fix|deploy|run|restart|start|stop|build|edit|write|create|delete|"
    r"remove|update|upgrade|configure|set\s+up|setup|migrate|apply|patch|commit|"
    r"push|pull|clone|docker|systemctl|service|chmod|chown|kill|reboot|shutdown|"
    r"enable|disable|mount|umount|format|wipe|download|curl|wget|pip|apt|npm"
    r")\b",
    re.IGNORECASE,
)

_INSPECT_TOOLS = frozenset({"list_files", "read_file", "grep", "shell"})
_MUTATION_TOOLS = frozenset({"edit_file", "write_file", "shell"})

INSPECT_NUDGE = (
    "Harness: environment unknown — inspect current state first "
    "(list_files, read_file, grep, or a shell probe). Do not free-reply yet."
)

VERIFY_NUDGE = (
    "Harness: a consequential action ran — verify before claiming done. "
    "Re-inspect relevant state and/or re-run a check; report exit codes from receipts."
)


@dataclass
class GoalState:
    """Structured goal tracking for one Agent.run (operator profile)."""

    user_goal: str
    success_criteria: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    environment_known: bool = False
    phase: LoopPhase = LoopPhase.PARSE
    pending_verify: bool = False
    last_consequential: str = ""
    inspect_events: int = 0
    act_events: int = 0
    verify_events: int = 0
    inspect_nudges: int = 0
    verify_nudges: int = 0
    max_inspect_nudges: int = 2
    max_verify_nudges: int = 2
    verification_incomplete: bool = False

    def open(self) -> None:
        if not self.success_criteria:
            self.success_criteria = [
                "Satisfy the user goal with verified evidence from tool receipts"
            ]
        self.phase = LoopPhase.INSPECT if self.requires_inspect_first() else LoopPhase.REASON

    def requires_inspect_first(self) -> bool:
        return looks_actionable(self.user_goal) and not self.environment_known

    def note_tool_result(
        self,
        tool_name: str,
        result: ToolResult,
        *,
        classification: str | None = None,
    ) -> None:
        ok = result.status in {
            ToolStatus.SUCCESS,
            ToolStatus.TRUNCATED,
            ToolStatus.PARTIAL,
        }
        if not ok:
            return

        if tool_name in _INSPECT_TOOLS and (
            tool_name != "shell"
            or _shell_is_inspect(classification)
            or self.pending_verify
            or not self.environment_known
        ):
            if not self.environment_known:
                self.environment_known = True
                self.inspect_events += 1
                if self.phase in {LoopPhase.PARSE, LoopPhase.INSPECT}:
                    self.phase = LoopPhase.REASON

        if self.pending_verify and ok:
            self.verify_events += 1
            self.pending_verify = False
            self.phase = LoopPhase.REASON
            return

        consequential = False
        summary = result.summary or tool_name
        if tool_name in {"edit_file", "write_file"}:
            consequential = True
        elif tool_name == "shell" and not _shell_is_inspect(classification):
            consequential = True

        if consequential:
            self.act_events += 1
            self.pending_verify = True
            self.last_consequential = summary
            self.phase = LoopPhase.ACT

    def should_nudge_inspect(self, *, has_tool_calls: bool) -> str | None:
        if has_tool_calls:
            return None
        if not self.requires_inspect_first():
            return None
        if self.environment_known:
            return None
        if self.inspect_nudges >= self.max_inspect_nudges:
            return None
        self.inspect_nudges += 1
        self.phase = LoopPhase.INSPECT
        return INSPECT_NUDGE

    def should_nudge_verify(self, *, has_tool_calls: bool) -> str | None:
        if has_tool_calls:
            return None
        if not self.pending_verify:
            return None
        if self.verify_nudges >= self.max_verify_nudges:
            self.verification_incomplete = True
            return None
        self.verify_nudges += 1
        self.phase = LoopPhase.VERIFY
        return VERIFY_NUDGE

    def mark_done(self) -> None:
        if self.pending_verify:
            self.verification_incomplete = True
        self.phase = LoopPhase.DONE

    def to_event_dict(self) -> dict[str, Any]:
        return {
            "goal": self.user_goal[:500],
            "success_criteria": list(self.success_criteria),
            "constraints": list(self.constraints),
            "environment_known": self.environment_known,
            "phase": self.phase.value,
            "pending_verify": self.pending_verify,
            "inspect_events": self.inspect_events,
            "act_events": self.act_events,
            "verify_events": self.verify_events,
            "verification_incomplete": self.verification_incomplete,
        }


def looks_actionable(text: str) -> bool:
    """Heuristic: does this goal need environment inspection before free-reply?"""
    t = (text or "").strip()
    if not t:
        return False
    if _ACTION_VERBS.search(t):
        return True
    # Paths / shell-ish markers
    if re.search(r"(^|\s)(/|\./|\.\./|~/)[\w./-]+", t):
        return True
    if re.search(r"\b[\w.-]+\.(py|ts|tsx|js|json|toml|yml|yaml|sh|md)\b", t):
        return True
    # Multi-step / imperative length without pure question form
    if len(t) > 80 and not t.rstrip().endswith("?"):
        return True
    if t.rstrip().endswith("?") and len(t) < 120 and not _ACTION_VERBS.search(t):
        return False
    return False


def _shell_is_inspect(classification: str | None) -> bool:
    if not classification:
        return False
    c = classification.upper()
    return c in {
        "VALIDATION",
        "READ_ONLY_INSPECTION",
        "BUILD",
        "HOST_INSPECTION",
    }


def format_consequence_line(*, kind: str, detail: str) -> str:
    return f"will change: {kind} — {detail}"


def open_goal(user_text: str) -> GoalState:
    state = GoalState(user_goal=user_text.strip())
    state.open()
    return state
