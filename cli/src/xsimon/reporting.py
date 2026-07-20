"""Ledger-derived change and validation reporting (authoritative)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from xsimon.editing import MutationService
from xsimon.events import EventLedger
from xsimon.execution import ExecutionService

if TYPE_CHECKING:
    from xsimon.loop import GoalState


def build_change_report(
    *,
    ledger: EventLedger,
    mutations: MutationService | None = None,
    execution: ExecutionService | None = None,
    model_text: str = "",
) -> str:
    """Build deterministic report from events / journal, not model prose."""
    changed: list[str] = []
    unresolved: list[str] = []
    validation_lines: list[str] = []
    completed_paths: set[str] = set()

    for ev in ledger.all():
        kind = ev.kind
        data = ev.data
        path = str(data.get("path") or "")
        if kind == "file.changed" and path:
            completed_paths.add(path)
            op = data.get("operation", "changed")
            changed.append(f"- {path} — {op}")
        if kind == "undo.completed" and path:
            completed_paths.discard(path)
            changed = [c for c in changed if not c.startswith(f"- {path}")]
            unresolved.append(f"- {path} — undone")
        if kind in {"mutation.failed", "mutation.stale", "mutation.denied", "mutation.cancelled"}:
            code = data.get("error_code") or kind
            unresolved.append(f"- {path or '(unknown)'} — {code}")
        if kind == "permission.evaluated" and data.get("mode") == "BLOCK":
            unresolved.append(
                f"- {data.get('target') or path or '(unknown)'} — blocked "
                f"({data.get('reason_code')})"
            )
        if kind == "validation.completed":
            result = data.get("result", "UNKNOWN")
            cmd = data.get("command") or data.get("argv") or "(command)"
            if isinstance(cmd, list):
                cmd = " ".join(str(x) for x in cmd)
            code = data.get("exit_code")
            validation_lines.append(f"- {cmd} — exit={code} — {result}")
            if result == "FAILED":
                unresolved.append(f"- validation failed: {cmd}")
        if kind in {"command.blocked", "command.denied", "command.cancelled"}:
            argv = data.get("argv") or []
            if isinstance(argv, list):
                cmd = " ".join(str(x) for x in argv)
            else:
                cmd = str(argv)
            reason = data.get("reason") or data.get("error_code") or kind
            unresolved.append(f"- command not run: {cmd} ({reason})")
        if kind == "command.timed_out":
            argv = data.get("argv") or []
            cmd = " ".join(str(x) for x in argv) if isinstance(argv, list) else str(argv)
            unresolved.append(f"- timed out: {cmd}")
            validation_lines.append(f"- {cmd} — TIMED_OUT — FAILED")
        if kind == "command.failed" and data.get("exit_code") not in (None, 0):
            argv = data.get("argv") or []
            cmd = " ".join(str(x) for x in argv) if isinstance(argv, list) else str(argv)
            validation_lines.append(
                f"- {cmd} — exit={data.get('exit_code')} — FAILED"
            )

    if mutations is not None:
        active: list[str] = []
        for tx in mutations.journal:
            if tx.undone:
                continue
            p = tx.applied.prepared
            active.append(f"- {p.path} — {p.operation.value}")
        if active:
            changed = active

    if execution is not None and execution.last_result is not None:
        lr = execution.last_result
        if not any(lr.display if False else True for _ in [0]):
            pass
        # Prefer last validation receipt if not already present
        if lr.validation.kind == "validation" and not validation_lines:
            validation_lines.append(
                f"- {lr.validation.command} — exit={lr.exit_code} — {lr.validation.result}"
            )

    lower = model_text.lower()
    if ("changed" in lower or "edited" in lower or "created" in lower) and not changed:
        unresolved.append(
            "- Model claimed a change but the ledger has no successful mutation"
        )
    if (
        ("test" in lower and "pass" in lower)
        or "tests passed" in lower
        or "lint passed" in lower
        or "compilation passed" in lower
    ):
        if not any("PASSED" in v for v in validation_lines):
            unresolved.append(
                "- Model claimed validation success but no successful validation event exists"
            )

    # Completed summary
    lines = ["Completed"]
    has_failed_val = any("FAILED" in v for v in validation_lines)
    if changed and has_failed_val:
        lines.append(
            "- Mutations applied, but validation did not fully pass (see Validation)."
        )
    elif changed and validation_lines and all("PASSED" in v for v in validation_lines):
        lines.append("- Mutations applied and validation passed.")
    elif changed:
        lines.append("- Mutation(s) applied successfully (see Changed).")
    elif validation_lines and all("PASSED" in v for v in validation_lines):
        lines.append("- Validation completed successfully.")
    elif validation_lines:
        lines.append("- Commands ran; see Validation.")
    elif not unresolved:
        lines.append("- No repository mutations or validation commands.")
    else:
        lines.append("- No successful repository mutations.")

    lines.append("")
    lines.append("Changed")
    if changed:
        lines.extend(changed)
    else:
        lines.append("- (none)")

    lines.append("")
    lines.append("Validation")
    if validation_lines:
        lines.extend(validation_lines)
    else:
        lines.append("- Not run.")

    lines.append("")
    lines.append("Unresolved")
    if unresolved:
        seen: set[str] = set()
        for u in unresolved:
            if u not in seen:
                lines.append(u)
                seen.add(u)
    else:
        lines.append("- (none)")

    return "\n".join(lines)


def build_operator_delta(
    *,
    ledger: EventLedger,
    goal: GoalState | Any,
    mutations: MutationService | None = None,
    execution: ExecutionService | None = None,
    model_text: str = "",
) -> str:
    """Operator profile delta: goal + harness ledger evidence + next step."""
    base = build_change_report(
        ledger=ledger,
        mutations=mutations,
        execution=execution,
        model_text=model_text,
    )
    criteria = list(getattr(goal, "success_criteria", None) or [])
    constraints = list(getattr(goal, "constraints", None) or [])
    incomplete = bool(getattr(goal, "verification_incomplete", False))
    pending = bool(getattr(goal, "pending_verify", False))
    user_goal = str(getattr(goal, "user_goal", "") or "")

    lines = [
        "Delta",
        f"- Goal: {user_goal[:400] if user_goal else '(none)'}",
        "- Success criteria:",
    ]
    if criteria:
        for c in criteria:
            lines.append(f"  - {c}")
    else:
        lines.append("  - (none)")
    if constraints:
        lines.append("- Constraints:")
        for c in constraints:
            lines.append(f"  - {c}")
    lines.append(
        f"- Phase: {getattr(getattr(goal, 'phase', None), 'value', getattr(goal, 'phase', '?'))}"
    )
    lines.append(
        f"- Inspect/act/verify events: "
        f"{getattr(goal, 'inspect_events', 0)}/"
        f"{getattr(goal, 'act_events', 0)}/"
        f"{getattr(goal, 'verify_events', 0)}"
    )
    if incomplete or pending:
        lines.append("- Verification: incomplete (harness flag)")
    else:
        lines.append("- Verification: ok or not required")

    # Notable host commands from ledger
    cmds: list[str] = []
    for ev in ledger.all():
        if ev.kind in {"command.completed", "validation.completed", "command.failed"}:
            argv = ev.data.get("argv") or ev.data.get("command")
            if isinstance(argv, list):
                cmds.append(" ".join(str(x) for x in argv)[:200])
            elif argv:
                cmds.append(str(argv)[:200])
            code = ev.data.get("exit_code")
            if code is not None:
                cmds[-1] = f"{cmds[-1]} — exit={code}"
    if cmds:
        lines.append("- Commands:")
        for c in cmds[-12:]:
            lines.append(f"  - {c}")

    lines.append("")
    lines.append(base)

    if incomplete or pending:
        lines.append("")
        lines.append("Next")
        lines.append("- Verification incomplete — re-inspect or re-run checks if needed.")
    else:
        lines.append("")
        lines.append("Next")
        lines.append("- Done (harness).")

    return "\n".join(lines)
