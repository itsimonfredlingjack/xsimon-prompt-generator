"""CLI one-shot and REPL multi-turn tests."""

from __future__ import annotations

import io

import pytest
from pytest_httpserver import HTTPServer

from helpers import expect_chat_stream, expect_health, expect_models
from xsimon.cli import main
from xsimon.client import LlamaClient
from xsimon.config import Config, ModelConfig
from xsimon.exit_codes import HTTP_ERROR, SERVER_LOADING, SERVER_OFFLINE, SUCCESS
from xsimon.repl import run_repl


def _base(httpserver: HTTPServer) -> str:
    return f"http://{httpserver.host}:{httpserver.port}/v1"


def test_oneshot_streams_to_stdout(httpserver: HTTPServer, capsys: pytest.CaptureFixture[str]):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    expect_chat_stream(httpserver, ["xsimon", " online"], model="m")
    code = main([
        "--base-url",
        _base(httpserver),
        "--no-agent",
        "-p",
        "Reply with exactly: xsimon online",
    ])
    assert code == SUCCESS
    out = capsys.readouterr().out
    assert "xsimon online" in out


def test_oneshot_offline_nonzero():
    code = main(
        [
            "--base-url",
            "http://127.0.0.1:1/v1",
            "--timeout",
            "0.3",
            "--max-retries",
            "0",
            "--no-agent", "-p",
            "hello",
        ]
    )
    assert code == SERVER_OFFLINE


def test_oneshot_loading_nonzero(httpserver: HTTPServer):
    expect_health(httpserver, status=503, body="loading")
    code = main(["--base-url", _base(httpserver), "--no-agent", "-p", "hello"])
    assert code == SERVER_LOADING


def test_health_ready(httpserver: HTTPServer, capsys: pytest.CaptureFixture[str]):
    expect_health(httpserver)
    expect_models(httpserver, ["gemma"])
    code = main(["--base-url", _base(httpserver), "--health"])
    assert code == SUCCESS
    out = capsys.readouterr().out
    assert "ready" in out
    assert "gemma" in out


def test_health_offline(capsys: pytest.CaptureFixture[str]):
    code = main(["--base-url", "http://127.0.0.1:1/v1", "--timeout", "0.3", "--health"])
    assert code == SERVER_OFFLINE
    err = capsys.readouterr()
    # message may be on stdout from health formatter
    combined = err.out + err.err
    assert "unavailable" in combined.lower() or "offline" in combined.lower()


def test_multiple_repl_turns(httpserver: HTTPServer):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    # two chat turns
    capture: list = []
    import json

    from werkzeug import Request, Response

    from helpers import sse_chat_body

    replies = [
        sse_chat_body(["one"], model="m"),
        sse_chat_body(["two"], model="m"),
    ]
    idx = {"n": 0}

    def handler(request: Request) -> Response:
        capture.append(json.loads(request.get_data(as_text=True)))
        body = replies[min(idx["n"], len(replies) - 1)]
        idx["n"] += 1
        return Response(body, status=200, content_type="text/event-stream")

    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_handler(
        handler
    )

    cfg = Config(
        model=ModelConfig(
            base_url=_base(httpserver),
            api_key="t",
            max_retries=0,
            request_timeout_seconds=5,
        )
    )
    inputs = iter(["hello", "again", "/quit"])
    stdout = io.StringIO()
    stderr = io.StringIO()

    with LlamaClient(cfg) as client:
        code = run_repl(
            client,
            agent_enabled=False,
            stdout=stdout,
            stderr=stderr,
            input_fn=lambda _p: next(inputs),
        )
    assert code == 0
    out = stdout.getvalue()
    assert "one" in out
    assert "two" in out
    assert len(capture) == 2
    # second turn should include prior assistant message
    assert len(capture[1]["messages"]) >= 3


def test_repl_health_command(httpserver: HTTPServer):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    cfg = Config(
        model=ModelConfig(base_url=_base(httpserver), max_retries=0, request_timeout_seconds=5)
    )
    inputs = iter(["/health", "/quit"])
    stdout = io.StringIO()
    with LlamaClient(cfg) as client:
        code = run_repl(
            client,
            agent_enabled=False,
            stdout=stdout,
            stderr=io.StringIO(),
            input_fn=lambda _p: next(inputs),
        )
    assert code == 0
    assert "ready" in stdout.getvalue()


def test_repl_stays_open_when_offline():
    cfg = Config(
        model=ModelConfig(
            base_url="http://127.0.0.1:1/v1",
            max_retries=0,
            request_timeout_seconds=0.3,
        )
    )
    inputs = iter(["hello", "/quit"])
    stdout = io.StringIO()
    stderr = io.StringIO()
    with LlamaClient(cfg) as client:
        code = run_repl(
            client,
            agent_enabled=False,
            stdout=stdout,
            stderr=stderr,
            input_fn=lambda _p: next(inputs),
        )
    assert code == 0
    assert "unavailable" in stderr.getvalue()


def test_oneshot_http_400(httpserver: HTTPServer):
    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_data(
        '{"error":"bad"}', status=400, content_type="application/json"
    )
    code = main(["--base-url", _base(httpserver), "--max-retries", "0", "--no-agent", "-p", "hi"])
    assert code == HTTP_ERROR


def test_cli_model_override(httpserver: HTTPServer):
    expect_health(httpserver)
    expect_models(httpserver, ["discovered"])
    capture: list = []
    expect_chat_stream(httpserver, ["ok"], model="cli-model", capture=capture)
    code = main(
        [
            "--base-url",
            _base(httpserver),
            "--model",
            "cli-model",
            "--no-agent", "-p",
            "hi",
        ]
    )
    assert code == SUCCESS
    assert capture[0]["model"] == "cli-model"
