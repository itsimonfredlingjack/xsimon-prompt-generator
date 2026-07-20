"""Console entry point for the xsimon CLI."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from xsimon import __version__
from xsimon.agent import Agent, resolve_workspace
from xsimon.client import HealthState, LlamaClient
from xsimon.config import load_config
from xsimon.errors import (
    ConfigError,
    EmptyResponseError,
    HttpError,
    ServerLoadingError,
    ServerOfflineError,
    XsimonError,
)
from xsimon.exit_codes import (
    EMPTY_RESPONSE,
    GENERAL_ERROR,
    HTTP_ERROR,
    INTERRUPTED,
    PENDING_CONFIRMATION,
    SERVER_LOADING,
    SERVER_OFFLINE,
    SUCCESS,
    USAGE_ERROR,
)
from xsimon.protocol import TerminationReason
from xsimon.repl import run_repl
from xsimon.ui.plain import PlainPresentation
from xsimon.ui.selection import VALID_UI_MODES, resolve_ui_mode
from xsimon.workspace import WorkspaceSettings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xsimon",
        description=(
            "xsimon Signal Console — local llama.cpp agent with interactive "
            "terminal workspace"
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"xsimon {__version__}",
    )
    parser.add_argument(
        "-p",
        "--prompt",
        dest="prompt",
        metavar="TEXT",
        help="One-shot prompt (non-interactive). Streams the reply to stdout.",
    )
    parser.add_argument(
        "--health",
        action="store_true",
        help="Check local llama.cpp server health and exit.",
    )
    parser.add_argument(
        "--base-url",
        dest="base_url",
        help="OpenAI-compatible base URL (default: http://localhost:8000/v1).",
    )
    parser.add_argument(
        "--api-key",
        dest="api_key",
        help="API key sent as Bearer token (default: local).",
    )
    parser.add_argument(
        "--model",
        dest="model",
        help="Model id override. Empty/default discovers via /v1/models.",
    )
    parser.add_argument(
        "--temperature",
        dest="temperature",
        type=float,
        help="Sampling temperature.",
    )
    parser.add_argument(
        "--max-output-tokens",
        dest="max_output_tokens",
        type=int,
        help="Maximum completion tokens.",
    )
    parser.add_argument(
        "--timeout",
        dest="request_timeout_seconds",
        type=float,
        help="HTTP request timeout in seconds.",
    )
    parser.add_argument(
        "--max-retries",
        dest="max_retries",
        type=int,
        help="Retries before any visible output (default: 2).",
    )
    parser.add_argument(
        "--tool-mode",
        dest="tool_mode",
        choices=["native", "fallback", "native_with_fallback"],
        help="Tool protocol: native, fallback, or native_with_fallback (default).",
    )
    parser.add_argument(
        "--tool-exposure",
        dest="tool_exposure",
        choices=["full", "explore", "edit", "write", "verify", "read_only"],
        help=(
            "Model-facing tool schemas: full (default), explore, edit, write, "
            "verify, or read_only. Backend tools remain registered."
        ),
    )
    parser.add_argument(
        "--profile",
        dest="profile",
        choices=["coding", "operator"],
        default=None,
        help=(
            "Execution profile: coding (default, safe allowlist) or operator "
            "(unrestricted host shell + harness inspect→act→verify loop)."
        ),
    )
    parser.add_argument(
        "--no-hard-confirm",
        dest="hard_confirm",
        action="store_false",
        default=None,
        help=(
            "Disable HARD-CONFIRM tier only (sudo/wipe/reboot run without prompt). "
            "Still logs risk.yolo. Prefer leaving hard-confirm on."
        ),
    )
    parser.add_argument(
        "--workspace",
        dest="workspace",
        type=Path,
        help="Canonical workspace root for tools (default: cwd).",
    )
    parser.add_argument(
        "--no-agent",
        dest="no_agent",
        action="store_true",
        help="Disable the agent loop and use plain text chat.",
    )
    parser.add_argument(
        "--ui",
        dest="ui_mode",
        choices=sorted(VALID_UI_MODES),
        default=None,
        help="Terminal UI mode: auto (default), interactive, or plain.",
    )
    parser.add_argument(
        "--theme",
        dest="ui_theme",
        choices=["xsimon", "system", "mono"],
        default=None,
        help="Signal Console theme: xsimon (default), system, or mono.",
    )
    parser.add_argument(
        "--density",
        dest="ui_density",
        choices=["compact", "comfortable"],
        default=None,
        help="UI density: comfortable (default) or compact.",
    )
    parser.add_argument(
        "--animations",
        dest="animations",
        choices=["auto", "on", "off"],
        default=None,
        help="UI animations: auto (default), on, or off.",
    )
    parser.add_argument(
        "--alternate-screen",
        dest="alternate_screen",
        choices=["auto", "always", "never"],
        default=None,
        help="Alternate screen: auto (default), always, or never.",
    )
    parser.add_argument(
        "--charset",
        dest="charset",
        choices=["auto", "unicode", "ascii"],
        default=None,
        help="Mascot/UI charset: auto (default), unicode, or ascii.",
    )
    parser.add_argument(
        "--sandbox",
        dest="sandbox_mode",
        choices=["auto", "required", "off"],
        default=None,
        help="OS isolation for approved shell commands: auto (default), required, or off.",
    )
    parser.add_argument(
        "--sandbox-backend",
        dest="sandbox_backend",
        choices=["auto", "bwrap", "docker", "none"],
        default=None,
        help="Sandbox backend preference: auto (default), bwrap, docker, or none.",
    )
    parser.add_argument(
        "--resume",
        dest="resume",
        metavar="SESSION_ID",
        help="Resume a saved local session by ID.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=["sessions"],
        help="Subcommand: sessions — list local sessions.",
    )
    return parser


def _cli_overrides(args: argparse.Namespace) -> dict:
    mapping = {
        "base_url": args.base_url,
        "api_key": args.api_key,
        "model": args.model,
        "temperature": args.temperature,
        "max_output_tokens": args.max_output_tokens,
        "request_timeout_seconds": args.request_timeout_seconds,
        "max_retries": args.max_retries,
        "tool_mode": args.tool_mode,
        "tool_exposure": getattr(args, "tool_exposure", None),
        "profile": getattr(args, "profile", None),
        "hard_confirm": getattr(args, "hard_confirm", None),
        "sandbox_mode": getattr(args, "sandbox_mode", None),
        "sandbox_backend": getattr(args, "sandbox_backend", None),
        "ui_theme": getattr(args, "ui_theme", None),
        "ui_density": getattr(args, "ui_density", None),
        "animations": getattr(args, "animations", None),
        "alternate_screen": getattr(args, "alternate_screen", None),
        "charset": getattr(args, "charset", None),
    }
    return {k: v for k, v in mapping.items() if v is not None}


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return SUCCESS
        return int(code) if isinstance(code, int) else USAGE_ERROR

    try:
        config = load_config(
            cli_overrides=_cli_overrides(args),
            workspace=args.workspace.resolve() if args.workspace else None,
        )
    except ConfigError as exc:
        # Bootstrap: no renderer yet
        print(f"error: {exc}", file=sys.stderr)
        return USAGE_ERROR

    # UI mode: CLI > config > auto
    ui_requested = args.ui_mode or getattr(config, "ui_mode", None) or "auto"
    if ui_requested not in VALID_UI_MODES:
        print(
            f"error: invalid UI mode {ui_requested!r}; "
            f"expected one of {sorted(VALID_UI_MODES)}",
            file=sys.stderr,
        )
        return USAGE_ERROR

    # Default workspace for tools: explicit config workspace or cwd
    if config.workspace is None:
        from dataclasses import replace

        config = replace(config, workspace=Path.cwd().resolve())

    try:
        with LlamaClient(config) as client:
            if getattr(args, "command", None) == "sessions":
                return _cmd_sessions(config)
            if args.health:
                return _cmd_health(client)
            if args.prompt is not None:
                if args.no_agent:
                    return _cmd_oneshot_plain(client, args.prompt, ui_mode=ui_requested)
                return _cmd_oneshot_agent(client, args.prompt, ui_mode=ui_requested)
            session_controller = None
            if getattr(args, "resume", None):
                session_controller = _load_resume(args.resume, config, client)
                if session_controller is None:
                    return USAGE_ERROR
            return run_repl(
                client,
                agent_enabled=not args.no_agent,
                ui_mode=ui_requested,
                session_controller=session_controller,
            )
    except KeyboardInterrupt:
        print("\n(interrupted)", file=sys.stderr)
        return INTERRUPTED
    except ServerOfflineError as exc:
        print(str(exc), file=sys.stderr)
        return SERVER_OFFLINE
    except ServerLoadingError as exc:
        print(str(exc), file=sys.stderr)
        return SERVER_LOADING
    except EmptyResponseError as exc:
        print(str(exc), file=sys.stderr)
        return EMPTY_RESPONSE
    except HttpError as exc:
        print(str(exc), file=sys.stderr)
        return HTTP_ERROR
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return USAGE_ERROR
    except XsimonError as exc:
        print(str(exc), file=sys.stderr)
        return getattr(exc, "exit_code", GENERAL_ERROR)
    except Exception as exc:  # noqa: BLE001 — top-level guard
        print(f"error: {exc}", file=sys.stderr)
        return GENERAL_ERROR


def _cmd_sessions(config) -> int:
    from xsimon.session import SessionStore

    store = SessionStore(
        max_file_bytes=getattr(config.session, "max_file_bytes", 8 * 1024 * 1024)
    )
    print(store.format_listing())
    return SUCCESS


def _load_resume(session_id: str, config, client: LlamaClient):
    from xsimon.context import ContextBudget, TokenCounter
    from xsimon.session import (
        SessionCorruptError,
        SessionError,
        SessionIncompatibleError,
        SessionStore,
    )
    from xsimon.session_runtime import SessionController

    store = SessionStore(max_file_bytes=config.session.max_file_bytes)
    try:
        doc = store.load(session_id)
    except SessionIncompatibleError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return None
    except SessionCorruptError as exc:
        print(f"error: corrupt session: {exc}", file=sys.stderr)
        return None
    except SessionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return None

    # Workspace revalidation
    ws_path = (doc.workspace or {}).get("path")
    if ws_path:
        from pathlib import Path as P

        if not P(ws_path).exists():
            print(
                f"warning: session workspace missing: {ws_path}",
                file=sys.stderr,
            )
        stored_id = (doc.workspace or {}).get("identity")
        # Compare with current if possible
        try:
            from xsimon.agent import resolve_workspace
            from xsimon.workspace import WorkspaceSettings

            ws_settings = WorkspaceSettings(
                follow_internal_symlinks=config.workspace_settings.follow_internal_symlinks,
                allow_external_reads=False,
            )
            current = resolve_workspace(config.workspace or P(ws_path), settings=ws_settings)
            if stored_id and current.identity != stored_id:
                print(
                    "warning: workspace identity changed since session was saved; "
                    "pending actions require full revalidation.",
                    file=sys.stderr,
                )
        except Exception as exc:
            print(f"warning: workspace revalidation: {exc}", file=sys.stderr)

    # Model metadata change warnings
    mm = doc.model_metadata or {}
    if mm.get("model") and config.model.model and mm.get("model") != config.model.model:
        print(
            f"warning: model changed ({mm.get('model')} → {config.model.model})",
            file=sys.stderr,
        )
    if mm.get("context_window") and int(mm["context_window"]) != config.model.context_window:
        print(
            f"warning: context window changed "
            f"({mm.get('context_window')} → {config.model.context_window})",
            file=sys.stderr,
        )

    # Grants / confirmation IDs never restored as authority
    if doc.pending_action:
        print(
            "warning: pending action loaded as revalidation-only; "
            "no automatic execution.",
            file=sys.stderr,
        )

    budget = ContextBudget(
        context_window=config.model.context_window,
        max_output_tokens=config.model.max_output_tokens,
        emergency_margin=config.context.emergency_margin,
        max_input_tokens=config.context.max_input_tokens,
        target_input_tokens=config.context.target_input_tokens,
        receipt_threshold=config.context.receipt_threshold,
        summary_threshold=config.context.summary_threshold,
        collapse_threshold=config.context.collapse_threshold,
        summary_max_tokens=config.context.summary_max_tokens,
        capsule_max_tokens=config.context.capsule_max_tokens,
    )
    ctrl = SessionController(
        store,
        doc,
        autosave=config.session.autosave,
        budget=budget,
        token_counter=TokenCounter(tokenize_fn=client.tokenize),
    )
    print(f"Resumed session {doc.session_id}", file=sys.stderr)
    return ctrl


def _cmd_health(client: LlamaClient) -> int:
    result = client.check_health()
    lines = [f"status: {result.state.value}", result.message]
    if result.model_ids:
        lines.append("models: " + ", ".join(result.model_ids))
    # Safe runtime context reporting (no secrets)
    if result.state is HealthState.READY:
        try:
            from xsimon.context import ContextBudget, resolve_effective_budget

            runtime = client.discover_runtime_capabilities()
            configured = ContextBudget(
                context_window=client.config.model.context_window,
                max_output_tokens=client.config.model.max_output_tokens,
                emergency_margin=client.config.context.emergency_margin,
                max_input_tokens=client.config.context.max_input_tokens,
                target_input_tokens=client.config.context.target_input_tokens,
                receipt_threshold=client.config.context.receipt_threshold,
                summary_threshold=client.config.context.summary_threshold,
                collapse_threshold=client.config.context.collapse_threshold,
            )
            effective = resolve_effective_budget(configured, runtime)
            lines.append("")
            lines.extend(effective.format_status_lines())
        except Exception as exc:  # noqa: BLE001
            lines.append(f"context: (unavailable: {exc})")
    # Sandbox status (optional isolation; does not fail health when unavailable)
    try:
        from xsimon.sandbox import format_sandbox_status

        sbx = getattr(client.config, "sandbox", None)
        mode = getattr(sbx, "mode", "auto") if sbx else "auto"
        backend = getattr(sbx, "backend", "auto") if sbx else "auto"
        lines.append("")
        lines.extend(format_sandbox_status(mode=mode, backend_pref=backend))
    except Exception as exc:  # noqa: BLE001
        lines.append(f"sandbox: (unavailable: {exc})")
    print("\n".join(lines))
    if result.state is HealthState.READY:
        return SUCCESS
    if result.state is HealthState.LOADING:
        return SERVER_LOADING
    return SERVER_OFFLINE


def _cmd_oneshot_plain(
    client: LlamaClient, prompt: str, *, ui_mode: str = "auto"
) -> int:
    if not prompt.strip():
        print("error: prompt must not be empty", file=sys.stderr)
        return USAGE_ERROR

    health = client.check_health()
    if health.state is HealthState.OFFLINE:
        print(health.message, file=sys.stderr)
        return SERVER_OFFLINE
    if health.state is HealthState.LOADING:
        print(health.message, file=sys.stderr)
        return SERVER_LOADING

    ui = PlainPresentation(mode="chat", model_label=client.config.model.model or "")
    messages = [{"role": "user", "content": prompt}]
    try:
        result = client.chat(
            messages,
            on_token=ui.assistant_fragment,
        )
    except KeyboardInterrupt:
        ui.notify_cancelled()
        return INTERRUPTED

    ui.finalize_activity()
    _print_meta_via_ui(ui, result.elapsed_seconds, result.usage)
    return SUCCESS


def _cmd_oneshot_agent(
    client: LlamaClient, prompt: str, *, ui_mode: str = "auto"
) -> int:
    if not prompt.strip():
        print("error: prompt must not be empty", file=sys.stderr)
        return USAGE_ERROR

    health = client.check_health()
    if health.state is HealthState.OFFLINE:
        print(health.message, file=sys.stderr)
        return SERVER_OFFLINE
    if health.state is HealthState.LOADING:
        print(health.message, file=sys.stderr)
        return SERVER_LOADING

    # One-shot defaults to plain rendering
    _ = resolve_ui_mode(ui_mode, oneshot=True)
    ui = PlainPresentation(
        mode="agent",
        model_label=client.config.model.model or "",
    )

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
        interactive=sys.stdin.isatty(),
        presentation=ui,
        confirmation=ui,
    )
    cancel_flag = [False]
    try:
        result = agent.run(
            prompt,
            cancel_flag=cancel_flag,
            presentation=ui,
        )
    except KeyboardInterrupt:
        ui.notify_cancelled()
        return INTERRUPTED

    ui.finalize_activity()
    if result.termination.reason is TerminationReason.MODEL_UNAVAILABLE:
        ui.show_error(result.termination.message)
        return SERVER_OFFLINE
    if result.termination.reason is TerminationReason.CANCELLED:
        return INTERRUPTED
    if result.termination.reason is TerminationReason.MODEL_ERROR:
        ui.show_error(result.termination.message)
        return HTTP_ERROR
    if result.termination.reason is TerminationReason.INTERNAL_ERROR:
        ui.show_error(result.termination.message)
        return GENERAL_ERROR
    if result.termination.reason is TerminationReason.PENDING_CONFIRMATION:
        ui.show_error(result.termination.message)
        return PENDING_CONFIRMATION

    meta_parts = [
        f"{result.elapsed_seconds:.2f}s",
        f"rounds={result.termination.rounds}",
        f"tools={result.termination.tool_calls_executed}",
        result.termination.reason.value,
    ]
    ui.show_info(" · ".join(meta_parts))
    return SUCCESS


def _print_meta_via_ui(
    ui: PlainPresentation, elapsed: float | None, usage: object | None
) -> None:
    meta_parts: list[str] = []
    if elapsed is not None:
        meta_parts.append(f"{elapsed:.2f}s")
    if usage is not None:
        tt = getattr(usage, "total_tokens", None)
        pt = getattr(usage, "prompt_tokens", None)
        ct = getattr(usage, "completion_tokens", None)
        if tt is not None:
            meta_parts.append(f"tokens={tt}")
        elif pt is not None or ct is not None:
            meta_parts.append(f"tokens={(pt or 0)}+{(ct or 0)}")
    if meta_parts:
        ui.show_info(" · ".join(meta_parts))


if __name__ == "__main__":
    raise SystemExit(main())
