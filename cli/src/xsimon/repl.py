"""Interactive multi-turn REPL with presentation boundary (Phase 5.5)."""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import TextIO

from xsimon.agent import Agent, resolve_workspace
from xsimon.client import HealthState, LlamaClient
from xsimon.errors import (
    EmptyResponseError,
    HttpError,
    InterruptedError,
    ServerLoadingError,
    ServerOfflineError,
    XsimonError,
)
from xsimon.prompts import build_system_prompt
from xsimon.protocol import TerminationReason
from xsimon.ui.contracts import PresentationSink
from xsimon.ui.plain import PlainPresentation
from xsimon.ui.renderables import shortcuts_help
from xsimon.ui.selection import UiMode, resolve_ui_mode
from xsimon.ui.state import StatusState
from xsimon.workspace import WorkspaceSettings

HELP_TEXT = """Commands:
  /help     Show this help
  /health   Check local llama.cpp server health
  /status   Show runtime status (model, mode, theme, density, session)
  /diff     Show latest pending or successful mutation diff
  /undo     Undo the latest successful mutation (hash-protected)
  /mode     Show or set mode: /mode [agent|chat]
  /theme    Show, list, or set theme: /theme [list|xsimon|system|mono]
  /density  Set density: /density compact|comfortable
  /save     Save the current session (semantic state only)
  /sessions List local sessions
  /compact  Compact working context (full transcript preserved)
  /quit     Exit the REPL

Keyboard (Signal Console):
  Ctrl+C cancel · Ctrl+T transcript · Ctrl+X H help · Ctrl+X M mode
  Ctrl+X D diff · Ctrl+X U undo · Ctrl+X E expand · Ctrl+X J/K select
  Ctrl+X Q quit

Anything else is sent as a user message.
"""


def format_health(client: LlamaClient) -> str:
    result = client.check_health()
    lines = [f"status: {result.state.value}", result.message]
    if result.model_ids:
        lines.append("models: " + ", ".join(result.model_ids))
    return "\n".join(lines)


