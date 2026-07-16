"""Shell tool confirmation and non-interactive behavior."""

from __future__ import annotations

import json
from pathlib import Path

from pytest_httpserver import HTTPServer

from helpers import (
    expect_chat_sequence,
    expect_health,
    expect_models,
    sse_chat_body,
    sse_tool_call_body,
)
from xsimon.agent import Agent
from xsimon.client import LlamaClient
from xsimon.config import Config, ModelConfig
from xsimon.protocol import TerminationReason, ToolMode
from xsimon.workspace import Workspace


def _client(httpserver: HTTPServer) -> LlamaClient:
    base = f"http://{httpserver.host}:{httpserver.port}/v1"
    cfg = Config(
        model=ModelConfig(
            base_url=base, max_retries=0, request_timeout_seconds=30, tool_mode="native"
        )
    )
    c = LlamaClient(cfg)
    c.set_native_tools_supported(True)
    return c


def test_approve_runs_command(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool = sse_tool_call_body(
        name_parts=["shell"],
        arg_parts=[
            json.dumps(
                {
                    "argv": ["python3", "-m", "compileall", "-q", "."],
                    "timeout_seconds": 30,
                }
            )
        ],
        call_id="s1",
        model="m",
    )
    final = sse_chat_body(["compile done"], model="m")
    expect_chat_sequence(httpserver, [tool, final])
    choices = iter(["a"])
    with _client(httpserver) as client:
        agent = Agent(
            client,
            Workspace(tmp_path),
            tool_mode=ToolMode.NATIVE,
            interactive=True,
            confirm_input=lambda _p: next(choices),
        )
        result = agent.run("compile")
    assert result.termination.reason is TerminationReason.COMPLETED
    tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
    assert tool_msgs
    body = json.loads(tool_msgs[0]["content"])
    assert body.get("exit_code") == 0 or body.get("status") == "SUCCESS"
    assert any(e.kind == "command.completed" for e in agent.ledger.all())


def test_deny_does_not_run(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool = sse_tool_call_body(
        name_parts=["shell"],
        arg_parts=[json.dumps({"argv": ["python3", "-m", "compileall", "-q", "."]})],
        call_id="s1",
        model="m",
    )
    final = sse_chat_body(["ok"], model="m")
    expect_chat_sequence(httpserver, [tool, final])
    with _client(httpserver) as client:
        agent = Agent(
            client,
            Workspace(tmp_path),
            tool_mode=ToolMode.NATIVE,
            interactive=True,
            confirm_input=lambda _p: "d",
        )
        result = agent.run("compile")
    tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
    assert tool_msgs
    assert "denied" in tool_msgs[0]["content"].lower() or "DENIED" in tool_msgs[0]["content"]
    assert not any(e.kind == "command.started" for e in agent.ledger.all())


def test_noninteractive_pending(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool = sse_tool_call_body(
        name_parts=["shell"],
        arg_parts=[json.dumps({"argv": ["python3", "-m", "compileall", "-q", "."]})],
        call_id="s1",
        model="m",
    )
    expect_chat_sequence(httpserver, [tool])
    with _client(httpserver) as client:
        agent = Agent(
            client,
            Workspace(tmp_path),
            tool_mode=ToolMode.NATIVE,
            interactive=False,
        )
        result = agent.run("compile")
    assert result.termination.reason is TerminationReason.PENDING_CONFIRMATION
    tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "PENDING_CONFIRMATION" in tool_msgs[0]["content"]


def test_blocked_never_confirms(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool = sse_tool_call_body(
        name_parts=["shell"],
        arg_parts=[json.dumps({"argv": ["curl", "https://example.com"]})],
        call_id="s1",
        model="m",
    )
    final = sse_chat_body(["blocked"], model="m")
    expect_chat_sequence(httpserver, [tool, final])
    # If confirmation were shown, this would hang — use deny anyway
    with _client(httpserver) as client:
        agent = Agent(
            client,
            Workspace(tmp_path),
            tool_mode=ToolMode.NATIVE,
            interactive=True,
            confirm_input=lambda _p: "a",  # would approve if asked — should not be
        )
        result = agent.run("curl")
    tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
    assert tool_msgs
    assert "BLOCKED" in tool_msgs[0]["content"] or "blocked" in tool_msgs[0]["content"]
    assert not any(e.kind == "command.started" for e in agent.ledger.all())
