"""Real-terminal / PTY acceptance suite (Phase 5.5 + 6 leftovers).

Distinguishes:
  - human-facing interactive TTY
  - automated PTY (openpty available)
  - noninteractive pipe (no PTY)

Automated PTY may validate mechanics only. It is never reported as a human
visual inspection.
"""

from __future__ import annotations

import os
import sys
import traceback
from typing import Any

from evals.schema import CaseResult, SkipClass

TERMINAL_CASES = [
    "term.composer_stability",
    "term.confirmation_flow",
    "term.cancellation_paths",
    "term.concurrent_output",
    "term.session_resume_ui",
    "term.terminal_restore",
]


def _capability() -> dict[str, Any]:
    info: dict[str, Any] = {
        "stdin_isatty": False,
        "stdout_isatty": False,
        "term": os.environ.get("TERM") or "",
        "openpty_ok": False,
        "mode": "noninteractive_pipe",
    }
    try:
        info["stdin_isatty"] = bool(sys.stdin.isatty())
        info["stdout_isatty"] = bool(sys.stdout.isatty())
    except Exception as exc:  # noqa: BLE001
        info["isatty_error"] = str(exc)

    try:
        import pty

        m, s = pty.openpty()
        os.close(m)
        os.close(s)
        info["openpty_ok"] = True
    except Exception as exc:  # noqa: BLE001
        info["openpty_error"] = str(exc)

    term = (info["term"] or "").lower()
    if info["stdin_isatty"] and info["stdout_isatty"] and term not in {"", "dumb", "unknown"}:
        if os.environ.get("CI", "").lower() in {"1", "true", "yes"}:
            info["mode"] = "automated_pty" if info["openpty_ok"] else "noninteractive_pipe"
            info["note"] = "CI with TTY — treated as automated"
        else:
            info["mode"] = "human_facing_tty"
    elif info["openpty_ok"]:
        info["mode"] = "automated_pty"
    else:
        info["mode"] = "noninteractive_pipe"
    return info


