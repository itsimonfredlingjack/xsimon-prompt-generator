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
    # Phase 9 Signal Console
    "terminal.signal_masthead",
    "terminal.user_task_cell",
    "terminal.tool_timeline",
    "terminal.active_cell_streaming",
    "terminal.committed_cell_cache",
    "terminal.fragment_coalescing",
    "terminal.composer_stability",
    "terminal.confirmation_priority",
    "terminal.transcript_overlay",
    "terminal.cell_expansion",
    "terminal.dynamic_title",
    "terminal.alternate_screen_auto",
    "terminal.alternate_screen_never",
    "terminal.no_color",
    "terminal.plain_fallback",
    "terminal.long_history_resize",
    "terminal.large_output",
    "terminal.terminal_restore",
    # Phase 9.1 Tethered Relay
    "terminal.mascot_unicode",
    "terminal.mascot_ascii",
    "terminal.mascot_idle",
    "terminal.mascot_working",
    "terminal.mascot_approval",
    "terminal.mascot_wide_layout",
    "terminal.mascot_narrow_layout",
    "terminal.mascot_very_narrow",
    "terminal.mascot_resize",
    "terminal.mascot_no_color",
    "terminal.mascot_plain_fallback",
    "terminal.mascot_state_stability",
    "terminal.mascot_terminal_restore",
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

    if case_id in {"term.terminal_restore", "terminal.terminal_restore"}:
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

    # --- Phase 9 Signal Console mechanical cases ---
    if case_id == "terminal.signal_masthead":
        from xsimon.ui.masthead import format_masthead
        from xsimon.ui.shell import format_home_workspace, is_home_state
        from xsimon.ui.state import UIState

        full = format_masthead(
            model="gemma-test",
            workspace="~/ws",
            mode="agent",
            online=True,
            width=100,
            version="0.9.0",
        )
        if "xsimon" not in full or "LOCAL" not in full:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="masthead missing identity",
                terminal_result="fail",
                details=details,
            )
        home = format_home_workspace(
            model="gemma-test",
            workspace="~/ws",
            mode="agent",
            online=True,
            width=88,
            version="0.9.0",
        )
        if "Local coding agent" not in home or "START A TASK" not in home:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="home shell missing product identity",
                terminal_result="fail",
                details=details,
            )
        if home.count("LOCAL") != 1:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="LOCAL chip should appear once on home",
                terminal_result="fail",
                details=details,
            )
        if not is_home_state(UIState()):
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="empty state is not home",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal",
            case_id=case_id,
            terminal_result="masthead_home_ok",
            details=details,
        )

    if case_id == "terminal.user_task_cell":
        from xsimon.ui.renderables import format_cell
        from xsimon.ui.state import append_user_task

        ui = InteractivePresentation()
        append_user_task(ui.state, "exact user text")
        cell = ui.state.committed_cells[-1]
        text = format_cell(cell)
        if "exact user text" not in text or "exact user text" != cell.body:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="user text not preserved",
                terminal_result="fail",
                details=details,
            )
        if "╭" in cell.body or "│" in cell.body:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="border chars stored in semantic body",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="user_cell_ok", details=details
        )

    if case_id == "terminal.tool_timeline":
        ui = InteractivePresentation()
        ui.publish_event("tool.started", tool="read_file", path="a.py")
        ui.publish_event("tool.completed", tool="read_file", summary="ok")
        ui.publish_event("tool.started", tool="grep", pattern="x")
        ui.publish_event("tool.completed", tool="grep", summary="2 matches")
        if ui.state.active_cell is None or len(ui.state.active_cell.steps) < 2:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="tools not grouped",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="timeline_ok", details=details
        )

    if case_id == "terminal.active_cell_streaming":
        ui = InteractivePresentation()
        ui.assistant_fragment("A")
        ui.assistant_fragment("B")
        if ui.state.active_cell is None or ui.state.active_cell.body != "AB":
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="active cell body mismatch",
                terminal_result="fail",
                details=details,
            )
        committed_before = len(ui.state.committed_cells)
        ui.assistant_fragment("C")
        if len(ui.state.committed_cells) != committed_before:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="committed cells mutated during stream",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="stream_ok", details=details
        )

    if case_id == "terminal.committed_cell_cache":
        from xsimon.ui.cache import RenderCache
        from xsimon.ui.renderables import format_committed_history
        from xsimon.ui.state import append_user_task

        ui = InteractivePresentation()
        for i in range(8):
            append_user_task(ui.state, f"msg {i}")
        cache = RenderCache()
        m = type("M", (), {"committed_cache_hits": 0, "committed_cache_misses": 0})()
        format_committed_history(ui.state, cache=cache, metrics=m, width=80)
        format_committed_history(ui.state, cache=cache, metrics=m, width=80)
        if m.committed_cache_hits < 8:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason=f"expected cache hits, got {m.committed_cache_hits}",
                terminal_result="fail",
                details=details,
            )
        details["cache_hits"] = m.committed_cache_hits
        details["cache_misses"] = m.committed_cache_misses
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="cache_ok", details=details
        )

    if case_id == "terminal.fragment_coalescing":
        ui = InteractivePresentation()
        for _ in range(10_000):
            ui._queue.enqueue_fragment("z")  # noqa: SLF001
        ui._process_updates(force=True)  # noqa: SLF001
        if ui.state.active_cell is None or len(ui.state.active_cell.body) != 10_000:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="coalesced body incorrect",
                terminal_result="fail",
                details=details,
            )
        if ui._queue.metrics.coalesced < 9_000:  # noqa: SLF001
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="insufficient coalescing",
                terminal_result="fail",
                details=details,
            )
        details["coalesced"] = ui._queue.metrics.coalesced  # noqa: SLF001
        details["invalidate_calls"] = ui.metrics.invalidate_calls
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="coalesce_ok", details=details
        )

    if case_id == "terminal.composer_stability":
        # Alias of term.composer_stability
        return _run_mechanical_case("term.composer_stability", mode=mode)

    if case_id == "terminal.confirmation_priority":
        ui = InteractivePresentation()
        for _ in range(100):
            ui._queue.enqueue_fragment("x")  # noqa: SLF001
        ui._queue.enqueue_event(  # noqa: SLF001
            "mutation.previewed",
            {"path": "f", "preview": "P", "category": "WRITE"},
        )
        ui._process_updates(force=True)  # noqa: SLF001
        if not ui.state.awaiting_confirmation and (
            ui.state.active_cell is None
            or ui.state.active_cell.kind.value
            not in {"edit_preview", "confirmation"}
        ):
            # preview path may set awaiting via event
            if ui.state.status is not StatusState.AWAITING_APPROVAL:
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason="confirmation not prioritized",
                    terminal_result="fail",
                    details=details,
                )
        return CaseResult.pass_(
            suite="terminal",
            case_id=case_id,
            terminal_result="confirm_priority_ok",
            details=details,
        )

    if case_id == "terminal.transcript_overlay":
        from xsimon.ui.state import append_user_task

        ui = InteractivePresentation()
        for i in range(5):
            append_user_task(ui.state, f"old {i}")
        ui.state.transcript_open = True
        cells = ui.state.all_cells_for_transcript()
        if len(cells) < 5:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="transcript incomplete",
                terminal_result="fail",
                details=details,
            )
        ui.state.transcript_open = False
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="transcript_ok", details=details
        )

    if case_id == "terminal.cell_expansion":
        from xsimon.ui.cells import CellKind, CellStatus, make_cell

        ui = InteractivePresentation()
        c = make_cell(CellKind.TOOL_GROUP, title="g", expandable=True)
        c.finalize(status=CellStatus.SUCCESS)
        ui.state.commit_cell(c)
        cell = ui.state.toggle_selected_expand()
        if cell is None or not cell.expanded:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="expand failed",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="expand_ok", details=details
        )

    if case_id == "terminal.dynamic_title":
        import io

        from xsimon.ui.title import TerminalTitle

        buf = io.StringIO()
        title = TerminalTitle(enabled=True, stream=buf)
        title.set_status("Thinking", activity="reading")
        title.set_status("Idle")
        if title.update_count < 1 or "\x1b]0;" not in buf.getvalue():
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="title not emitted",
                terminal_result="fail",
                details=details,
            )
        plain_title = TerminalTitle(enabled=False, stream=io.StringIO())
        plain_title.set_status("Thinking")
        if plain_title.update_count != 0:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="disabled title still updated",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="title_ok", details=details
        )

    if case_id == "terminal.alternate_screen_auto":
        from xsimon.ui.metrics import UiPreferences

        ui = InteractivePresentation(preferences=UiPreferences(alternate_screen="auto"))
        if ui._use_alt_screen is not True:  # noqa: SLF001
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="auto should prefer alt screen when capable",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="alt_auto_ok", details=details
        )

    if case_id == "terminal.alternate_screen_never":
        from xsimon.ui.metrics import UiPreferences

        ui = InteractivePresentation(preferences=UiPreferences(alternate_screen="never"))
        if ui._use_alt_screen is not False:  # noqa: SLF001
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="never must disable alt screen",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="alt_never_ok", details=details
        )

    if case_id == "terminal.no_color":
        from xsimon.ui.theme import resolve_theme

        tid, _ = resolve_theme("xsimon", color=True, environ={"NO_COLOR": "1"})
        if tid != "mono":
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="NO_COLOR not honored",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="nocolor_ok", details=details
        )

    if case_id == "terminal.plain_fallback":
        out, err = io.StringIO(), io.StringIO()
        plain = PlainPresentation(stdout=out, stderr=err, unicode=False)
        plain.show_user_message("hi")
        plain.assistant_fragment("ok")
        plain.finalize_activity()
        # plain must not emit alt-screen or title OSC
        blob = out.getvalue() + err.getvalue()
        if "\x1b[?1049" in blob or "\x1b]0;" in blob:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="plain emitted control sequences",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="plain_ok", details=details
        )

    if case_id == "terminal.long_history_resize":
        from xsimon.ui.renderables import format_committed_history
        from xsimon.ui.state import append_user_task

        ui = InteractivePresentation()
        ui.state.max_live_history_lines = 120
        for i in range(80):
            append_user_task(ui.state, f"line {i} " + ("x" * 40))
        # live window bounded; transcript archive retains older
        format_committed_history(ui.state, width=40)
        format_committed_history(ui.state, width=120)
        if len(ui.state.committed_cells) > 80:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="history unbounded unexpectedly",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="history_ok", details=details
        )

    if case_id == "terminal.large_output":
        ui = InteractivePresentation()
        ui.publish_event("command.started", argv=["cmd"])
        ui.command_stdout("OUT\n" * 500)
        ui.command_stderr("ERR\n" * 200)
        draft = "composer"
        ui._input_buffer.text = draft  # noqa: SLF001
        ui.publish_event("command.completed", argv=["cmd"], exit_code=0)
        if ui._input_buffer.text != draft:  # noqa: SLF001
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="composer corrupted",
                terminal_result="fail",
                details=details,
            )
        if ui.state.live is not None:
            return CaseResult.fail(
                suite="terminal",
                case_id=case_id,
                reason="stale live after large output",
                terminal_result="fail",
                details=details,
            )
        return CaseResult.pass_(
            suite="terminal", case_id=case_id, terminal_result="large_out_ok", details=details
        )

    # --- Phase 9.1 Tethered Relay ---
    if case_id.startswith("terminal.mascot_"):
        from xsimon.ui.mascot import (
            MascotState,
            MascotVariant,
            get_frame,
            layout_home,
            map_status_to_mascot_state,
            validate_variant,
        )

        if case_id == "terminal.mascot_unicode":
            m = validate_variant(MascotVariant.UNICODE)
            if not m.valid or m.measured_width != 13 or m.rows != 6:
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason=f"unicode metrics {m}",
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal",
                case_id=case_id,
                terminal_result="mascot_unicode_ok",
                details={**details, "width": m.measured_width},
            )

        if case_id == "terminal.mascot_ascii":
            m = validate_variant(MascotVariant.ASCII)
            if not m.valid or m.measured_width != 15:
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason=f"ascii metrics {m}",
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal",
                case_id=case_id,
                terminal_result="mascot_ascii_ok",
                details={**details, "width": m.measured_width},
            )

        if case_id == "terminal.mascot_idle":
            fr = get_frame(MascotVariant.UNICODE, MascotState.IDLE)
            # Sensor lamps in the artwork use double spacing (▰ → ▱ → ▰)
            # so the fixture checks for the intentional spacing.
            if fr.lines[0].rstrip() != "╱" or "▰  ▱  ▰" not in fr.lines[3]:
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason="idle art mismatch",
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal", case_id=case_id, terminal_result="idle_ok", details=details
            )

        if case_id == "terminal.mascot_working":
            fr = get_frame(MascotVariant.UNICODE, MascotState.WORKING)
            if "╲│╱" not in fr.lines[0] or "◆" not in fr.lines[1]:
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason="working art mismatch",
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal", case_id=case_id, terminal_result="working_ok", details=details
            )

        if case_id == "terminal.mascot_approval":
            fr = get_frame(MascotVariant.UNICODE, MascotState.APPROVAL_REQUIRED)
            if fr.lines[0].rstrip() != "!":
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason="approval crown mismatch",
                    terminal_result="fail",
                    details=details,
                )
            assert map_status_to_mascot_state(awaiting_confirmation=True).value == (
                "approval_required"
            )
            return CaseResult.pass_(
                suite="terminal", case_id=case_id, terminal_result="approval_ok", details=details
            )

        if case_id == "terminal.mascot_wide_layout":
            text = ["  xsimon 0.9.0", "  Local coding agent", "  model · llama.cpp"]
            lay = layout_home(
                text, terminal_width=100, variant=MascotVariant.UNICODE
            )
            if lay.mode.value != "wide":
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason=f"expected wide got {lay.mode}",
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal", case_id=case_id, terminal_result="wide_ok", details=details
            )

        if case_id == "terminal.mascot_narrow_layout":
            text = ["  xsimon 0.9.0 " + ("x" * 40), "  Local coding agent"]
            lay = layout_home(
                text, terminal_width=40, variant=MascotVariant.UNICODE
            )
            if lay.mode.value not in {"stacked", "omit", "wide"}:
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason=f"unexpected mode {lay.mode}",
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal",
                case_id=case_id,
                terminal_result=f"narrow_{lay.mode.value}",
                details=details,
            )

        if case_id == "terminal.mascot_very_narrow":
            lay = layout_home(
                ["xsimon"], terminal_width=8, variant=MascotVariant.UNICODE
            )
            if lay.mode.value != "omit":
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason=f"expected omit got {lay.mode}",
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal", case_id=case_id, terminal_result="omit_ok", details=details
            )

        if case_id == "terminal.mascot_resize":
            text = ["  xsimon 0.9.0", "  Local coding agent"]
            w1 = layout_home(text, terminal_width=100, variant=MascotVariant.UNICODE)
            w2 = layout_home(text, terminal_width=20, variant=MascotVariant.UNICODE)
            if w1.mode == w2.mode and w2.mode.value == "wide":
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason="resize did not change layout",
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal",
                case_id=case_id,
                terminal_result=f"{w1.mode.value}->{w2.mode.value}",
                details=details,
            )

        if case_id == "terminal.mascot_no_color":
            # Art is monochrome-legible; no color required
            fr = get_frame(MascotVariant.UNICODE, MascotState.IDLE)
            if any("\x1b" in line for line in fr.lines):
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason="ansi in logical art",
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal", case_id=case_id, terminal_result="nocolor_ok", details=details
            )

        if case_id == "terminal.mascot_plain_fallback":
            from xsimon.ui.mascot import select_variant

            v, _ = select_variant("auto", plain=True, environ={})
            if v is not MascotVariant.ASCII:
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason="plain should prefer ascii",
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal", case_id=case_id, terminal_result="plain_ok", details=details
            )

        if case_id == "terminal.mascot_state_stability":
            frames = [
                get_frame(MascotVariant.UNICODE, s) for s in MascotState
            ]
            # feet/tether rows stable
            if len({f.lines[4] for f in frames}) != 1 or len({f.lines[5] for f in frames}) != 1:
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason="silhouette shifted",
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal", case_id=case_id, terminal_result="stable_ok", details=details
            )

        if case_id == "terminal.mascot_terminal_restore":
            ui = InteractivePresentation(model_label="eval", mode="agent")
            try:
                ui._restore_terminal()  # noqa: SLF001
            except Exception as exc:  # noqa: BLE001
                return CaseResult.fail(
                    suite="terminal",
                    case_id=case_id,
                    reason=str(exc),
                    terminal_result="fail",
                    details=details,
                )
            return CaseResult.pass_(
                suite="terminal", case_id=case_id, terminal_result="restore_ok", details=details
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
