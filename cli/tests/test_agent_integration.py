"""Integration-style Phase 2 tests preserving Phase 1 chat behavior."""

from __future__ import annotations

from pathlib import Path

from pytest_httpserver import HTTPServer

from helpers import (
    expect_chat_sequence,
    expect_chat_stream,
    expect_health,
    expect_models,
    sse_chat_body,
    sse_tool_call_body,
)
from xsimon.agent import Agent
from xsimon.cli import main
from xsimon.client import LlamaClient
from xsimon.config import Config, ModelConfig
from xsimon.protocol import TerminationReason, ToolMode
from xsimon.workspace import Workspace


def test_phase1_text_only_still_works(httpserver: HTTPServer, capsys):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    capture: list = []
    expect_chat_stream(httpserver, ["hello ", "world"], model="m", capture=capture)
    code = main(
        [
            "--base-url",
            f"http://{httpserver.host}:{httpserver.port}/v1",
            "--no-agent",
            "-p",
            "hi",
        ]
    )
    assert code == 0
    assert "hello world" in capsys.readouterr().out
    # plain path must not send tools
    assert "tools" not in capture[0]


def test_agent_oneshot_with_tools(httpserver: HTTPServer, tmp_path: Path, capsys, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "ai.py").write_text(
        "export function createLmStudioProvider() { return 1; }\n",
        encoding="utf-8",
    )
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool_sse = sse_tool_call_body(
        name_parts=["grep"],
        arg_parts=['{"pattern":"createLmStudioProvider"}'],
        call_id="g1",
        model="m",
    )
    final = sse_chat_body(
        ["Found in src/ai.py line 1: defines createLmStudioProvider."],
        model="m",
    )
    expect_chat_sequence(httpserver, [tool_sse, final])
    monkeypatch.chdir(tmp_path)
    # Skip live probe
    from xsimon.client import LlamaClient as LC

    orig_init = LC.__init__

    def patched_init(self, *a, **k):
        orig_init(self, *a, **k)
        self.set_native_tools_supported(True)

    monkeypatch.setattr(LC, "__init__", patched_init)

    code = main(
        [
            "--base-url",
            f"http://{httpserver.host}:{httpserver.port}/v1",
            "--tool-mode",
            "native",
            "--workspace",
            str(tmp_path),
            "-p",
            "Find createLmStudioProvider",
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "src/ai.py" in out


def test_fallback_prose_does_not_fire_in_agent(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    text = 'Consider using <tool_call> without closing — actually the answer is 42.'
    # incomplete / not matching rigid form
    expect_chat_sequence(httpserver, [sse_chat_body([text], model="m")])
    cfg = Config(
        model=ModelConfig(
            base_url=f"http://{httpserver.host}:{httpserver.port}/v1",
            max_retries=0,
            tool_mode="fallback",
        )
    )
    with LlamaClient(cfg) as client:
        client.set_native_tools_supported(False)
        agent = Agent(client, Workspace(tmp_path), tool_mode=ToolMode.FALLBACK)
        result = agent.run("q")
    assert result.termination.reason is TerminationReason.COMPLETED
    assert result.termination.tool_calls_executed == 0