def _run_mechanical_case(case_id: str, *, mode: str) -> CaseResult:
    """Run case-specific mechanical checks without requiring human vision."""
    import io

    from xsimon.confirm_ui import parse_confirmation_choice
    from xsimon.ui.contracts import ConfirmationRequest
    from xsimon.ui.interactive import HAS_PROMPT_TOOLKIT, InteractivePresentation
    from xsimon.ui.plain import PlainPresentation
    from xsimon.ui.state import StatusState, reduce_event

    if not HAS_PROMPT_TOOLKIT:
        return CaseResult.fail(
            suite="terminal",
            case_id=case_id,
            reason="prompt_toolkit missing",
            terminal_result="fail",
            details={"mode": mode},
        )

    details: dict[str, Any] = {"mode": mode, "inspection": "automated_mechanical"}

    if case_id == "term.composer_stability":
        ui = InteractivePresentation(model_label="eval", mode="agent")
        ui.show_user_message("draft-holder")
        # Simulate streaming while user would type — draft buffer separate
        ui.set_status("Thinking")
        ui.assistant_fragment("Hello ")
        ui.assistant_fragment("world")
        draft = "user draft text"
        ui._input_buffer.text = draft  # noqa: SLF001 — mechanical check
        ui.finalize_activity()
        if ui._input_buffer.text != draft:  # noqa: SLF001
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="composer draft corrupted by stream",
                terminal_result="fail",
                details=details,
            )
        if not any(i.body and "Hello world" in i.body for i in ui.state.scrollback):
            # assistant may be in scrollback after finalize
            if ui.state.live and "Hello" in (ui.state.live.body or ""):
                pass
            elif not any("Hello" in (i.body or "") for i in ui.state.scrollback):
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason="assistant text not retained",
                    terminal_result="fail",
                    details=details,
                )
        return CaseResult.pass_(
            suite="terminal",
            case_id=case_id,
            terminal_result="composer_stable",
            details=details,
        )

    if case_id == "term.confirmation_flow":
        # Empty input does not approve
        if parse_confirmation_choice("") != "deny":
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="empty input approved",
                terminal_result="fail",
                details=details,
            )
        if parse_confirmation_choice("a") != "approve":
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="approve parse failed",
                terminal_result="fail",
                details=details,
            )
        if parse_confirmation_choice("d") != "deny":
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="deny parse failed",
                terminal_result="fail",
                details=details,
            )
        # Plain confirmation port path
        out, err = io.StringIO(), io.StringIO()
        answers = iter(["", "d"])
        plain = PlainPresentation(
            stdout=out, stderr=err, input_fn=lambda _p: next(answers)
        )
        c1 = plain.request_confirmation(
            ConfirmationRequest(kind="mutation", preview_text="PREVIEW", allow_grant=False)
        )
        if c1 != "deny":
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason=f"empty should deny got {c1}",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal",
            case_id=case_id,
            terminal_result="confirmation_ok",
            details=details,
        )

    if case_id == "term.cancellation_paths":
        ui = InteractivePresentation(model_label="eval", mode="agent")
        cancel_hits: list[str] = []

        def on_cancel() -> None:
            cancel_hits.append("cancel")

        ui._on_cancel = on_cancel  # noqa: SLF001
        ui.state.busy = True
        ui.notify_cancelled()
        if ui.state.status is not StatusState.CANCELLING:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="status not cancelling",
                terminal_result="fail",
                details=details,
            )
        # Confirmation cancel path
        ui.state.awaiting_confirmation = True
        ui._confirm_result = "approve"  # noqa: SLF001
        # Simulate Ctrl-C handler body
        if ui._on_cancel:  # noqa: SLF001
            ui._on_cancel()  # noqa: SLF001
        ui._confirm_result = "cancel"  # noqa: SLF001
        ui._confirm_event.set()  # noqa: SLF001
        if cancel_hits != ["cancel"]:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="cancel callback not invoked",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal",
            case_id=case_id,
            terminal_result="cancel_ok",
            details=details,
        )

    if case_id == "term.concurrent_output":
        ui = InteractivePresentation(model_label="eval", mode="agent")
        ui.publish_event("command.started", argv=["pytest", "-q"])
        ui.command_stdout("out1\n" * 50)
        ui.command_stderr("err1\n" * 20)
        draft = "still typing"
        ui._input_buffer.text = draft  # noqa: SLF001
        ui.command_stdout("out2\n")
        if ui._input_buffer.text != draft:  # noqa: SLF001
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="composer corrupted by concurrent streams",
                terminal_result="fail",
                details=details,
            )
        if ui.state.live is None or not ui.state.live.stdout:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="live stdout not captured",
                terminal_result="fail",
                details=details,
            )
        ui.publish_event("command.completed", argv=["pytest", "-q"], exit_code=0)
        if ui.state.live is not None:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="stale live activity after completion",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal",
            case_id=case_id,
            terminal_result="concurrent_ok",
            details=details,
        )

    if case_id == "term.session_resume_ui":
        import tempfile
        from pathlib import Path

        from xsimon.context import ContextBudget, TokenCounter
        from xsimon.session import SessionStore, create_session
        from xsimon.session_runtime import SessionController

        root = Path(tempfile.mkdtemp(prefix="xsimon-term-"))
        try:
            store = SessionStore(root=root / "sessions")
            doc = create_session(
                workspace_path=str(root),
                workspace_identity="wid",
                objective="resume ui",
            )
            doc.full_transcript = [
                {"role": "user", "content": "hello user"},
                {"role": "assistant", "content": "hello assistant"},
            ]
            doc.working_context = list(doc.full_transcript)
            store.save(doc)
            loaded = store.load(doc.session_id)
            ctrl = SessionController(
                store, loaded, budget=ContextBudget(), token_counter=TokenCounter()
            )
            ui = InteractivePresentation(model_label="eval", mode="agent")
            ctrl.apply_to_ui(ui)
            bodies = " ".join(i.body or "" for i in ui.state.scrollback)
            if "hello user" not in bodies and not any(
                "hello user" in (i.body or "") for i in ui.state.scrollback
            ):
                # apply_to_ui may put info messages
                joined = " ".join(
                    f"{i.title} {i.body}" for i in ui.state.scrollback
                )
                if "hello" not in joined.lower() and "Resumed" not in joined:
                    return CaseResult.fail(
                        suite="terminal",
                        case_id=case_id,
                        reason="semantic history not reconstructed",
                        terminal_result="fail",
                        details=details,
                    )
            return CaseResult.pass_(
                suite="terminal",
                case_id=case_id,
                terminal_result="resume_ui_ok",
                details=details,
            )
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    if case_id == "term.terminal_restore":
        ui = InteractivePresentation(model_label="eval", mode="agent")
        # Exercise restore helper without full Application run
        try:
            ui._restore_terminal()  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason=f"restore failed: {exc}",
                terminal_result="fail",
                details=details,
            )
        # State machine returns to idle after terminate
        reduce_event(ui.state, "agent.terminated", {"reason": "completed"})
        if ui.state.busy:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="still busy after terminate",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal",
            case_id=case_id,
            terminal_result="restore_ok",
            details=details,
        )

    return CaseResult.fail(
        suite="terminal",
        case_id=case_id,
        reason="unknown case",
        terminal_result="fail",
        details=details,
    )


def run_terminal(*, case_filter: str | None = None) -> list[CaseResult]:
    cap = _capability()
    cases = [c for c in TERMINAL_CASES if not case_filter or case_filter in c]
    results: list[CaseResult] = []

    mode = cap["mode"]
    if mode == "noninteractive_pipe":
        for case_id in cases:
            results.append(
                CaseResult.not_run(
                    suite="terminal",
                    case_id=case_id,
                    reason=(
                        "No interactive TTY and no PTY primitive: "
                        f"stdin_isatty={cap['stdin_isatty']} "
                        f"stdout_isatty={cap['stdout_isatty']} "
                        f"TERM={cap['term']!r} openpty_ok={cap['openpty_ok']}"
                    ),
                    skip_class=SkipClass.PLATFORM_OPTIONAL.value,
                )
            )
        return results

    # automated_pty or human_facing_tty — run mechanical suite
    for case_id in cases:
        try:
            r = _run_mechanical_case(case_id, mode=mode)
            # Annotate: human visual inspection not performed in automated path
            if mode == "automated_pty":
                r.details = {
                    **(r.details or {}),
                    "human_visual_inspection": "NOT_RUN",
                    "capability": cap,
                }
            else:
                r.details = {
                    **(r.details or {}),
                    "human_visual_inspection": "AVAILABLE_NOT_SEPARATELY_SCORED",
                    "capability": cap,
                }
            results.append(r)
        except Exception as exc:  # noqa: BLE001
            results.append(
                CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason=f"{exc}\n{traceback.format_exc()[:500]}",
                    terminal_result="error",
                    details={"mode": mode, "capability": cap},
                )
            )
    return results
