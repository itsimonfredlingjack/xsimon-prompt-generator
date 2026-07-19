"""Deterministic Phase 5.5 UI smoke: semantic events → plain presentation."""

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
from xsimon import __version__
from xsimon.agent import Agent
from xsimon.client import LlamaClient
from xsimon.config import Config, ModelConfig
from xsimon.protocol import TerminationReason, ToolMode
from xsimon.tools.registry import default_registry
from xsimon.ui.plain import PlainPresentation
from xsimon.ui.state import StatusState
from xsimon.workspace import Workspace


def test_version_is_at_least_phase_55():
    # Phase 6 bumps package version; ensure we remain on the 0.x line.
    parts = [int(p) for p in __version__.split(".")[:3]]
    assert parts >= [0, 5, 5]


def test_registry_still_six_tools():
    assert set(default_registry().names()) == {
        "list_files",
        "read_file",
        "grep",
        "edit_file",
        "write_file",
        "shell",
    }
    assert len(default_registry().names()) == 6


def test_smoke_plain_ui_flow(httpserver: HTTPServer, tmp_path: Path):
    """Drive fake events + one approved command through plain UI."""
    out = io.StringIO()
    err = io.StringIO()
    answers = iter(["a"])  # approve command
    ui = PlainPresentation(stdout=out, stderr=err, input_fn=lambda _p: next(answers))

    # 1 user message
    ui.show_user_message("Run tests")
    # 2 thinking
    ui.set_status("Thinking", round=1)
    assert ui.state.status is StatusState.THINKING
    # 3 stream assistant
    ui.assistant_fragment("I will run tests.")
    ui.finalize_activity()
    # 4 read activity via event
    ui.publish_event("tool.completed", tool="read_file", summary="ok · 10 lines")
    # 5-8 command preview + approve + streams + finalize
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
    final = sse_chat_body(["All good"], model="m")
    expect_chat_sequence(httpserver, [tool, final])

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
        result = agent.run("compile")

    assert result.termination.reason is TerminationReason.COMPLETED
    # Scrollback has structured items; no ANSI in view models
    for item in ui.state.scrollback:
        assert "\x1b" not in item.title
        assert "\x1b" not in item.body
    # Idle after agent.terminated
    assert ui.state.status is StatusState.IDLE or not ui.state.busy
    # Output readable without cursor addressing for pipes
    assert "\x1b[" not in out.getvalue() or "\x1b[0m" in out.getvalue()  # allow color only if any
    # Prefer: plain path should not emit CSI sequences for movement
    assert "\x1b[?1049" not in out.getvalue()  # no alt screen
    assert "\x1b[2J" not in out.getvalue()


def test_shell_schema_unchanged():
    from xsimon.tools import shell as shell_mod

    schema = shell_mod.SCHEMA
    assert schema["type"] == "object"
    assert "argv" in schema["properties"]
    assert schema["additionalProperties"] is False
    # operator host policy adds optional `command` (bash -lc); still no env/sandbox
    assert set(schema["properties"].keys()) <= {"argv", "cwd", "timeout_seconds", "command"}
    assert "env" not in schema["properties"]
    assert "sandbox" not in schema["properties"]
