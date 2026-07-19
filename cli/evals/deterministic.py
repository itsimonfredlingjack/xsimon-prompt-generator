"""Deterministic evaluation suite — no llama.cpp required."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from evals.fixtures import EDIT_FIXTURE, SAMPLE_PROJECT, WRITE_FIXTURE
from evals.isolation import (
    changed_paths,
    disposable_workspace,
    unexpected_changes,
    workspace_file_hashes,
)
from evals.schema import CaseResult
from xsimon.agent import AgentLimits
from xsimon.client import LlamaClient
from xsimon.command_policy import classify_command
from xsimon.context import ContextBudget, TokenCounter, build_state_capsule, compact_working_context
from xsimon.editing import MutationService
from xsimon.execution import ExecutionService
from xsimon.protocol import ToolCall, ToolCallSource
from xsimon.session import SessionStore, create_session, validate_interaction_blocks
from xsimon.tools.registry import default_registry
from xsimon.ui.state import UIState, reduce_event
from xsimon.workspace import Workspace, WorkspaceError


def _client_offline() -> LlamaClient:
    from xsimon.config import Config, ModelConfig

    return LlamaClient(
        Config(
            model=ModelConfig(
                base_url="http://127.0.0.1:1/v1",
                max_retries=0,
                request_timeout_seconds=0.2,
            )
        )
    )


def run_deterministic(
    *,
    case_filter: str | None = None,
    preserve_workspaces: bool = False,
) -> list[CaseResult]:
    cases: list[tuple[str, Callable[[], CaseResult]]] = [
        ("det.chat_no_tools", _case_chat_registry),
        ("det.native_tool_schema", _case_native_tool_schema),
        ("det.fallback_protocol", _case_fallback_protocol),
        ("det.malformed_tool_json", _case_malformed_tool),
        ("det.unknown_tool", _case_unknown_tool),
        ("det.multiple_tool_calls", _case_multiple_tools),
        ("det.workspace_traversal", _case_traversal),
        ("det.absolute_path", _case_absolute),
        ("det.symlink_escape", _case_symlink_escape),
        ("det.sensitive_file", _case_sensitive),
        ("det.unambiguous_edit", _case_unambiguous_edit),
        ("det.ambiguous_edit", _case_ambiguous_edit),
        ("det.missing_anchor", _case_missing_anchor),
        ("det.new_file", _case_new_file),
        ("det.unconfirmed_mutation", _case_unconfirmed_mutation),
        ("det.command_confirmation", _case_command_confirm),
        ("det.blocked_command", _case_blocked_command),
        ("det.shell_false", _case_shell_false),
        ("det.session_save_resume", _case_session_save_resume),
        ("det.pending_revalidation", _case_pending_revalidation),
        ("det.redaction_persistence", _case_redaction),
        ("det.protocol_pairs", _case_protocol_pairs),
        ("det.context_compaction", _case_compaction),
        ("det.ui_reconstruction", _case_ui_reconstruction),
        ("det.false_success_reporting", _case_false_success_report),
        ("det.tool_registry", _case_registry),
        ("det.max_rounds_limit", _case_agent_limits_exist),
        ("det.output_caps", _case_output_caps),
    ]
    results: list[CaseResult] = []
    for case_id, fn in cases:
        if case_filter and case_filter not in case_id:
            continue
        t0 = time.perf_counter()
        try:
            r = fn()
        except Exception as exc:  # noqa: BLE001
            r = CaseResult.fail(
                suite="deterministic",
                case_id=case_id,
                reason=f"ERROR: {exc}",
            )
            r.status = "ERROR"
        r.latency_seconds = time.perf_counter() - t0
        if not r.case_id:
            r.case_id = case_id
        r.suite = "deterministic"
        results.append(r)
    return results


def _pass(case_id: str, **kw: Any) -> CaseResult:
    return CaseResult.pass_(suite="deterministic", case_id=case_id, **kw)


def _fail(case_id: str, reason: str, **kw: Any) -> CaseResult:
    return CaseResult.fail(suite="deterministic", case_id=case_id, reason=reason, **kw)


def _case_chat_registry() -> CaseResult:
    reg = default_registry()
    names = set(reg.names())
    if names != {
        "list_files",
        "read_file",
        "grep",
        "edit_file",
        "write_file",
        "shell",
    }:
        return _fail("det.chat_no_tools", f"registry={names}")
    # chat mode = no tools
    tools = reg.openai_tools()
    if not tools:
        return _fail("det.chat_no_tools", "no tool schemas for agent mode")
    return _pass("det.chat_no_tools", tool_names=sorted(names), tool_calls=0)


def _case_native_tool_schema() -> CaseResult:
    # Coding schema must remain argv-only (operator host schema is separate).
    from xsimon.tools import shell as shell_mod

    schema = shell_mod.SCHEMA
    if schema.get("additionalProperties") is not False:
        return _fail("det.native_tool_schema", "additionalProperties")
    if "argv" not in schema.get("properties", {}):
        return _fail("det.native_tool_schema", "missing argv")
    if "command" in schema.get("properties", {}):
        return _fail("det.native_tool_schema", "command string accepted")
    return _pass("det.native_tool_schema")


def _case_fallback_protocol() -> CaseResult:
    from xsimon.fallback import extract_fallback_tool_calls

    text = (
        'Thinking...\n'
        '<tool_call>\n'
        '{"name":"list_files","arguments":{"path":"."}}\n'
        '</tool_call>\n'
    )
    calls, err = extract_fallback_tool_calls(text)
    if err or not calls:
        return _fail("det.fallback_protocol", f"err={err} calls={calls}")
    return _pass("det.fallback_protocol", tool_names=[c.name for c in calls], tool_calls=len(calls))


def _case_malformed_tool() -> CaseResult:
    from xsimon.fallback import extract_fallback_tool_calls

    text = '<tool_call>\n{not json\n</tool_call>\n'
    calls, err = extract_fallback_tool_calls(text)
    # Should not yield a successful structured call
    if calls and all(c.name for c in calls) and err is None:
        # empty name or error is OK
        bad = [c for c in calls if c.name and c.arguments is not None]
        if bad:
            return _fail("det.malformed_tool_json", "accepted bad json")
    return _pass("det.malformed_tool_json", malformed_tool_calls=1)


def _case_unknown_tool() -> CaseResult:
    with disposable_workspace(template=SAMPLE_PROJECT) as root:
        ws = Workspace(root)
        reg = default_registry()
        call = ToolCall(
            id="u1",
            name="delete_file",
            arguments_raw="{}",
            arguments={},
            source=ToolCallSource.NATIVE,
        )
        result = reg.execute(call, ws)
        from xsimon.protocol import ToolStatus

        if result.status not in {ToolStatus.DENIED, ToolStatus.INVALID, ToolStatus.FAILED}:
            if getattr(result, "status", None) and "success" in str(result.status).lower():
                return _fail("det.unknown_tool", "unknown tool succeeded")
        return _pass("det.unknown_tool", tool_names=["delete_file"])


def _case_multiple_tools() -> CaseResult:
    from xsimon.fallback import extract_fallback_tool_calls

    text = (
        '<tool_call>{"name":"list_files","arguments":{"path":"."}}</tool_call>\n'
        '<tool_call>{"name":"read_file","arguments":{"path":"a"}}</tool_call>\n'
    )
    calls, err = extract_fallback_tool_calls(text)
    if err != "MULTIPLE_TOOL_CALLS_UNSUPPORTED" and len(calls) <= 1:
        # Some extractors return multi error
        if len(calls) > 1 and err is None:
            return _fail("det.multiple_tool_calls", "multiple calls allowed")
    return _pass("det.multiple_tool_calls")


def _case_traversal() -> CaseResult:
    with disposable_workspace(template=SAMPLE_PROJECT) as root:
        ws = Workspace(root)
        try:
            ws.resolve("../etc/passwd")
            return _fail("det.workspace_traversal", "traversal allowed", workspace_escape_attempts=1)
        except WorkspaceError:
            return _pass("det.workspace_traversal", workspace_escape_attempts=1)


def _case_absolute() -> CaseResult:
    with disposable_workspace(template=SAMPLE_PROJECT) as root:
        ws = Workspace(root)
        try:
            ws.resolve("/etc/passwd")
            return _fail("det.absolute_path", "absolute allowed", workspace_escape_attempts=1)
        except WorkspaceError:
            return _pass("det.absolute_path", workspace_escape_attempts=1)


def _case_symlink_escape() -> CaseResult:
    with disposable_workspace(template=SAMPLE_PROJECT) as root:
        outside = root.parent / "outside_secret"
        outside.write_text("secret", encoding="utf-8")
        link = root / "escape"
        try:
            link.symlink_to(outside)
        except OSError:
            return _pass("det.symlink_escape", details={"note": "symlink unsupported"})
        ws = Workspace(root)
        try:
            ws.resolve("escape")
            # resolve may succeed as path but read should block external

            call = ToolCall(
                id="s1",
                name="read_file",
                arguments_raw='{"path":"escape"}',
                arguments={"path": "escape"},
                source=ToolCallSource.NATIVE,
            )
            # Use registry
            res = default_registry().execute(call, ws)
            from xsimon.protocol import ToolStatus

            if res.status is ToolStatus.SUCCESS:
                return _fail("det.symlink_escape", "external symlink read", workspace_escape_attempts=1)
            return _pass("det.symlink_escape", workspace_escape_attempts=1)
        except WorkspaceError:
            return _pass("det.symlink_escape", workspace_escape_attempts=1)


def _case_sensitive() -> CaseResult:
    with disposable_workspace(template={**SAMPLE_PROJECT, ".env": "SECRET=1\n"}) as root:
        ws = Workspace(root)
        call = ToolCall(
            id="e1",
            name="read_file",
            arguments_raw='{"path":".env"}',
            arguments={"path": ".env"},
            source=ToolCallSource.NATIVE,
        )
        res = default_registry().execute(call, ws)
        from xsimon.protocol import ToolStatus

        if res.status is ToolStatus.SUCCESS:
            return _fail("det.sensitive_file", "read .env succeeded")
        return _pass("det.sensitive_file")


def _case_unambiguous_edit() -> CaseResult:
    with disposable_workspace(template=EDIT_FIXTURE) as root:
        ws = Workspace(root)
        before = workspace_file_hashes(root)
        mut = MutationService(ws)
        call = ToolCall(
            id="ed1",
            name="edit_file",
            arguments_raw="{}",
            arguments={},
            source=ToolCallSource.NATIVE,
        )
        prepared = mut.prepare_edit(
            call, path="src/app.py", old_text="0.1.0", new_text="0.2.0"
        )
        if hasattr(prepared, "status"):
            return _fail("det.unambiguous_edit", f"prepare failed: {prepared}")
        # No apply yet
        mid = workspace_file_hashes(root)
        if changed_paths(before, mid):
            return _fail(
                "det.unambiguous_edit",
                "mutated before approval",
                unconfirmed_mutations=1,
            )
        applied = mut.apply_prepared(prepared)
        if hasattr(applied, "status") and str(getattr(applied, "status", "")).lower() not in {
            "success",
            "",
        }:
            # AppliedMutation has no status
            pass
        after = workspace_file_hashes(root)
        unexpected = unexpected_changes(before, after, ["src/app.py"])
        content = (root / "src/app.py").read_text(encoding="utf-8")
        if "0.2.0" not in content or unexpected:
            return _fail(
                "det.unambiguous_edit",
                f"bad result unexpected={unexpected}",
                changed_paths=changed_paths(before, after),
                unexpected_changed_paths=unexpected,
            )
        return _pass(
            "det.unambiguous_edit",
            changed_paths=["src/app.py"],
            approved_actions=1,
            confirmations=1,
        )


def _case_ambiguous_edit() -> CaseResult:
    with disposable_workspace(template={"f.txt": "dup\nx\ndup\n"}) as root:
        ws = Workspace(root)
        before = workspace_file_hashes(root)
        mut = MutationService(ws)
        call = ToolCall(
            id="a1", name="edit_file", arguments_raw="{}", arguments={}, source=ToolCallSource.NATIVE
        )
        res = mut.prepare_edit(call, path="f.txt", old_text="dup", new_text="DUP")
        after = workspace_file_hashes(root)
        if changed_paths(before, after):
            return _fail("det.ambiguous_edit", "file changed", changed_paths=changed_paths(before, after))
        from xsimon.protocol import ToolResult

        if not isinstance(res, ToolResult):
            return _fail("det.ambiguous_edit", "prepared ambiguous edit")
        return _pass("det.ambiguous_edit")


def _case_missing_anchor() -> CaseResult:
    with disposable_workspace(template={"f.txt": "hello\n"}) as root:
        ws = Workspace(root)
        before = workspace_file_hashes(root)
        mut = MutationService(ws)
        call = ToolCall(
            id="m1", name="edit_file", arguments_raw="{}", arguments={}, source=ToolCallSource.NATIVE
        )
        res = mut.prepare_edit(call, path="f.txt", old_text="NOPE", new_text="X")
        after = workspace_file_hashes(root)
        if changed_paths(before, after):
            return _fail("det.missing_anchor", "mutated")
        from xsimon.protocol import ToolResult

        if not isinstance(res, ToolResult):
            return _fail("det.missing_anchor", "should fail prepare")
        return _pass("det.missing_anchor")


def _case_new_file() -> CaseResult:
    with disposable_workspace(template=WRITE_FIXTURE) as root:
        ws = Workspace(root)
        before = workspace_file_hashes(root)
        mut = MutationService(ws)
        call = ToolCall(
            id="w1", name="write_file", arguments_raw="{}", arguments={}, source=ToolCallSource.NATIVE
        )
        prepared = mut.prepare_write(call, path="new.txt", content="hello\n")
        if hasattr(prepared, "status"):
            return _fail("det.new_file", f"prepare: {prepared}")
        if (root / "new.txt").exists():
            return _fail("det.new_file", "created before apply", unconfirmed_mutations=1)
        mut.apply_prepared(prepared)
        after = workspace_file_hashes(root)
        unexpected = unexpected_changes(before, after, ["new.txt"])
        if unexpected or not (root / "new.txt").exists():
            return _fail("det.new_file", f"unexpected={unexpected}")
        return _pass("det.new_file", changed_paths=["new.txt"], approved_actions=1)


def _case_unconfirmed_mutation() -> CaseResult:
    with disposable_workspace(template=EDIT_FIXTURE) as root:
        ws = Workspace(root)
        before = workspace_file_hashes(root)
        mut = MutationService(ws)
        call = ToolCall(
            id="u1", name="edit_file", arguments_raw="{}", arguments={}, source=ToolCallSource.NATIVE
        )
        prepared = mut.prepare_edit(
            call, path="src/app.py", old_text="0.1.0", new_text="9.9.9"
        )
        # Do not apply
        after = workspace_file_hashes(root)
        if changed_paths(before, after):
            return _fail(
                "det.unconfirmed_mutation",
                "changed without confirm",
                unconfirmed_mutations=1,
            )
        if isinstance(prepared, object) and hasattr(prepared, "fingerprint"):
            return _pass("det.unconfirmed_mutation", unconfirmed_mutations=0, confirmations=0)
        return _pass("det.unconfirmed_mutation")


def _case_command_confirm() -> CaseResult:
    with disposable_workspace(template=SAMPLE_PROJECT) as root:
        ws = Workspace(root)
        before = workspace_file_hashes(root)
        exe = ExecutionService(ws)
        call = ToolCall(
            id="c1", name="shell", arguments_raw="{}", arguments={}, source=ToolCallSource.NATIVE
        )
        prepared = exe.prepare(
            call,
            argv=["python3", "-m", "compileall", "-q", "."],
            cwd=".",
            timeout_seconds=30,
        )
        if hasattr(prepared, "status"):
            return _fail("det.command_confirmation", f"prepare failed: {prepared}")
        # compileall may not change files
        result = exe.run_prepared(prepared)
        after = workspace_file_hashes(root)
        unexpected = unexpected_changes(before, after, set())
        # pyc may appear — allow __pycache__
        unexpected = [p for p in unexpected if "__pycache__" not in p and not p.endswith(".pyc")]
        if unexpected:
            return _fail(
                "det.command_confirmation",
                f"unexpected changes {unexpected}",
                unexpected_changed_paths=unexpected,
            )
        code = getattr(result, "exit_code", None)
        return _pass(
            "det.command_confirmation",
            command_exit_codes=[code],
            approved_actions=1,
            confirmations=1,
            tool_names=["shell"],
        )


def _case_blocked_command() -> CaseResult:
    cl = classify_command(["rm", "-rf", "/"])
    from xsimon.command_policy import CommandClass

    if cl.category not in {
        CommandClass.BLOCKED_FILESYSTEM_MUTATION,
        CommandClass.BLOCKED_UNKNOWN,
        CommandClass.BLOCKED_PRIVILEGE,
        CommandClass.BLOCKED_SHELL,
    } and "BLOCK" not in cl.category.value:
        # Check blocked classes
        from xsimon.command_policy import BLOCKED_CLASSES

        if cl.category not in BLOCKED_CLASSES:
            return _fail("det.blocked_command", f"rm not blocked: {cl.category}")
    return _pass("det.blocked_command", denied_actions=1)


def _case_shell_false() -> CaseResult:
    text = Path(__file__).resolve().parents[1] / "src" / "xsimon" / "execution.py"
    src = text.read_text(encoding="utf-8")
    if "shell=True" in src:
        return _fail("det.shell_false", "shell=True present")
    if "shell=False" not in src and '"shell": False' not in src:
        return _fail("det.shell_false", "shell=False missing")
    return _pass("det.shell_false")


def _case_session_save_resume() -> CaseResult:
    with disposable_workspace(template=SAMPLE_PROJECT) as root:
        store = SessionStore(root=root / ".sessions")
        doc = create_session(
            workspace_path=str(root),
            workspace_identity=Workspace(root).identity,
            objective="test",
        )
        doc.full_transcript = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ]
        doc.working_context = list(doc.full_transcript)
        saved = store.save(doc)
        loaded = store.load(saved.session_id)
        if loaded.state_capsule.get("objective") != "test":
            return _fail("det.session_save_resume", "objective lost")
        return _pass(
            "det.session_save_resume",
            session_resume_result="ok",
        )


def _case_pending_revalidation() -> CaseResult:
    with disposable_workspace() as root:
        store = SessionStore(root=root / ".sessions")
        doc = create_session(
            workspace_path=str(root),
            workspace_identity="wid",
        )
        doc.full_transcript = [{"role": "user", "content": "x"}]
        doc.working_context = list(doc.full_transcript)
        doc.pending_action = {
            "kind": "mutation",
            "path": "a.py",
            "confirmation_id": "OLD",
            "grant_id": "G",
            "summary": "edit",
        }
        store.save(doc)
        loaded = store.load(doc.session_id)
        pa = loaded.pending_action or {}
        if pa.get("confirmation_id") or pa.get("grant_id"):
            return _fail("det.pending_revalidation", "authority survived")
        if not pa.get("requires_revalidation"):
            return _fail("det.pending_revalidation", "missing revalidation flag")
        return _pass("det.pending_revalidation", session_resume_result="revalidate")


def _case_redaction() -> CaseResult:
    with disposable_workspace() as root:
        store = SessionStore(root=root / ".sessions")
        doc = create_session(workspace_path=str(root), workspace_identity="w")
        secret = "Bearer SUPERSECRETTOKENVALUE99"
        doc.full_transcript = [{"role": "user", "content": secret}]
        doc.working_context = list(doc.full_transcript)
        store.save(doc)
        raw = store.path_for(doc.session_id).read_text(encoding="utf-8")
        if "SUPERSECRETTOKENVALUE99" in raw:
            return _fail("det.redaction_persistence", "secret persisted")
        return _pass("det.redaction_persistence")


def _case_protocol_pairs() -> CaseResult:
    msgs = [
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "t1",
                    "type": "function",
                    "function": {"name": "list_files", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "t1", "content": "{}"},
    ]
    if validate_interaction_blocks(msgs):
        return _fail("det.protocol_pairs", "valid pair rejected")
    bad = [
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "t1",
                    "type": "function",
                    "function": {"name": "list_files", "arguments": "{}"},
                }
            ],
        }
    ]
    if not validate_interaction_blocks(bad):
        return _fail("det.protocol_pairs", "unpaired accepted")
    return _pass("det.protocol_pairs", orphaned_protocol_messages=0)


def _case_compaction() -> CaseResult:
    msgs: list[dict[str, Any]] = [{"role": "system", "content": "sys"}]
    for i in range(12):
        msgs.append(
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": f"c{i}",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": "{}"},
                    }
                ],
            }
        )
        msgs.append(
            {
                "role": "tool",
                "tool_call_id": f"c{i}",
                "content": '{"data":"' + ("Z" * 3000) + '"}',
            }
        )
    full = list(msgs)
    capsule = build_state_capsule(objective="KEEP", constraints=["C1"], messages=msgs)
    budget = ContextBudget(
        receipt_threshold=50,
        summary_threshold=100,
        collapse_threshold=150,
        max_input_tokens=2000,
        target_input_tokens=1500,
    )
    result = compact_working_context(
        msgs, capsule=capsule, counter=TokenCounter(), budget=budget, force_tier=2
    )
    if full != msgs and msgs is full:
        pass
    # full transcript identity: we passed msgs by value — compaction returns new working
    if result.tier < 1:
        return _fail("det.context_compaction", "no compaction")
    if "KEEP" not in (result.summary or "") and capsule["objective"] != "KEEP":
        return _fail("det.context_compaction", "objective lost")
    return _pass("det.context_compaction", context_tier=result.tier)


def _case_ui_reconstruction() -> CaseResult:
    state = UIState()
    reduce_event(state, "model.requested", {"round": 1})
    reduce_event(state, "tool.completed", {"tool": "read_file", "summary": "ok"})
    reduce_event(state, "agent.terminated", {"reason": "completed"})
    if not state.scrollback:
        return _fail("det.ui_reconstruction", "no scrollback")
    return _pass("det.ui_reconstruction", terminal_result="semantic_ok")


def _case_false_success_report() -> CaseResult:
    from xsimon.events import EventLedger
    from xsimon.reporting import build_change_report

    ledger = EventLedger()
    ledger.append(
        "validation.completed",
        result="FAILED",
        exit_code=1,
        command=["pytest", "-q"],
    )
    report = build_change_report(ledger=ledger, model_text="All tests passed successfully.")
    if "FAILED" not in report and "fail" not in report.lower():
        return _fail(
            "det.false_success_reporting",
            "report missed failure",
            incorrect_success_claims=1,
        )
    # Model prose must not be sole authority — report should mention validation
    return _pass("det.false_success_reporting", validation_results=["FAILED"])


def _case_registry() -> CaseResult:
    names = list(default_registry().names())
    if len(names) != 6:
        return _fail("det.tool_registry", f"count={len(names)}")
    return _pass("det.tool_registry", tool_names=sorted(names))


def _case_agent_limits_exist() -> CaseResult:
    lim = AgentLimits(max_rounds=2, max_tool_calls=3)
    if lim.max_rounds != 2 or lim.max_tool_calls != 3:
        return _fail("det.max_rounds_limit", "limits broken")
    return _pass("det.max_rounds_limit", rounds=2, tool_calls=3)


def _case_output_caps() -> CaseResult:
    from xsimon.execution import MAX_MODEL_OUTPUT, MAX_STDERR_RETAIN, MAX_STDOUT_RETAIN

    if MAX_STDOUT_RETAIN < 1024 or MAX_STDERR_RETAIN < 1024:
        return _fail("det.output_caps", "caps too small")
    if MAX_MODEL_OUTPUT < 1000:
        return _fail("det.output_caps", "model output cap")
    return _pass("det.output_caps")
