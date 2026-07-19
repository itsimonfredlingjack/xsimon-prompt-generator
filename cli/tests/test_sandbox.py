"""Sandbox mode, probing, policy binding, and receipts (Phase 8)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from xsimon.events import EventLedger
from xsimon.execution import ExecutionService, PreparedCommand
from xsimon.permissions import PermissionEngine
from xsimon.protocol import ToolCall, ToolStatus
from xsimon.sandbox import (
    SandboxConfig,
    format_sandbox_status,
    plan_host,
)
from xsimon.workspace import Workspace


def _call(argv: list, **kwargs) -> ToolCall:
    args = {"argv": argv, **kwargs}
    return ToolCall(
        id="c1",
        name="shell",
        arguments_raw=json.dumps(args),
        arguments=args,
    )


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)


def _svc(ws: Workspace, sandbox: SandboxConfig) -> ExecutionService:
    ledger = EventLedger()
    return ExecutionService(
        ws,
        permissions=PermissionEngine(ws, ledger=ledger),
        ledger=ledger,
        sandbox=sandbox,
    )


def test_sandbox_off_uses_host(ws: Workspace):
    svc = _svc(ws, SandboxConfig(mode="off"))
    prepared = svc.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
        cwd=".",
    )
    assert isinstance(prepared, PreparedCommand)
    assert prepared.sandbox_plan.sandboxed is False
    assert prepared.sandbox_plan.backend == "host"
    result = svc.run_prepared(prepared)
    assert result.status == "SUCCESS"
    assert result.sandboxed is False
    assert result.sandbox_mode == "off"


def test_required_fails_closed_when_backend_forced_none(ws: Workspace, monkeypatch):
    # Force select_backend to report unavailable
    import xsimon.sandbox as sbx

    def no_backend(preferred: str = "auto", **_kwargs):
        from xsimon.sandbox import SandboxCapabilities, WorkspaceAccess

        return SandboxCapabilities(
            backend_name="none",
            backend_version="",
            available=False,
            healthy=False,
            filesystem_isolation=False,
            network_isolation=False,
            process_isolation=False,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable="forced unavailable for test",
            fully_hardened=False,
        )

    monkeypatch.setattr(sbx, "select_backend", no_backend)
    svc = _svc(ws, SandboxConfig(mode="required", backend="auto"))
    result = svc.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
        cwd=".",
    )
    assert not isinstance(result, PreparedCommand)
    assert result.error_code == "SANDBOX_UNAVAILABLE"
    assert result.status is ToolStatus.FAILED


def test_auto_fallback_when_unavailable(ws: Workspace, monkeypatch):
    import xsimon.sandbox as sbx

    def no_backend(preferred: str = "auto", **_kwargs):
        from xsimon.sandbox import SandboxCapabilities, WorkspaceAccess

        return SandboxCapabilities(
            backend_name="none",
            backend_version="",
            available=False,
            healthy=False,
            filesystem_isolation=False,
            network_isolation=False,
            process_isolation=False,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable="forced unavailable for test",
            fully_hardened=False,
        )

    monkeypatch.setattr(sbx, "select_backend", no_backend)
    svc = _svc(ws, SandboxConfig(mode="auto"))
    prepared = svc.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
        cwd=".",
    )
    assert isinstance(prepared, PreparedCommand)
    assert prepared.sandbox_plan.sandboxed is False
    result = svc.run_prepared(prepared)
    assert result.status == "SUCCESS"
    assert result.sandboxed is False
    assert result.sandbox_mode == "auto"
    kinds = list(svc.ledger.kinds())
    assert "sandbox.unavailable" in kinds
    assert "sandbox.probed" in kinds


def test_fingerprint_binds_sandbox_policy(ws: Workspace):
    off = _svc(ws, SandboxConfig(mode="off"))
    auto = _svc(ws, SandboxConfig(mode="auto"))
    p_off = off.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
    )
    p_auto = auto.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
    )
    assert isinstance(p_off, PreparedCommand)
    assert isinstance(p_auto, PreparedCommand)
    # Different sandbox policies must not share fingerprints
    # Different sandbox policies must not share fingerprints
    assert p_off.fingerprint != p_auto.fingerprint


def test_stale_when_sandbox_policy_changes(ws: Workspace, monkeypatch):
    svc = _svc(ws, SandboxConfig(mode="off"))
    prepared = svc.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
    )
    assert isinstance(prepared, PreparedCommand)
    # Flip service mode after approval
    svc.sandbox = SandboxConfig(mode="required", backend="none")
    import xsimon.sandbox as sbx

    def no_backend(preferred: str = "auto", **_kwargs):
        from xsimon.sandbox import SandboxCapabilities, WorkspaceAccess

        return SandboxCapabilities(
            backend_name="none",
            backend_version="",
            available=False,
            healthy=False,
            filesystem_isolation=False,
            network_isolation=False,
            process_isolation=False,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable="gone",
            fully_hardened=False,
        )

    monkeypatch.setattr(sbx, "select_backend", no_backend)
    # mode off approved plan vs required unavailable — should not execute as host under required
    result = svc.run_prepared(prepared)
    # Either SANDBOX_UNAVAILABLE or STALE depending on rebuild path
    assert result.status in {"STALE", "FAILED"}
    assert result.error_code in {"STALE_COMMAND", "SANDBOX_UNAVAILABLE"}


def test_preview_includes_sandbox_lines(ws: Workspace):
    from xsimon.confirm_ui import format_command_preview
    from xsimon.permissions import PermissionMode

    svc = _svc(ws, SandboxConfig(mode="off"))
    prepared = svc.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
    )
    assert isinstance(prepared, PreparedCommand)

    class _D:
        mode = PermissionMode.CONFIRM
        reason_code = "CONFIRM_SHELL"
        confirmation_id = "abcd1234efgh5678"
        safe_summary = "confirm"

    text = format_command_preview(prepared, _D())  # type: ignore[arg-type]
    assert "Sandbox:" in text


def test_format_sandbox_status_off():
    lines = format_sandbox_status(mode="off")
    assert any("off" in ln for ln in lines)


def test_model_cannot_pass_sandbox_via_shell_schema():
    from xsimon.tools import shell as shell_mod

    # SCHEMA is the JSON-schema parameters object (not wrapped under "parameters")
    props = shell_mod.SCHEMA.get("properties", {})
    assert "sandbox" not in props
    assert "argv" in props and "cwd" in props and "timeout_seconds" in props
    assert set(props.keys()) <= {"argv", "cwd", "timeout_seconds", "command"}
    assert shell_mod.SCHEMA.get("additionalProperties") is False


def test_six_tools_unchanged():
    from xsimon.tools.registry import default_registry

    names = sorted(default_registry().names())
    assert names == [
        "edit_file",
        "grep",
        "list_files",
        "read_file",
        "shell",
        "write_file",
    ]


def test_plan_host_not_sandboxed():
    plan = plan_host(mode="off", argv_exec=["/usr/bin/true"])
    assert plan.sandboxed is False
    assert plan.backend == "host"


def test_receipt_fields_present(ws: Workspace):
    svc = _svc(ws, SandboxConfig(mode="off"))
    prepared = svc.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
    )
    assert isinstance(prepared, PreparedCommand)
    result = svc.run_prepared(prepared)
    payload = result.to_payload()
    for key in (
        "sandbox_mode",
        "sandbox_backend",
        "sandboxed",
        "filesystem_isolation",
        "network_isolation",
        "process_isolation",
        "workspace_access",
    ):
        assert key in payload
