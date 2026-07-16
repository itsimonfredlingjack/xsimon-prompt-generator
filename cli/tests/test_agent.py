"""Agent loop limits, pairing, events, native/fallback protocol tests."""

from __future__ import annotations

from pathlib import Path

from pytest_httpserver import HTTPServer

from helpers import (
    expect_chat_sequence,
    expect_health,
    expect_models,
    sse_chat_body,
    sse_multi_tool_body,
    sse_tool_call_body,
)
from xsimon.agent import Agent, AgentLimits
from xsimon.client import LlamaClient
from xsimon.config import Config, ModelConfig
from xsimon.events import EventLedger
from xsimon.probe import probe_native_tools, reset_probe_cache
from xsimon.protocol import TerminationReason, ToolMode
from xsimon.workspace import Workspace


def _client(httpserver: HTTPServer, **kwargs) -> LlamaClient:
    base = f"http://{httpserver.host}:{httpserver.port}/v1"
    cfg = Config(
        model=ModelConfig(
            base_url=base,
            api_key="t",
            max_retries=0,
            request_timeout_seconds=5,
            tool_mode=kwargs.pop("tool_mode", "native"),
            **kwargs,
        ),
        workspace=None,
    )
    c = LlamaClient(cfg)
    c.set_native_tools_supported(True)
    return c


