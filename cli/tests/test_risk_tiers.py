"""Harness risk tiers: auto / explain-and-execute / hard-confirm."""

from __future__ import annotations

from pathlib import Path

from xsimon.command_policy import ShellPolicyMode, classify_command
from xsimon.execution import ExecutionService
from xsimon.permissions import PermissionEngine, PermissionMode
from xsimon.profile import presets_for
from xsimon.protocol import ToolCall, ToolCallSource
from xsimon.risk import RiskTier, risk_tier_for_command, risk_tier_for_mutation
from xsimon.sandbox import SandboxConfig
from xsimon.workspace import Workspace, WorkspaceSettings


def _ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path, settings=WorkspaceSettings())


def _tier(argv: list[str], *, host: bool = True) -> RiskTier:
    pol = ShellPolicyMode.HOST if host else ShellPolicyMode.STRICT
    c = classify_command(argv, policy_mode=pol)
    return risk_tier_for_command(c, argv, shell_policy=pol)


def test_auto_inspection_commands():
    assert _tier(["docker", "ps"]) is RiskTier.AUTO
    assert _tier(["systemctl", "status", "nginx"]) is RiskTier.AUTO
    assert _tier(["git", "status"]) is RiskTier.AUTO
    assert _tier(["df", "-h"]) is RiskTier.AUTO
    assert _tier(["bash", "-lc", "docker ps"]) is RiskTier.AUTO
    assert _tier(["bash", "-lc", "systemctl status foo"]) is RiskTier.AUTO


def test_explain_execute_mutations():
    assert _tier(["systemctl", "restart", "nginx"]) is RiskTier.EXPLAIN_EXECUTE
    assert _tier(["docker", "run", "alpine"]) is RiskTier.EXPLAIN_EXECUTE
    assert _tier(["apt-get", "install", "curl"]) is RiskTier.EXPLAIN_EXECUTE
    assert _tier(["bash", "-lc", "systemctl restart nginx"]) is RiskTier.EXPLAIN_EXECUTE
    assert risk_tier_for_mutation("edit_file") is RiskTier.EXPLAIN_EXECUTE


def test_hard_confirm_nuclear():
    assert _tier(["sudo", "apt", "update"]) is RiskTier.HARD_CONFIRM
    assert _tier(["reboot"]) is RiskTier.HARD_CONFIRM
    assert _tier(["bash", "-lc", "sudo reboot"]) is RiskTier.HARD_CONFIRM
    assert _tier(["bash", "-lc", "rm -rf /"]) is RiskTier.HARD_CONFIRM


def test_operator_auto_permission_for_inspect(tmp_path: Path):
    presets = presets_for("operator")
    eng = PermissionEngine(
        _ws(tmp_path),
        policy=presets.permission_policy,
        hard_block_categories=presets.hard_block_categories,
    )
    exe = ExecutionService(
        _ws(tmp_path),
        permissions=eng,
        sandbox=SandboxConfig(mode="off"),
        shell_policy=ShellPolicyMode.HOST,
        hard_confirm=True,
        profile_operator=True,
    )
    call = ToolCall(
        id="t",
        name="shell",
        arguments_raw="{}",
        source=ToolCallSource.NATIVE,
    )
    prepared = exe.prepare(call, argv=["docker", "ps"])
    assert not hasattr(prepared, "error_code") or True
    from xsimon.protocol import ToolResult

    assert not isinstance(prepared, ToolResult)
    assert exe.risk_tier(prepared) is RiskTier.AUTO
    d = exe.evaluate_permission(prepared)
    assert d.mode is PermissionMode.AUTO


def test_operator_hard_confirm_requires_confirm(tmp_path: Path):
    presets = presets_for("operator")
    eng = PermissionEngine(
        _ws(tmp_path),
        policy=presets.permission_policy,
        hard_block_categories=presets.hard_block_categories,
    )
    exe = ExecutionService(
        _ws(tmp_path),
        permissions=eng,
        sandbox=SandboxConfig(mode="off"),
        shell_policy=ShellPolicyMode.HOST,
        hard_confirm=True,
        profile_operator=True,
    )
    call = ToolCall(id="t", name="shell", arguments_raw="{}", source=ToolCallSource.NATIVE)
    prepared = exe.prepare(call, argv=["sudo", "true"])
    from xsimon.protocol import ToolResult

    assert not isinstance(prepared, ToolResult)
    assert exe.risk_tier(prepared) is RiskTier.HARD_CONFIRM
    d = exe.evaluate_permission(prepared)
    assert d.mode is PermissionMode.CONFIRM


def test_yolo_disables_hard_confirm_only(tmp_path: Path):
    presets = presets_for("operator")
    eng = PermissionEngine(
        _ws(tmp_path),
        policy=presets.permission_policy,
        hard_block_categories=presets.hard_block_categories,
    )
    exe = ExecutionService(
        _ws(tmp_path),
        permissions=eng,
        sandbox=SandboxConfig(mode="off"),
        shell_policy=ShellPolicyMode.HOST,
        hard_confirm=False,
        profile_operator=True,
    )
    call = ToolCall(id="t", name="shell", arguments_raw="{}", source=ToolCallSource.NATIVE)
    prepared = exe.prepare(call, argv=["sudo", "true"])
    from xsimon.protocol import ToolResult

    assert not isinstance(prepared, ToolResult)
    d = exe.evaluate_permission(prepared)
    assert d.mode is PermissionMode.AUTO
    kinds = [e.kind for e in exe.ledger.all()]
    assert "risk.yolo" in kinds


def test_explain_execute_restart_auto_under_operator(tmp_path: Path):
    presets = presets_for("operator")
    eng = PermissionEngine(
        _ws(tmp_path),
        policy=presets.permission_policy,
        hard_block_categories=presets.hard_block_categories,
    )
    exe = ExecutionService(
        _ws(tmp_path),
        permissions=eng,
        sandbox=SandboxConfig(mode="off"),
        shell_policy=ShellPolicyMode.HOST,
        hard_confirm=True,
        profile_operator=True,
    )
    call = ToolCall(id="t", name="shell", arguments_raw="{}", source=ToolCallSource.NATIVE)
    prepared = exe.prepare(call, argv=["systemctl", "restart", "nginx"])
    from xsimon.protocol import ToolResult

    assert not isinstance(prepared, ToolResult)
    assert exe.risk_tier(prepared) is RiskTier.EXPLAIN_EXECUTE
    d = exe.evaluate_permission(prepared)
    assert d.mode is PermissionMode.AUTO