def run_repl(
    client: LlamaClient,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    input_fn: Callable[[str], str] | None = None,
    agent_enabled: bool = True,
    ui_mode: str | UiMode = UiMode.AUTO,
    presentation: PresentationSink | None = None,
    session_controller: object | None = None,
) -> int:
    """Run the interactive loop. Returns process exit code."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr

    effective = resolve_ui_mode(
        ui_mode,
        oneshot=False,
        stdin=stdin,
        stdout=stdout,
    )

    # Explicit test presentation or forced plain path
    if presentation is not None:
        return _run_plain_loop(
            client,
            presentation=presentation,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            input_fn=input_fn,
            agent_enabled=agent_enabled,
            session_controller=session_controller,
        )

    if effective is UiMode.INTERACTIVE:
        from xsimon.ui.selection import terminal_capable

        if not terminal_capable(stdin=stdin, stdout=stdout):
            stderr.write(
                "Interactive UI requires a capable TTY (stdin/stdout, non-dumb TERM). "
                "Falling back to plain mode.\n"
            )
            stderr.flush()
        else:
            try:
                return _run_interactive(
                    client,
                    agent_enabled=agent_enabled,
                    session_controller=session_controller,
                )
            except Exception as exc:  # noqa: BLE001
                stderr.write(
                    f"Interactive UI unavailable ({exc}); falling back to plain mode.\n"
                )
                stderr.flush()

    # Plain fallback
    plain = PlainPresentation(
        stdout=stdout,
        stderr=stderr,
        input_fn=input_fn,
        mode="agent" if agent_enabled else "chat",
        model_label=client.config.model.model or "",
    )
    return _run_plain_loop(
        client,
        presentation=plain,
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        input_fn=input_fn,
        agent_enabled=agent_enabled,
        session_controller=session_controller,
    )


def _run_interactive(
    client: LlamaClient,
    *,
    agent_enabled: bool,
    session_controller: object | None = None,
) -> int:
    from xsimon.ui.interactive import InteractivePresentation
    from xsimon.ui.metrics import UiPreferences

    agent_enabled_box = [agent_enabled]
    workspace = None
    agent: Agent | None = None
    history: list[dict] = []
    cancel_flag = [False]
    sess_box: list = [session_controller]
    ui_cfg = client.config.ui
    prefs = UiPreferences(
        theme=ui_cfg.theme,
        density=ui_cfg.density,
        animations=ui_cfg.animations,
        alternate_screen=ui_cfg.alternate_screen,
        terminal_title=ui_cfg.terminal_title,
        live_history_lines=ui_cfg.live_history_lines,
        redraw_interval_ms=ui_cfg.redraw_interval_ms,
        show_timestamps=ui_cfg.show_timestamps,
        color=ui_cfg.color,
        unicode=ui_cfg.unicode,
        charset=getattr(ui_cfg, "charset", "auto"),
    )

    def _ensure_session(ws) -> object:
        if sess_box[0] is not None:
            return sess_box[0]
        from xsimon.context import ContextBudget
        from xsimon.session_runtime import new_controller_for_workspace

        cfg = client.config
        budget = ContextBudget(
            context_window=cfg.model.context_window,
            max_output_tokens=cfg.model.max_output_tokens,
            emergency_margin=cfg.context.emergency_margin,
            max_input_tokens=cfg.context.max_input_tokens,
            target_input_tokens=cfg.context.target_input_tokens,
            receipt_threshold=cfg.context.receipt_threshold,
            summary_threshold=cfg.context.summary_threshold,
            collapse_threshold=cfg.context.collapse_threshold,
            summary_max_tokens=cfg.context.summary_max_tokens,
            capsule_max_tokens=cfg.context.capsule_max_tokens,
        )
        ctrl = new_controller_for_workspace(
            workspace_path=str(ws.root),
            workspace_identity=ws.identity,
            mode="agent" if agent_enabled_box[0] else "chat",
            model_id=cfg.model.model,
            context_window=cfg.model.context_window,
            tool_mode=cfg.model.tool_mode,
            autosave=cfg.session.autosave,
            budget=budget,
        )
        sess_box[0] = ctrl
        return ctrl

    def ensure_agent() -> Agent:
        nonlocal agent, workspace, history
        if agent is not None:
            return agent
        ws_settings = WorkspaceSettings(
            follow_internal_symlinks=client.config.workspace_settings.follow_internal_symlinks,
            allow_external_reads=False,
        )
        workspace = resolve_workspace(client.config.workspace, settings=ws_settings)
        agent = Agent(
            client,
            workspace,
            tool_mode=client.config.model.tool_mode,
            tool_exposure=getattr(client.config.model, "tool_exposure", "full"),
            profile=getattr(client.config, "profile", "coding"),
            hard_confirm=getattr(client.config, "hard_confirm", True),
            interactive=True,
        )
        ctrl = _ensure_session(workspace)
        hist = list(ctrl.doc.working_context or ctrl.doc.full_transcript or [])
        if hist:
            history = hist
        else:
            history = [
                {
                    "role": "system",
                    "content": build_system_prompt(
                        workspace_label=str(workspace.root),
                        workspace=workspace.root,
                        tool_exposure=getattr(
                            client.config.model, "tool_exposure", "full"
                        ),
                        profile=getattr(client.config, "profile", "coding"),
                    ),
                }
            ]
        from xsimon.session_runtime import bind_agent_context

        bind_agent_context(agent, ctrl)
        return agent

    def on_cancel() -> None:
        cancel_flag[0] = True

    def on_mode_toggle() -> str | None:
        agent_enabled_box[0] = not agent_enabled_box[0]
        return "agent" if agent_enabled_box[0] else "chat"

    def on_diff() -> str | None:
        if agent is None:
            return "No agent session; /diff unavailable."
        return agent.mutations.latest_diff_text() or None

    def on_undo() -> str | None:
        if agent is None:
            return "No agent session; /undo unavailable."
        outcome = agent.mutations.undo_latest()
        parts = [str(outcome.get("summary", outcome))]
        if outcome.get("reverse_diff"):
            parts.append(str(outcome["reverse_diff"]))
        return "\n".join(parts)

    model_label = client.config.model.model or ""
    ws_label = str(client.config.workspace) if client.config.workspace else ""
    ui = InteractivePresentation(
        model_label=model_label,
        mode="agent" if agent_enabled else "chat",
        workspace_label=ws_label,
        preferences=prefs,
        unicode=ui_cfg.unicode,
        color=ui_cfg.color,
        on_cancel=on_cancel,
        on_mode_toggle=on_mode_toggle,
        on_diff=on_diff,
        on_undo=on_undo,
        on_quit=lambda: None,
    )

    def session(pres: InteractivePresentation) -> int:
        nonlocal history, agent
        if sess_box[0] is not None:
            try:
                sess_box[0].apply_to_ui(pres)
            except Exception:
                pass
        try:
            health = client.check_health()
            if health.state is HealthState.OFFLINE:
                pres.state.online = False
                pres.show_error(health.message)
            elif health.state is HealthState.LOADING:
                pres.show_error(health.message)
            else:
                model = client.config.model.model or (
                    health.model_ids[0] if health.model_ids else "(undiscovered)"
                )
                pres.state.model_label = model
                pres.state.online = True
                if agent_enabled_box[0]:
                    ensure_agent()
                    if workspace is not None:
                        pres.state.workspace_label = str(workspace.root)
                # Home shell presents product identity — do not dump a ready line
                # into the transcript (that produces the empty "◇ ready" void).
                if hasattr(pres, "refresh_shell_context"):
                    try:
                        pres.refresh_shell_context()  # type: ignore[attr-defined]
                    except Exception:
                        pass
        except XsimonError as exc:
            pres.show_error(str(exc))

        while True:
            try:
                line = pres.read_line()
            except EOFError:
                ctrl = sess_box[0]
                if ctrl is not None and getattr(ctrl, "doc", None) and ctrl.doc.dirty:
                    try:
                        ctrl.save()
                    except Exception:
                        pass
                return 0

            text = line.strip()
            if not text:
                continue

            if text.startswith("/"):
                code = _handle_slash(
                    text,
                    client=client,
                    agent=agent if agent_enabled_box[0] else None,
                    agent_enabled_box=agent_enabled_box,
                    ensure_agent=ensure_agent,
                    ui=pres,
                    history_holder=[history],
                    session_box=sess_box,
                )
                if code is not None:
                    return code
                # Update agent mode on presentation
                pres.state.mode = "agent" if agent_enabled_box[0] else "chat"
                continue

            cancel_flag[0] = False
            pres.show_user_message(text)
            with pres._lock:
                pres.state.busy = True
            try:
                if agent_enabled_box[0]:
                    ag = ensure_agent()
                    ag.presentation = pres
                    ag.confirmation = pres  # type: ignore[assignment]
                    ag.interactive = True
                    prior = list(history)
                    result = ag.run(
                        text,
                        history=prior,
                        cancel_flag=cancel_flag,
                        presentation=pres,
                    )
                    if result.termination.reason is TerminationReason.CANCELLED:
                        pres.notify_cancelled()
                        continue
                    history = result.messages
                    ctrl = sess_box[0]
                    if ctrl is not None:
                        try:
                            ctrl.sync_from_agent_result(
                                messages=history,
                                agent=ag,
                                mode="agent",
                                user_text=text,
                            )
                            ctrl.maybe_autosave(ledger=ag.ledger)
                        except Exception as exc:
                            pres.show_error(f"session save: {exc}")
                    _meta_agent(result, pres)
                else:
                    history.append({"role": "user", "content": text})
                    chat_result = client.chat(
                        history,
                        on_token=pres.assistant_fragment,
                        cancel_flag=cancel_flag,
                    )
                    pres.finalize_activity()
                    history.append({"role": "assistant", "content": chat_result.text})
                    _meta_chat(chat_result, pres)
            except KeyboardInterrupt:
                cancel_flag[0] = True
                pres.notify_cancelled()
            except InterruptedError:
                pres.notify_cancelled()
            except (ServerOfflineError, ServerLoadingError) as exc:
                pres.show_error(str(exc))
                pres.set_status("Offline")
            except EmptyResponseError as exc:
                pres.show_error(str(exc))
            except HttpError as exc:
                pres.show_error(str(exc))
            except XsimonError as exc:
                pres.show_error(str(exc))
            finally:
                with pres._lock:
                    pres.state.busy = False
                    if not pres.state.awaiting_confirmation:
                        pres.state.set_status(
                            __import__("xsimon.ui.state", fromlist=["StatusState"]).StatusState.IDLE
                        )
                pres.clear_status()
        return 0

    return ui.run(session)


def _run_plain_loop(
    client: LlamaClient,
    *,
    presentation: PresentationSink,
    stdin: TextIO,
    stdout: TextIO,
    stderr: TextIO,
    input_fn: Callable[[str], str] | None,
    agent_enabled: bool,
    session_controller: object | None = None,
) -> int:
    read = input_fn
    if read is None:

        def _default_input(prompt: str) -> str:
            stdout.write(prompt)
            stdout.flush()
            line = stdin.readline()
            if line == "":
                raise EOFError
            return line.rstrip("\n")

        read = _default_input

    # Wire confirmation into plain presentation when it supports it
    confirm_port = presentation
    if not hasattr(presentation, "request_confirmation"):
        from xsimon.ui.contracts import InputFnConfirmation

        confirm_port = InputFnConfirmation(read)  # type: ignore[assignment]

    agent_enabled_box = [agent_enabled]
    workspace = None
    agent = None
    history: list[dict] = []
    sess_box: list = [session_controller]

    if agent_enabled:
        ws_settings = WorkspaceSettings(
            follow_internal_symlinks=client.config.workspace_settings.follow_internal_symlinks,
            allow_external_reads=False,
        )
        workspace = resolve_workspace(client.config.workspace, settings=ws_settings)
        agent = Agent(
            client,
            workspace,
            tool_mode=client.config.model.tool_mode,
            tool_exposure=getattr(client.config.model, "tool_exposure", "full"),
            profile=getattr(client.config, "profile", "coding"),
            hard_confirm=getattr(client.config, "hard_confirm", True),
            interactive=True,
            confirm_input=read if not hasattr(presentation, "request_confirmation") else None,
            presentation=presentation,
            confirmation=confirm_port if hasattr(confirm_port, "request_confirmation") else None,  # type: ignore[arg-type]
        )
        if sess_box[0] is not None and getattr(sess_box[0], "doc", None) is not None:
            hist = list(
                sess_box[0].doc.working_context or sess_box[0].doc.full_transcript or []
            )
            history = hist if hist else [
                {
                    "role": "system",
                    "content": build_system_prompt(
                        workspace_label=str(workspace.root),
                        workspace=workspace.root,
                        tool_exposure=getattr(
                            client.config.model, "tool_exposure", "full"
                        ),
                        profile=getattr(client.config, "profile", "coding"),
                    ),
                }
            ]
            from xsimon.session_runtime import bind_agent_context

            bind_agent_context(agent, sess_box[0])
            try:
                sess_box[0].apply_to_ui(presentation)
            except Exception:
                pass
        else:
            history = [
                {
                    "role": "system",
                    "content": build_system_prompt(
                        workspace_label=str(workspace.root),
                        workspace=workspace.root,
                        tool_exposure=getattr(
                            client.config.model, "tool_exposure", "full"
                        ),
                        profile=getattr(client.config, "profile", "coding"),
                    ),
                }
            ]
            from xsimon.context import ContextBudget
            from xsimon.session_runtime import (
                bind_agent_context,
                new_controller_for_workspace,
            )

            cfg = client.config
            budget = ContextBudget(
                context_window=cfg.model.context_window,
                max_output_tokens=cfg.model.max_output_tokens,
                emergency_margin=cfg.context.emergency_margin,
                max_input_tokens=cfg.context.max_input_tokens,
                target_input_tokens=cfg.context.target_input_tokens,
                receipt_threshold=cfg.context.receipt_threshold,
                summary_threshold=cfg.context.summary_threshold,
                collapse_threshold=cfg.context.collapse_threshold,
                summary_max_tokens=cfg.context.summary_max_tokens,
                capsule_max_tokens=cfg.context.capsule_max_tokens,
            )
            sess_box[0] = new_controller_for_workspace(
                workspace_path=str(workspace.root),
                workspace_identity=workspace.identity,
                mode="agent",
                model_id=cfg.model.model,
                context_window=cfg.model.context_window,
                tool_mode=cfg.model.tool_mode,
                autosave=cfg.session.autosave,
                budget=budget,
            )
            bind_agent_context(agent, sess_box[0])

    phase = "agent" if agent_enabled else "chat"
    profile = str(getattr(client.config, "profile", "coding") or "coding")
    presentation.show_info(f"xsimon Phase 6 ({phase}) — type /help for commands.")
    if profile == "operator":
        from xsimon.profile import OPERATOR_RISK_BANNER

        presentation.show_info(OPERATOR_RISK_BANNER)
    if hasattr(presentation, "state"):
        try:
            presentation.state.profile = profile  # type: ignore[attr-defined]
        except Exception:
            pass

    try:
        health = client.check_health()
        if health.state is HealthState.OFFLINE:
            presentation.show_error(health.message)
        elif health.state is HealthState.LOADING:
            presentation.show_error(health.message)
        else:
            model = client.config.model.model or (
                health.model_ids[0] if health.model_ids else "(undiscovered)"
            )
            ws = f" workspace={workspace.root}" if workspace else ""
            presentation.show_info(f"Ready. model={model}{ws} profile={profile}")
            if hasattr(presentation, "state"):
                presentation.state.model_label = model  # type: ignore[attr-defined]
                presentation.state.profile = profile  # type: ignore[attr-defined]
    except XsimonError as exc:
        presentation.show_error(str(exc))

    while True:
        try:
            line = read("you> ")
        except EOFError:
            ctrl = sess_box[0]
            if ctrl is not None and getattr(ctrl, "doc", None) and ctrl.doc.dirty:
                try:
                    ctrl.save()
                except Exception:
                    pass
            return 0
        except KeyboardInterrupt:
            presentation.notify_cancelled()
            continue

        text = line.strip()
        if not text:
            continue

        if text.startswith("/"):
            code = _handle_slash(
                text,
                client=client,
                agent=agent if agent_enabled_box[0] else None,
                agent_enabled_box=agent_enabled_box,
                ensure_agent=lambda: agent,  # type: ignore[arg-type,return-value]
                ui=presentation,
                history_holder=[history],
                session_box=sess_box,
            )
            if code is not None:
                if code == 0 and sess_box[0] is not None and sess_box[0].doc.dirty:
                    try:
                        sess_box[0].save()
                    except Exception:
                        pass
                return code
            continue

        presentation.show_user_message(text)
        cancel_flag = [False]
        try:
            if agent_enabled_box[0] and agent is not None:
                if sess_box[0] is not None:
                    sess_box[0].set_busy(True)
                prior = list(history)
                result = agent.run(
                    text,
                    history=prior,
                    cancel_flag=cancel_flag,
                    presentation=presentation,
                )
                presentation.finalize_activity()
                if result.termination.reason is TerminationReason.CANCELLED:
                    presentation.notify_cancelled()
                    if sess_box[0] is not None:
                        sess_box[0].set_busy(False)
                    continue
                history = result.messages
                if sess_box[0] is not None:
                    try:
                        sess_box[0].set_busy(False)
                        sess_box[0].sync_from_agent_result(
                            messages=history,
                            agent=agent,
                            mode="agent",
                            user_text=text,
                        )
                        saved = sess_box[0].maybe_autosave(ledger=agent.ledger)
                        if saved and saved.redactions_applied:
                            presentation.show_info(
                                "Session saved with redaction applied."
                            )
                    except Exception as exc:
                        presentation.show_error(f"session save: {exc}")
                _meta_agent(result, presentation)
            else:
                history.append({"role": "user", "content": text})
                chat_result = client.chat(
                    history,
                    on_token=presentation.assistant_fragment,
                    cancel_flag=cancel_flag,
                )
                presentation.finalize_activity()
                history.append({"role": "assistant", "content": chat_result.text})
                if sess_box[0] is not None:
                    try:
                        sess_box[0].sync_chat_messages(history, mode="chat")
                        sess_box[0].maybe_autosave()
                    except Exception:
                        pass
                _meta_chat(chat_result, presentation)
        except KeyboardInterrupt:
            cancel_flag[0] = True
            presentation.notify_cancelled()
            if sess_box[0] is not None:
                sess_box[0].set_busy(False)
            continue
        except InterruptedError:
            presentation.notify_cancelled()
            continue
        except (ServerOfflineError, ServerLoadingError) as exc:
            presentation.show_error(str(exc))
            continue
        except EmptyResponseError as exc:
            presentation.show_error(str(exc))
            continue
        except HttpError as exc:
            presentation.show_error(str(exc))
            continue
        except XsimonError as exc:
            presentation.show_error(str(exc))
            continue


def _handle_slash(
    text: str,
    *,
    client: LlamaClient,
    agent: Agent | None,
    agent_enabled_box: list[bool],
    ensure_agent: Callable[[], Agent | None],
    ui: PresentationSink,
    history_holder: list,
    session_box: list | None = None,
) -> int | None:
    """Return exit code if quitting, else None."""
    parts = text.split()
    cmd = parts[0].lower()
    if cmd in {"/quit", "/exit", "/q"}:
        return 0
    if cmd == "/help":
        ui.show_info(HELP_TEXT.rstrip("\n"))
        ui.show_info(shortcuts_help())
        return None
    if cmd == "/health":
        try:
            ui.show_info(format_health(client))
        except XsimonError as exc:
            ui.show_error(str(exc))
        return None
    if cmd == "/diff":
        if agent is None:
            ui.show_error("No agent session; /diff unavailable.")
            return None
        diff = agent.mutations.latest_diff_text()
        if not diff:
            ui.show_info("No pending or recorded mutation diff.")
        else:
            ui.show_info(diff)
        return None
    if cmd == "/undo":
        if agent is None:
            ui.show_error("No agent session; /undo unavailable.")
            return None
        # After resume, process-lifetime undo snapshots are not available
        if session_box and session_box[0] is not None:
            # If journal empty but receipts exist, explain contract
            if agent is not None and not agent.mutations.journal:
                ui.show_info(
                    "No resumable undo snapshot in this process. "
                    "Mutation receipts may still list prior changes."
                )
                return None
        outcome = agent.mutations.undo_latest()
        ui.show_info(str(outcome.get("summary", outcome)))
        if outcome.get("reverse_diff"):
            ui.show_info(outcome["reverse_diff"])
        if not outcome.get("ok"):
            ui.show_error(f"error_code={outcome.get('error_code')}")
        return None
    if cmd == "/save":
        if not session_box or session_box[0] is None:
            ui.show_error("No session controller active.")
            return None
        try:
            ledger = agent.ledger if agent is not None else None
            if history_holder and history_holder[0] is not None and agent is not None:
                session_box[0].sync_from_agent_result(
                    messages=history_holder[0],
                    agent=agent,
                    mode="agent" if agent_enabled_box[0] else "chat",
                )
            saved = session_box[0].save(ledger=ledger, force=False)
            msg = f"Session saved: {saved.session_id}"
            if saved.redactions_applied:
                msg += " (redaction applied)"
            ui.show_info(msg)
        except RuntimeError as exc:
            ui.show_error(str(exc))
        except Exception as exc:
            ui.show_error(f"Save failed: {exc}")
        return None
    if cmd == "/sessions":
        from xsimon.session import SessionStore

        store = SessionStore()
        ui.show_info(store.format_listing())
        return None
    if cmd == "/compact":
        if not session_box or session_box[0] is None:
            ui.show_error("No session controller active.")
            return None
        try:
            tools = None
            if agent is not None and agent_enabled_box[0]:
                tools = agent.registry.openai_tools(
                    exposure=getattr(agent, "tool_exposure", None)
                )
            stats = session_box[0].compact(tools=tools)
            ui.show_info(
                f"Compacted working context: tier={stats['tier']} "
                f"tokens {stats['before_tokens']}→{stats['after_tokens']}"
            )
            if session_box[0].autosave:
                session_box[0].save(
                    ledger=agent.ledger if agent is not None else None
                )
                ui.show_info(f"Session saved: {session_box[0].session_id}")
        except Exception as exc:
            ui.show_error(f"Compact failed: {exc}")
        return None
    if cmd == "/mode":
        if len(parts) == 1:
            ui.show_info(f"mode: {'agent' if agent_enabled_box[0] else 'chat'}")
            return None
        arg = parts[1].lower()
        if arg in {"agent", "a"}:
            agent_enabled_box[0] = True
            ensure_agent()
            ui.show_info("Mode: agent")
        elif arg in {"chat", "c", "no-agent", "plain"}:
            agent_enabled_box[0] = False
            ui.show_info("Mode: chat")
        else:
            ui.show_error("Usage: /mode [agent|chat]")
        if hasattr(ui, "state"):
            ui.state.mode = "agent" if agent_enabled_box[0] else "chat"  # type: ignore[attr-defined]
        return None
    if cmd == "/theme":
        from xsimon.ui.theme import list_themes

        if len(parts) == 1:
            current = getattr(getattr(ui, "state", None), "theme_id", None) or getattr(
                getattr(ui, "prefs", None), "theme", "xsimon"
            )
            ui.show_info(f"theme: {current}  (available: {', '.join(list_themes())})")
            return None
        arg = parts[1].lower()
        if arg == "list":
            ui.show_info("themes: " + ", ".join(list_themes()))
            return None
        if arg not in set(list_themes()):
            ui.show_error("Usage: /theme [list|xsimon|system|mono]")
            return None
        if hasattr(ui, "set_theme"):
            tid = ui.set_theme(arg)  # type: ignore[attr-defined]
            ui.show_info(f"theme: {tid}")
        else:
            ui.show_info(f"theme: {arg} (plain mode — limited styling)")
        return None
    if cmd == "/density":
        if len(parts) < 2 or parts[1].lower() not in {"compact", "comfortable"}:
            current = getattr(getattr(ui, "state", None), "density", "comfortable")
            ui.show_info(f"density: {current}  (compact|comfortable)")
            return None
        dens = parts[1].lower()
        if hasattr(ui, "set_density"):
            ui.set_density(dens)  # type: ignore[attr-defined]
        elif hasattr(ui, "state"):
            ui.state.density = dens  # type: ignore[attr-defined]
        ui.show_info(f"density: {dens}")
        return None
    if cmd == "/status":
        lines = [
            f"mode: {'agent' if agent_enabled_box[0] else 'chat'}",
            f"model: {client.config.model.model or '(undiscovered)'}",
            f"base_url: {client.config.model.base_url}",
            f"tool_mode: {client.config.model.tool_mode}",
            f"workspace: {client.config.workspace or '(cwd)'}",
        ]
        st = getattr(ui, "state", None)
        if st is not None:
            lines.append(f"theme: {getattr(st, 'theme_id', 'xsimon')}")
            lines.append(f"density: {getattr(st, 'density', 'comfortable')}")
            lines.append(f"ui_status: {getattr(st, 'status', '')}")
        if session_box and session_box[0] is not None:
            doc = getattr(session_box[0], "doc", None)
            if doc is not None:
                lines.append(f"session: {getattr(doc, 'session_id', '')}")
        try:
            lines.append(format_health(client))
        except XsimonError as exc:
            lines.append(f"health: {exc}")
        ui.show_info("\n".join(lines))
        return None
    ui.show_error(f"Unknown command: {cmd}. Type /help.")
    return None


def _publish_turn_meta(parts: list[str], ui: PresentationSink) -> None:
    """Per-turn telemetry belongs on the status bar, not in the transcript.

    Elapsed time and round/tool counts are ephemeral turn state rather than
    something that happened. As a transcript cell it was an orphan sitting at
    the left margin — the only non-speaker line outside the turn's own block —
    restating what the footer already tracks. The footer shows it while idle and
    :meth:`UIState.set_status` drops it the moment the next turn starts.
    """
    if parts:
        ui.set_status(StatusState.IDLE.value, turn=" · ".join(parts))


def _meta_chat(result: object, ui: PresentationSink) -> None:
    usage = getattr(result, "usage", None)
    elapsed = getattr(result, "elapsed_seconds", None)
    parts: list[str] = []
    if elapsed is not None:
        parts.append(f"{elapsed:.2f}s")
    if usage is not None:
        pt = getattr(usage, "prompt_tokens", None)
        ct = getattr(usage, "completion_tokens", None)
        tt = getattr(usage, "total_tokens", None)
        if tt is not None:
            parts.append(f"{tt} tokens")
        elif pt is not None or ct is not None:
            parts.append(f"{pt or 0}+{ct or 0} tokens")
    _publish_turn_meta(parts, ui)


def _meta_agent(result: object, ui: PresentationSink) -> None:
    elapsed = getattr(result, "elapsed_seconds", None)
    term = getattr(result, "termination", None)
    parts: list[str] = []
    if elapsed is not None:
        parts.append(f"{elapsed:.2f}s")
    parts.extend(agent_meta_detail(term))
    _publish_turn_meta(parts, ui)


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def agent_meta_detail(term: object) -> list[str]:
    """Round/tool/reason detail, omitted when it carries no information.

    A plain chat reply is always one round with no tools and a clean
    termination; reporting that after every turn is noise. Detail is kept when
    tools actually ran, when the loop took more than one round, or when the turn
    ended abnormally.
    """
    if term is None:
        return []
    rounds = getattr(term, "rounds", 0) or 0
    tools = getattr(term, "tool_calls_executed", 0) or 0
    reason = getattr(term, "reason", None)
    reason_value = getattr(reason, "value", "") or ""
    completed = reason_value == TerminationReason.COMPLETED.value
    if completed and tools == 0 and rounds <= 1:
        return []
    detail = [_plural(rounds, "round"), _plural(tools, "tool")]
    if not completed:
        detail.append(reason_value)
    return detail


# Back-compat helpers used by older tests
def _write_token(stream: TextIO, chunk: str) -> None:
    stream.write(chunk)
    stream.flush()
