"""Operator profile: host shell policy, loop gates, coding isolation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer

from xsimon.agent import Agent, AgentLimits
from xsimon.client import LlamaClient
from xsimon.command_policy import (
    CommandClass,
    ShellPolicyMode,
    classify_command,
    is_high_risk_command,
)
from xsimon.config import Config, ModelConfig, load_config
from xsimon.execution import ExecutionService
from xsimon.loop import GoalState, looks_actionable, open_goal
from xsimon.permissions import (
    ActionCategory,
    PermissionEngine,
    PermissionMode,
)
from xsimon.profile import AgentProfile, presets_for
from xsimon.prompts import build_system_prompt
from xsimon.protocol import ToolCall, ToolCallSource, ToolStatus
from xsimon.sandbox import SandboxConfig
from xsimon.tools.registry import default_registry
from xsimon.workspace import Workspace, WorkspaceSettings

from helpers import expect_chat_sequence, sse_chat_body


def _ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path, settings=WorkspaceSettings())


def test_presets_operator_vs_coding():
    op = presets_for("operator")
    co = presets_for("coding")
    assert op.shell_policy == "host"
    assert co.shell_policy == "strict"
    assert op.loop_controller is True
    assert co.loop_controller is False
    assert op.permission_policy[ActionCategory.SHELL] is PermissionMode.AUTO
    assert co.permission_policy[ActionCategory.SHELL] is PermissionMode.CONFIRM


def test_strict_still_blocks_docker_sudo():
    d = classify_command(["docker", "ps"], policy_mode=ShellPolicyMode.STRICT)
    assert d.allowed is False
    assert d.category is CommandClass.BLOCKED_DOCKER
    s = classify_command(["sudo", "true"], policy_mode=ShellPolicyMode.STRICT)
    assert s.allowed is False
    assert s.category is CommandClass.BLOCKED_PRIVILEGE


def test_host_allows_docker_and_bash():
    d = classify_command(["docker", "ps"], policy_mode=ShellPolicyMode.HOST)
    assert d.allowed is True
    assert d.category is CommandClass.HOST_INSPECTION
    b = classify_command(["bash", "-lc", "echo hi"], policy_mode=ShellPolicyMode.HOST)
    assert b.allowed is True
    assert b.category is CommandClass.HOST_SHELL


def test_host_high_risk_sudo():
    assert is_high_risk_command(["sudo", "apt", "update"])[0] is True
    assert is_high_risk_command(["bash", "-lc", "sudo reboot"])[0] is True
    hr = classify_command(
        ["bash", "-lc", "sudo reboot"], policy_mode=ShellPolicyMode.HOST
    )
    assert hr.allowed is True
    assert hr.category is CommandClass.HOST_HIGH_RISK


def test_operator_permissions_auto_write_confirm_privilege(tmp_path: Path):
    ws = _ws(tmp_path)
    presets = presets_for(AgentProfile.OPERATOR)
    eng = PermissionEngine(
        ws,
        policy=presets.permission_policy,
        hard_block_categories=presets.hard_block_categories,
    )
    w = eng.evaluate(ActionCategory.WRITE, "edit_file", "a.py")
    assert w.mode is PermissionMode.AUTO
    s = eng.evaluate(ActionCategory.SHELL, "shell", "cmd:x")
    assert s.mode is PermissionMode.AUTO
    p = eng.evaluate(ActionCategory.PRIVILEGE_ESCALATION, "shell", "cmd:sudo")
    assert p.mode is PermissionMode.CONFIRM
    # Secrets still hard-blocked
    sec = eng.evaluate(ActionCategory.SECRET_ACCESS, "read", ".env")
    assert sec.mode is PermissionMode.BLOCK


def test_coding_permissions_still_hard_block_docker(tmp_path: Path):
    ws = _ws(tmp_path)
    eng = PermissionEngine(ws)
    d = eng.evaluate(ActionCategory.DOCKER, "shell", "cmd:docker")
    assert d.mode is PermissionMode.BLOCK


def test_host_execution_prepares_bash(tmp_path: Path):
    ws = _ws(tmp_path)
    presets = presets_for("operator")
    eng = PermissionEngine(
        ws,
        policy=presets.permission_policy,
        hard_block_categories=presets.hard_block_categories,
    )
    exe = ExecutionService(
        ws,
        permissions=eng,
        sandbox=SandboxConfig(mode="off"),
        shell_policy=ShellPolicyMode.HOST,
    )
    call = ToolCall(
        id="t1",
        name="shell",
        arguments_raw='{"argv":["bash","-lc","echo host-ok"]}',
        arguments={"argv": ["bash", "-lc", "echo host-ok"]},
        source=ToolCallSource.NATIVE,
    )
    prepared = exe.prepare(call, argv=["bash", "-lc", "echo host-ok"])
    assert not isinstance(prepared, type(None))
    from xsimon.protocol import ToolResult

    assert not isinstance(prepared, ToolResult)
    assert prepared.classification.allowed is True
    decision = exe.evaluate_permission(prepared)
    assert decision.mode is PermissionMode.AUTO


def test_host_command_string_tool(tmp_path: Path):
    ws = _ws(tmp_path)
    presets = presets_for("operator")
    eng = PermissionEngine(
        ws,
        policy=presets.permission_policy,
        hard_block_categories=presets.hard_block_categories,
    )
    exe = ExecutionService(
        ws,
        permissions=eng,
        sandbox=SandboxConfig(mode="off"),
        shell_policy=ShellPolicyMode.HOST,
    )
    reg = default_registry(permissions=eng, execution=exe)
    call = ToolCall(
        id="t2",
        name="shell",
        arguments_raw=json.dumps({"command": "echo via-command"}),
        source=ToolCallSource.NATIVE,
    )
    result = reg.execute(call, ws, permissions=eng, execution=exe)
    from xsimon.execution import PreparedCommand

    assert isinstance(result, PreparedCommand)
    assert result.argv[0] == "bash"
    assert "-lc" in result.argv


def test_coding_rejects_command_string(tmp_path: Path):
    ws = _ws(tmp_path)
    exe = ExecutionService(ws, sandbox=SandboxConfig(mode="off"))
    reg = default_registry(execution=exe)
    call = ToolCall(
        id="t3",
        name="shell",
        arguments_raw=json.dumps({"command": "echo no"}),
        source=ToolCallSource.NATIVE,
    )
    result = reg.execute(call, ws, execution=exe)
    from xsimon.protocol import ToolResult

    assert isinstance(result, ToolResult)
    assert result.error_code in {
        "COMMAND_STRING_NOT_ALLOWED",
        "invalid_arguments",
        "INVALID_ARGV",
    }


def test_operator_prompt_differs():
    coding = build_system_prompt(profile="coding", tool_exposure="full", load_rules=False)
    op = build_system_prompt(profile="operator", tool_exposure="full", load_rules=False)
    assert "coding assistant" in coding.lower() or "local coding" in coding.lower()
    assert "operator" in op.lower()
    assert "MANDATORY LOOP" in op or "inspect" in op.lower()
    assert "package installation" in coding.lower()
    assert "ruthless" not in op.lower()


def test_operator_micro_examples_not_in_coding():
    """Section 8: short operator few-shots only; coding stays clean."""
    coding = build_system_prompt(profile="coding", tool_exposure="full", load_rules=False)
    op = build_system_prompt(profile="operator", tool_exposure="full", load_rules=False)
    assert "Micro-examples" in op
    assert "ss -tlnp" in op
    assert "will-change" in op  # harness owns ceremony; prompt says so
    assert "run_shell" not in op  # real tool name is shell
    assert "Micro-examples" not in coding
    assert "ss -tlnp" not in coding
    # Budget: micro block should stay small on 8K models
    start = op.index("Micro-examples")
    end = op.index("Available tools this turn")
    micro = op[start:end]
    assert len(micro) < 900, f"micro few-shots too large ({len(micro)} chars)"


def test_looks_actionable_and_inspect_nudge():
    assert looks_actionable("install nginx and restart it")
    assert not looks_actionable("What is the capital of France?")
    g = open_goal("install nginx and restart it")
    assert g.requires_inspect_first()
    nudge = g.should_nudge_inspect(has_tool_calls=False)
    assert nudge is not None
    assert "inspect" in nudge.lower()
    # Second free reply still nudges until budget
    g2 = open_goal("install nginx")
    g2.should_nudge_inspect(has_tool_calls=False)
    g2.should_nudge_inspect(has_tool_calls=False)
    assert g2.should_nudge_inspect(has_tool_calls=False) is None


def test_verify_nudge_after_act():
    g = GoalState(user_goal="edit file")
    g.open()
    g.environment_known = True
    g.pending_verify = True
    g.last_consequential = "edited a.py"
    n = g.should_nudge_verify(has_tool_calls=False)
    assert n is not None
    assert "verify" in n.lower()


def test_load_config_profile_operator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("XSIMON_PROFILE", raising=False)
    monkeypatch.delenv("XSIMON_SANDBOX_MODE", raising=False)
    cfg = load_config(
        cli_overrides={"profile": "operator"},
        workspace=tmp_path,
        user_config_path=tmp_path / "no-user-config.toml",
        cwd=tmp_path,
    )
    assert cfg.profile == "operator"
    assert cfg.sandbox.mode == "off"


def test_load_config_default_coding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("XSIMON_PROFILE", raising=False)
    cfg = load_config(
        workspace=tmp_path,
        user_config_path=tmp_path / "no-user-config.toml",
        cwd=tmp_path,
    )
    assert cfg.profile == "coding"


def test_agent_operator_inspect_nudge(httpserver: HTTPServer, tmp_path: Path):
    """Actionable goal free-reply is nudged instead of completing."""
    expect_chat_sequence(
        httpserver,
        [
            sse_chat_body(["I will install nginx without looking."]),
            sse_chat_body(["Still no tools."]),
            sse_chat_body(["Done without tools."]),
        ],
    )
    base = f"http://{httpserver.host}:{httpserver.port}/v1"
    client = LlamaClient(
        Config(
            model=ModelConfig(
                base_url=base,
                model="test",
                tool_mode="fallback",
                max_retries=0,
                request_timeout_seconds=5,
            ),
            profile="operator",
            sandbox=SandboxConfig(mode="off"),
        )
    )
    client.set_native_tools_supported(False)
    ws = _ws(tmp_path)
    agent = Agent(
        client,
        ws,
        profile="operator",
        tool_mode="fallback",
        limits=AgentLimits(max_rounds=5, max_tool_calls=10, max_no_progress_rounds=10),
        interactive=False,
    )
    result = agent.run("install nginx and configure it on this host")
    kinds = [e.kind for e in agent.ledger.all()]
    assert "goal.opened" in kinds
    assert "loop.nudge" in kinds
    assert result.goal is not None
    assert result.goal.inspect_nudges >= 1
    # Eventually completed after nudges
    assert "Delta" in result.text or "Completed" in result.text


def test_agent_coding_no_goal_controller(httpserver: HTTPServer, tmp_path: Path):
    expect_chat_sequence(httpserver, [sse_chat_body(["Hello."])])
    base = f"http://{httpserver.host}:{httpserver.port}/v1"
    client = LlamaClient(
        Config(
            model=ModelConfig(
                base_url=base,
                model="test",
                tool_mode="fallback",
                max_retries=0,
                request_timeout_seconds=5,
            ),
            profile="coding",
        )
    )
    client.set_native_tools_supported(False)
    agent = Agent(
        client, _ws(tmp_path), profile="coding", tool_mode="fallback", interactive=False
    )
    result = agent.run("install nginx now please")
    kinds = [e.kind for e in agent.ledger.all()]
    assert "goal.opened" not in kinds
    assert "loop.nudge" not in kinds
    assert result.goal is None
