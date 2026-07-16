"""Confirmation port behavior through presentation layer."""

from __future__ import annotations

import io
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
from xsimon.confirm_ui import parse_confirmation_choice
from xsimon.protocol import TerminationReason, ToolMode
from xsimon.ui.contracts import ConfirmationRequest, InputFnConfirmation
from xsimon.ui.plain import PlainPresentation
from xsimon.workspace import Workspace


def test_parse_choices():
    assert parse_confirmation_choice("a") == "approve"
    assert parse_confirmation_choice("deny") == "deny"
    assert parse_confirmation_choice("c") == "cancel"
    assert parse_confirmation_choice("g", allow_grant=True) == "grant"
    assert parse_confirmation_choice("g", allow_grant=False) == "deny"
    assert parse_confirmation_choice("") == "deny"
    assert parse_confirmation_choice("  ") == "deny"


def test_input_fn_confirmation_cancel_on_interrupt():
    def boom(_p: str) -> str:
        raise KeyboardInterrupt

    port = InputFnConfirmation(boom)
    assert port.request_confirmation(
        ConfirmationRequest(kind="mutation", preview_text="x")
    ) == "cancel"


def test_ui_exception_does_not_approve(httpserver: HTTPServer, tmp_path: Path):
    """If confirmation port raises, mutation must not apply."""
    (tmp_path / "f.py").write_text("x = 1\n", encoding="utf-8")
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool = sse_tool_call_body(
        name_parts=["edit_file"],
        arg_parts=[
            json.dumps(
                {
                    "path": "f.py",
                    "old_text": "x = 1",
                    "new_text": "x = 2",
                }
            )
        ],
        call_id="e1",
        model="m",
    )
    final = sse_chat_body(["done"], model="m")
    expect_chat_sequence(httpserver, [tool, final])

    class BadConfirm:
        def request_confirmation(self, request: ConfirmationRequest) -> str:
            raise RuntimeError("ui exploded")

    base = f"http://{httpserver.host}:{httpserver.port}/v1"
    cfg = Config(
        model=ModelConfig(
            base_url=base, max_retries=0, request_timeout_seconds=30, tool_mode="native"
        )
    )
    with LlamaClient(cfg) as client:
        client.set_native_tools_supported(True)
        agent = Agent(
            client,
            Workspace(tmp_path),
            tool_mode=ToolMode.NATIVE,
            interactive=True,
            confirmation=BadConfirm(),  # type: ignore[arg-type]
            presentation=PlainPresentation(stdout=io.StringIO(), stderr=io.StringIO()),
        )
        result = agent.run("edit")
    # Cancelled path — file unchanged
    assert (tmp_path / "f.py").read_text(encoding="utf-8") == "x = 1\n"
    tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
    assert tool_msgs
    body = json.loads(tool_msgs[0]["content"])
    assert body.get("status") in {"CANCELLED", "cancelled", "FAILED", "DENIED"} or body.get(
        "error_code"
    ) in {"cancelled", "denied"}


def test_plain_presentation_approve_mutation(httpserver: HTTPServer, tmp_path: Path):
    (tmp_path / "f.py").write_text("a = 1\n", encoding="utf-8")
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool = sse_tool_call_body(
        name_parts=["edit_file"],
        arg_parts=[
            json.dumps({"path": "f.py", "old_text": "a = 1", "new_text": "a = 2"})
        ],
        call_id="e1",
        model="m",
    )
    final = sse_chat_body(["edited"], model="m")
    expect_chat_sequence(httpserver, [tool, final])
    out = io.StringIO()
    err = io.StringIO()
    ui = PlainPresentation(stdout=out, stderr=err, input_fn=lambda _p: "a")
    base = f"http://{httpserver.host}:{httpserver.port}/v1"
    cfg = Config(
        model=ModelConfig(
            base_url=base, max_retries=0, request_timeout_seconds=30, tool_mode="native"
        )
    )
    with LlamaClient(cfg) as client:
        client.set_native_tools_supported(True)
        agent = Agent(
            client,
            Workspace(tmp_path),
            tool_mode=ToolMode.NATIVE,
            interactive=True,
            presentation=ui,
            confirmation=ui,
        )
        result = agent.run("edit file")
    assert result.termination.reason is TerminationReason.COMPLETED
    assert (tmp_path / "f.py").read_text(encoding="utf-8") == "a = 2\n"
    assert "Mutation preview" in out.getvalue() or "preview" in out.getvalue().lower()
