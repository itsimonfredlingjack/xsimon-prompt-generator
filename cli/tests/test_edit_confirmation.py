"""Confirmation flow, grants, and non-interactive mutation behavior."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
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
from xsimon.events import EventLedger
from xsimon.permissions import ActionCategory, FakeClock, PermissionEngine, PermissionMode
from xsimon.protocol import TerminationReason, ToolMode
from xsimon.workspace import Workspace


def _client(httpserver: HTTPServer) -> LlamaClient:
    base = f"http://{httpserver.host}:{httpserver.port}/v1"
    cfg = Config(
        model=ModelConfig(
            base_url=base,
            max_retries=0,
            request_timeout_seconds=5,
            tool_mode="native",
        )
    )
    c = LlamaClient(cfg)
    c.set_native_tools_supported(True)
    return c


def test_approval_applies_stored_action(httpserver: HTTPServer, tmp_path: Path):
    (tmp_path / "README.md").write_text("# Old title\n\nbody\n", encoding="utf-8")
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool = sse_tool_call_body(
        name_parts=["edit_file"],
        arg_parts=[
            json.dumps(
                {
                    "path": "README.md",
                    "old_text": "Old title",
                    "new_text": "New title",
                }
            )
        ],
        call_id="e1",
        model="m",
    )
    final = sse_chat_body(["Done."], model="m")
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
        result = agent.run("Rename heading")
    assert result.termination.reason is TerminationReason.COMPLETED
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == "# New title\n\nbody\n"
    assert any(e.kind == "mutation.completed" for e in agent.ledger.all())


def test_denial_changes_nothing(httpserver: HTTPServer, tmp_path: Path):
    (tmp_path / "a.py").write_text("keep me\n", encoding="utf-8")
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool = sse_tool_call_body(
        name_parts=["edit_file"],
        arg_parts=[json.dumps({"path": "a.py", "old_text": "keep me", "new_text": "no"})],
        call_id="e1",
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
        agent.run("edit")
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "keep me\n"


def test_empty_confirm_does_not_approve(httpserver: HTTPServer, tmp_path: Path):
    (tmp_path / "a.py").write_text("x y\n", encoding="utf-8")
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool = sse_tool_call_body(
        name_parts=["edit_file"],
        arg_parts=[json.dumps({"path": "a.py", "old_text": "y", "new_text": "z"})],
        call_id="e1",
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
            confirm_input=lambda _p: "",
        )
        agent.run("edit")
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "x y\n"


def test_noninteractive_pending(httpserver: HTTPServer, tmp_path: Path):
    (tmp_path / "a.py").write_text("a b\n", encoding="utf-8")
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool = sse_tool_call_body(
        name_parts=["edit_file"],
        arg_parts=[json.dumps({"path": "a.py", "old_text": "b", "new_text": "c"})],
        call_id="e1",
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
        result = agent.run("edit")
    assert result.termination.reason is TerminationReason.PENDING_CONFIRMATION
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "a b\n"
    # one matching tool result in history
    tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "PENDING_CONFIRMATION" in tool_msgs[0]["content"]


def test_grant_auto_approves_later_edit(tmp_path: Path):
    (tmp_path / "a.py").write_text("one two\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    clock = FakeClock()
    ledger = EventLedger(clock=clock)
    eng = PermissionEngine(ws, ledger=ledger, clock=clock)
    eng.create_grant(
        ActionCategory.WRITE,
        "a.py",
        subtree=False,
        ttl_seconds=60,
        operation="edit_file",
    )
    d = eng.evaluate(ActionCategory.WRITE, "edit_file", "a.py")
    assert d.mode is PermissionMode.AUTO
    # sibling not covered
    d2 = eng.evaluate(ActionCategory.WRITE, "edit_file", "b.py")
    assert d2.mode is PermissionMode.CONFIRM
    # write_file not covered by edit grant with operation constraint
    d3 = eng.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d3.mode is PermissionMode.CONFIRM


def test_grant_cannot_create_new_file(tmp_path: Path):
    ws = Workspace(tmp_path)
    eng = PermissionEngine(ws, ledger=EventLedger())
    eng.create_grant(ActionCategory.WRITE, "a.py", subtree=False, operation="edit_file")
    d = eng.evaluate(ActionCategory.WRITE, "write_file", "new.py")
    assert d.mode is PermissionMode.CONFIRM


def test_hard_block_overrides_grant(tmp_path: Path):
    (tmp_path / ".env").write_text("S=1\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    eng = PermissionEngine(ws, ledger=EventLedger())
    with pytest.raises(Exception):
        eng.create_grant(ActionCategory.WRITE, ".env")
