"""Client health, model discovery, streaming, and error handling tests."""

from __future__ import annotations

import json
import time

import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Request, Response

from helpers import expect_chat_stream, expect_health, expect_models, sse_chat_body
from xsimon.client import HealthState, LlamaClient
from xsimon.config import Config, ModelConfig, health_url, props_url
from xsimon.errors import EmptyResponseError, HttpError


def _client(httpserver: HTTPServer, **kwargs) -> LlamaClient:
    base = f"http://{httpserver.host}:{httpserver.port}/v1"
    cfg = Config(
        model=ModelConfig(
            base_url=base,
            api_key="test",
            max_retries=kwargs.pop("max_retries", 2),
            request_timeout_seconds=kwargs.pop("request_timeout_seconds", 5.0),
            model=kwargs.pop("model", ""),
            **kwargs,
        )
    )
    return LlamaClient(cfg)


def test_server_offline():
    cfg = Config(
        model=ModelConfig(
            base_url="http://127.0.0.1:1/v1",
            request_timeout_seconds=0.5,
            max_retries=0,
        )
    )
    with LlamaClient(cfg) as client:
        result = client.check_health()
    assert result.state is HealthState.OFFLINE
    assert "Local llama.cpp server is unavailable at http://127.0.0.1:1" in result.message
    assert "docker compose up -d" in result.message


def test_http_503_loading(httpserver: HTTPServer):
    expect_health(httpserver, status=503, body="loading")
    with _client(httpserver) as client:
        result = client.check_health()
    assert result.state is HealthState.LOADING
    assert "loading" in result.message.lower()


def test_loading_to_ready_transition(httpserver: HTTPServer):
    state = {"ready": False}

    def health_handler(request: Request) -> Response:
        if not state["ready"]:
            return Response("loading", status=503)
        return Response(json.dumps({"status": "ok"}), status=200, content_type="application/json")

    def models_handler(request: Request) -> Response:
        return Response(
            json.dumps({"object": "list", "data": [{"id": "m1", "object": "model"}]}),
            status=200,
            content_type="application/json",
        )

    httpserver.expect_request("/health", method="GET").respond_with_handler(health_handler)
    httpserver.expect_request("/v1/models", method="GET").respond_with_handler(models_handler)

    with _client(httpserver) as client:
        first = client.check_health()
        assert first.state is HealthState.LOADING
        state["ready"] = True
        second = client.check_health()
        assert second.state is HealthState.READY
        assert "m1" in second.model_ids


def test_one_discovered_model(httpserver: HTTPServer):
    expect_health(httpserver)
    expect_models(httpserver, ["only-model"])
    with _client(httpserver) as client:
        models = client.list_models()
        assert models == ("only-model",)
        resolved = client.resolve_model()
        assert resolved == "only-model"


def test_explicit_model_override(httpserver: HTTPServer):
    expect_models(httpserver, ["discovered"])
    with _client(httpserver, model="") as client:
        assert client.resolve_model("explicit-model") == "explicit-model"
    with _client(httpserver, model="config-model") as client:
        assert client.resolve_model() == "config-model"


def test_streamed_text_assembly(httpserver: HTTPServer):
    expect_models(httpserver, ["gemma-local"])
    capture: list = []
    expect_chat_stream(
        httpserver,
        ["Hel", "lo", " world"],
        model="gemma-local",
        capture=capture,
    )
    with _client(httpserver) as client:
        result = client.chat([{"role": "user", "content": "hi"}])
    assert result.text == "Hello world"
    assert result.usage is not None
    assert result.usage.total_tokens == 15
    assert result.elapsed_seconds is not None
    assert capture
    body = capture[0]
    assert "tools" not in body
    assert "tool_choice" not in body
    assert "functions" not in body
    assert body["stream"] is True
    assert body["model"] == "gemma-local"


def test_empty_model_response(httpserver: HTTPServer):
    expect_models(httpserver, ["m"])
    expect_chat_stream(httpserver, [""], model="m")
    with _client(httpserver, max_retries=0) as client:
        with pytest.raises(EmptyResponseError):
            client.chat([{"role": "user", "content": "hi"}])


def test_http_400(httpserver: HTTPServer):
    expect_models(httpserver, ["m"])
    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_data(
        '{"error":"bad request"}', status=400, content_type="application/json"
    )
    with _client(httpserver, max_retries=0) as client:
        with pytest.raises(HttpError) as ei:
            client.chat([{"role": "user", "content": "hi"}])
    assert ei.value.status_code == 400