def test_ordinary_no_tool_completion(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    expect_chat_sequence(httpserver, [sse_chat_body(["plain answer"], model="m")])
    with _client(httpserver) as client:
        agent = Agent(client, Workspace(tmp_path), tool_mode=ToolMode.NATIVE)
        result = agent.run("What is 2+2?")
    assert result.termination.reason is TerminationReason.COMPLETED
    assert "plain answer" in result.text
    assert result.termination.tool_calls_executed == 0


def test_one_valid_native_tool_call_and_continuation(httpserver: HTTPServer, tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool_sse = sse_tool_call_body(
        name_parts=["read_file"],
        arg_parts=['{"path":', '"src/app.py"}'],
        call_id="call_abc",
        model="m",
    )
    final_sse = sse_chat_body(["Defined in src/app.py lines 1-2."], model="m")
    capture: list = []
    expect_chat_sequence(httpserver, [tool_sse, final_sse], capture=capture)
    with _client(httpserver) as client:
        agent = Agent(client, Workspace(tmp_path), tool_mode=ToolMode.NATIVE)
        result = agent.run("Where is hello defined?")
    assert result.termination.reason is TerminationReason.COMPLETED
    assert "src/app.py" in result.text
    assert result.termination.tool_calls_executed == 1
    # pairing: assistant tool_calls then tool role
    roles = [m["role"] for m in result.messages]
    assert "tool" in roles
    # second request should include tool result
    assert any(m.get("role") == "tool" for m in capture[1]["messages"])


def test_fragmented_streamed_tool_call_fields(httpserver: HTTPServer, tmp_path: Path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool_sse = sse_tool_call_body(
        name_parts=["re", "ad_", "file"],
        arg_parts=['{"pa', 'th":"a.py"}'],
        call_id="call_frag",
        model="m",
    )
    final_sse = sse_chat_body(["ok"], model="m")
    expect_chat_sequence(httpserver, [tool_sse, final_sse])
    with _client(httpserver) as client:
        agent = Agent(client, Workspace(tmp_path), tool_mode=ToolMode.NATIVE)
        result = agent.run("read a")
    assert result.termination.tool_calls_executed == 1
    assert result.termination.reason is TerminationReason.COMPLETED


def test_valid_fallback_tool_call_and_continuation(httpserver: HTTPServer, tmp_path: Path):
    (tmp_path / "a.py").write_text("value=42\n", encoding="utf-8")
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    fallback_text = (
        'Looking up.\n<tool_call>\n{"name":"read_file","arguments":{"path":"a.py"}}\n'
        "</tool_call>"
    )
    bodies = [
        sse_chat_body([fallback_text], model="m"),
        sse_chat_body(["value is 42 in a.py"], model="m"),
    ]
    expect_chat_sequence(httpserver, bodies)
    with _client(httpserver, tool_mode="fallback") as client:
        client.set_native_tools_supported(False)
        agent = Agent(client, Workspace(tmp_path), tool_mode=ToolMode.FALLBACK)
        result = agent.run("What is value?")
    assert result.termination.reason is TerminationReason.COMPLETED
    assert result.termination.tool_calls_executed == 1
    assert "a.py" in result.text


def test_multiple_tool_calls_execute_none(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    bodies = [
        sse_multi_tool_body(model="m"),
        sse_chat_body(["I will only use one tool next time: done."], model="m"),
    ]
    capture: list = []
    expect_chat_sequence(httpserver, bodies, capture=capture)
    with _client(httpserver) as client:
        agent = Agent(client, Workspace(tmp_path), tool_mode=ToolMode.NATIVE)
        result = agent.run("multi")
    # First round failed multi; may complete on second without tools
    assert result.termination.tool_calls_executed == 0
    # Tool results still paired for multi native calls
    tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
    assert len(tool_msgs) >= 2
    assert "MULTIPLE_TOOL_CALLS" in tool_msgs[0]["content"]


def test_wrong_tool_name(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool_sse = sse_tool_call_body(
        name_parts=["delete_file"],
        arg_parts=['{"path":"a.py"}'],
        call_id="c1",
        model="m",
    )
    final = sse_chat_body(["cannot delete"], model="m")
    expect_chat_sequence(httpserver, [tool_sse, final])
    with _client(httpserver) as client:
        agent = Agent(client, Workspace(tmp_path), tool_mode=ToolMode.NATIVE)
        result = agent.run("delete a")
    assert result.termination.tool_calls_executed == 1
    # Unknown tool yields error tool message, then continues
    tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
    assert tool_msgs
    assert "unknown_tool" in tool_msgs[0]["content"]


def test_max_model_rounds(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    # Always request same tool so rounds keep going
    tool_sse = sse_tool_call_body(
        name_parts=["list_files"],
        arg_parts=["{}"],
        call_id="c1",
        model="m",
    )
    expect_chat_sequence(httpserver, [tool_sse] * 20)
    with _client(httpserver) as client:
        agent = Agent(
            client,
            Workspace(tmp_path),
            tool_mode=ToolMode.NATIVE,
            limits=AgentLimits(max_rounds=3, max_tool_calls=20, max_no_progress_rounds=100),
        )
        result = agent.run("list forever")
    assert result.termination.reason is TerminationReason.MAX_ROUNDS
    assert result.termination.rounds == 3


def test_max_tool_calls(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool_sse = sse_tool_call_body(
        name_parts=["list_files"],
        arg_parts=["{}"],
        call_id="c1",
        model="m",
    )
    expect_chat_sequence(httpserver, [tool_sse] * 20)
    with _client(httpserver) as client:
        agent = Agent(
            client,
            Workspace(tmp_path),
            tool_mode=ToolMode.NATIVE,
            limits=AgentLimits(max_rounds=20, max_tool_calls=2, max_no_progress_rounds=100),
        )
        result = agent.run("list")
    assert result.termination.reason is TerminationReason.MAX_TOOL_CALLS
    assert result.termination.tool_calls_executed == 2


def test_repeated_identical_failure_blocks(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    # Missing file twice then final answer
    bad = sse_tool_call_body(
        name_parts=["read_file"],
        arg_parts=['{"path":"nope.py"}'],
        call_id="c1",
        model="m",
    )
    final = sse_chat_body(["gave up"], model="m")
    expect_chat_sequence(httpserver, [bad, bad, bad, final])
    with _client(httpserver) as client:
        agent = Agent(
            client,
            Workspace(tmp_path),
            tool_mode=ToolMode.NATIVE,
            limits=AgentLimits(
                max_rounds=10,
                max_tool_calls=10,
                max_identical_failures=2,
                max_no_progress_rounds=100,
            ),
        )
        result = agent.run("read missing")
    # After 2 failures signature blocked; third still "executes" as denied
    assert result.termination.tool_calls_executed >= 2


def test_no_progress_termination(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    bad = sse_tool_call_body(
        name_parts=["read_file"],
        arg_parts=['{"path":"missing.py"}'],
        call_id="c1",
        model="m",
    )
    expect_chat_sequence(httpserver, [bad] * 10)
    with _client(httpserver) as client:
        agent = Agent(
            client,
            Workspace(tmp_path),
            tool_mode=ToolMode.NATIVE,
            limits=AgentLimits(
                max_rounds=20,
                max_tool_calls=20,
                max_identical_failures=100,
                max_no_progress_rounds=3,
            ),
        )
        result = agent.run("loop")
    assert result.termination.reason is TerminationReason.NO_PROGRESS


def test_valid_tool_call_result_pairing(httpserver: HTTPServer, tmp_path: Path):
    (tmp_path / "f.py").write_text("ok\n", encoding="utf-8")
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool_sse = sse_tool_call_body(
        name_parts=["read_file"],
        arg_parts=['{"path":"f.py"}'],
        call_id="pair_id_9",
        model="m",
    )
    final = sse_chat_body(["done"], model="m")
    expect_chat_sequence(httpserver, [tool_sse, final])
    with _client(httpserver) as client:
        agent = Agent(client, Workspace(tmp_path), tool_mode=ToolMode.NATIVE)
        result = agent.run("read")
    # Find assistant with tool_calls and matching tool message
    assistant = next(m for m in result.messages if m.get("tool_calls"))
    tid = assistant["tool_calls"][0]["id"]
    tool = next(m for m in result.messages if m.get("role") == "tool")
    assert tool["tool_call_id"] == tid == "pair_id_9"


def test_interrupted_generation(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])

    def handler(request):
        from werkzeug import Response

        cancel_body = sse_chat_body(["partial"], model="m")
        return Response(cancel_body, status=200, content_type="text/event-stream")

    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_handler(
        handler
    )
    with _client(httpserver) as client:
        agent = Agent(client, Workspace(tmp_path), tool_mode=ToolMode.NATIVE)
        flag = [True]  # already cancelled before/during
        result = agent.run("hi", cancel_flag=flag)
    assert result.termination.reason is TerminationReason.CANCELLED


def test_interrupted_tool_round_cancelled_result(httpserver: HTTPServer, tmp_path: Path):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool_sse = sse_tool_call_body(
        name_parts=["list_files"],
        arg_parts=["{}"],
        call_id="cancel_me",
        model="m",
    )
    expect_chat_sequence(httpserver, [tool_sse])
    with _client(httpserver) as client:
        agent = Agent(client, Workspace(tmp_path), tool_mode=ToolMode.NATIVE)

        # Cancel as soon as tool is about to run by pre-setting after model returns —
        # simulate cancel_flag set mid-loop via monkeypatch on registry.execute
        original_execute = agent.registry.execute

        def wrap(call, workspace, **_kwargs):
            raise KeyboardInterrupt

        agent.registry.execute = wrap  # type: ignore[method-assign]
        result = agent.run("list")
        agent.registry.execute = original_execute  # type: ignore[method-assign]
    assert result.termination.reason is TerminationReason.CANCELLED
    tool_msgs = [m for m in result.messages if m.get("role") == "tool"]
    assert tool_msgs
    assert "cancelled" in tool_msgs[0]["content"].lower() or "CANCELLED" in tool_msgs[0]["content"]


def test_append_only_event_ordering(httpserver: HTTPServer, tmp_path: Path):
    (tmp_path / "a.py").write_text("x\n", encoding="utf-8")
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    tool_sse = sse_tool_call_body(
        name_parts=["read_file"],
        arg_parts=['{"path":"a.py"}'],
        call_id="e1",
        model="m",
    )
    final = sse_chat_body(["done"], model="m")
    expect_chat_sequence(httpserver, [tool_sse, final])
    ledger = EventLedger()
    with _client(httpserver) as client:
        agent = Agent(
            client, Workspace(tmp_path), tool_mode=ToolMode.NATIVE, ledger=ledger
        )
        agent.run("go")
    kinds = ledger.kinds()
    # Context/runtime discovery events may precede the first model request.
    assert "model.requested" in kinds
    assert kinds.index("model.requested") < kinds.index("model.completed")
    assert "model.completed" in kinds
    assert "tool.requested" in kinds
    assert "tool.started" in kinds
    assert "tool.completed" in kinds
    assert kinds[-1] == "agent.terminated"
    # append-only: timestamps non-decreasing
    times = [e.timestamp for e in ledger.all()]
    assert times == sorted(times)


def test_native_probe_success(httpserver: HTTPServer):
    reset_probe_cache()
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    probe_call = sse_tool_call_body(
        name_parts=["echo_value"],
        arg_parts=['{"value":"ping"}'],
        call_id="probe1",
        model="m",
    )
    cont = sse_chat_body(["probe ok"], model="m")
    expect_chat_sequence(httpserver, [probe_call, cont])
    with _client(httpserver) as client:
        client.set_native_tools_supported(None)
        result = probe_native_tools(client, force=True)
    assert result is True


def test_native_probe_failure_selecting_fallback(httpserver: HTTPServer):
    reset_probe_cache()
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    # Model ignores tools and answers in text
    expect_chat_sequence(httpserver, [sse_chat_body(["no tools for you"], model="m")])
    with _client(httpserver) as client:
        client.set_native_tools_supported(None)
        result = probe_native_tools(client, force=True)
    assert result is False


def test_unavailable_server_does_not_falsely_report_probe_success():
    reset_probe_cache()
    cfg = Config(
        model=ModelConfig(
            base_url="http://127.0.0.1:1/v1",
            request_timeout_seconds=0.3,
            max_retries=0,
        )
    )
    with LlamaClient(cfg) as client:
        result = probe_native_tools(client, force=True)
    assert result is None  # not run / unavailable — not True