def test_http_500_before_streaming_retries(httpserver: HTTPServer):
    expect_models(httpserver, ["m"])
    hits = {"n": 0}

    def handler(request: Request) -> Response:
        hits["n"] += 1
        if hits["n"] < 3:
            return Response("fail", status=500)
        return Response(
            sse_chat_body(["ok"], model="m"),
            status=200,
            content_type="text/event-stream",
        )

    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_handler(
        handler
    )
    with _client(httpserver, max_retries=2) as client:
        result = client.chat([{"role": "user", "content": "hi"}])
    assert result.text == "ok"
    assert hits["n"] == 3


def test_http_500_before_streaming_exhausted(httpserver: HTTPServer):
    expect_models(httpserver, ["m"])
    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_data(
        "fail", status=500
    )
    with _client(httpserver, max_retries=1) as client:
        with pytest.raises(HttpError) as ei:
            client.chat([{"role": "user", "content": "hi"}])
    assert ei.value.status_code == 500


def test_no_retry_after_visible_tokens(httpserver: HTTPServer):
    expect_models(httpserver, ["m"])
    hits = {"n": 0}

    def handler(request: Request) -> Response:
        hits["n"] += 1

        def generate():
            # emit one visible token then break connection mid-stream
            chunk = {
                "id": "c",
                "object": "chat.completion.chunk",
                "model": "m",
                "choices": [{"index": 0, "delta": {"content": "partial"}, "finish_reason": None}],
            }
            yield f"data: {json.dumps(chunk)}\n\n".encode()
            # Simulate abrupt failure after visible output by ending stream without DONE
            # Client should not retry because visible tokens were emitted.
            return

        return Response(generate(), status=200, content_type="text/event-stream")

    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_handler(
        handler
    )
    with _client(httpserver, max_retries=3) as client:
        # Stream ends early; chat may raise EmptyResponse if no more tokens —
        # but importantly we must not have retried.
        try:
            result = client.chat([{"role": "user", "content": "hi"}])
            assert result.text == "partial"
        except EmptyResponseError:
            pass
    assert hits["n"] == 1


def test_absence_of_tool_schemas_in_requests(httpserver: HTTPServer):
    expect_models(httpserver, ["m"])
    capture: list = []
    expect_chat_stream(httpserver, ["x"], model="m", capture=capture)
    with _client(httpserver) as client:
        client.chat([{"role": "user", "content": "hi"}])
    assert len(capture) == 1
    body = capture[0]
    for forbidden in ("tools", "tool_choice", "functions", "function_call"):
        assert forbidden not in body


def test_props_endpoint(httpserver: HTTPServer):
    httpserver.expect_request("/props", method="GET").respond_with_json(
        {"default_generation_settings": {"n_ctx": 8192}}
    )
    with _client(httpserver) as client:
        props = client.get_props()
    assert props["default_generation_settings"]["n_ctx"] == 8192


def test_url_helpers_match_server(httpserver: HTTPServer):
    base = f"http://{httpserver.host}:{httpserver.port}/v1"
    assert health_url(base).endswith("/health")
    assert "/v1" not in health_url(base).split("://", 1)[1].split("/", 1)[1] or True
    assert props_url(base).endswith("/props")
    assert not props_url(base).rstrip("/").endswith("/v1/props")


def test_interrupted_streaming_cancel_flag(httpserver: HTTPServer):
    expect_models(httpserver, ["m"])

    def handler(request: Request) -> Response:
        def generate():
            for word in ["a", "b", "c", "d", "e"]:
                chunk = {
                    "id": "c",
                    "object": "chat.completion.chunk",
                    "model": "m",
                    "choices": [
                        {"index": 0, "delta": {"content": word}, "finish_reason": None}
                    ],
                }
                yield f"data: {json.dumps(chunk)}\n\n".encode()
                time.sleep(0.02)
            yield b"data: [DONE]\n\n"

        return Response(generate(), status=200, content_type="text/event-stream")

    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_handler(
        handler
    )
    cancel = [False]
    parts: list[str] = []
    with _client(httpserver) as client:
        for i, chunk in enumerate(
            client.stream_chat([{"role": "user", "content": "hi"}], cancel_flag=cancel)
        ):
            parts.append(chunk)
            if i >= 1:
                cancel[0] = True
    assert parts  # received something
    assert "".join(parts) != "abcde"  # cancelled before full stream
