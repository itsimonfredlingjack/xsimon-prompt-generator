"""Deterministic OpenAI-compatible server helpers for tests."""

from __future__ import annotations

import json
from typing import Any

from pytest_httpserver import HTTPServer
from werkzeug import Request, Response


def sse_chat_body(chunks: list[str], *, model: str = "test-model", usage: bool = True) -> str:
    """Build an SSE stream body for chat completions (text only)."""
    lines: list[str] = []
    for text in chunks:
        payload: dict[str, Any] = {
            "id": "chatcmpl-test",
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": text} if text else {},
                    "finish_reason": None,
                }
            ],
        }
        lines.append(f"data: {json.dumps(payload)}\n\n")
    final: dict[str, Any] = {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "model": model,
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
    }
    if usage:
        final["usage"] = {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
        }
    lines.append(f"data: {json.dumps(final)}\n\n")
    lines.append("data: [DONE]\n\n")
    return "".join(lines)


def sse_tool_call_body(
    *,
    name_parts: list[str],
    arg_parts: list[str],
    call_id: str = "call_1",
    model: str = "gemma-local",
    text_parts: list[str] | None = None,
) -> str:
    """SSE body with fragmented native tool-call fields."""
    lines: list[str] = []
    if text_parts:
        for text in text_parts:
            payload = {
                "id": "chatcmpl-test",
                "object": "chat.completion.chunk",
                "model": model,
                "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
            }
            lines.append(f"data: {json.dumps(payload)}\n\n")

    # First tool chunk with id + name fragment
    first_name = name_parts[0] if name_parts else ""
    rest_names = name_parts[1:] if len(name_parts) > 1 else []
    first = {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": call_id,
                            "type": "function",
                            "function": {"name": first_name, "arguments": ""},
                        }
                    ]
                },
                "finish_reason": None,
            }
        ],
    }
    lines.append(f"data: {json.dumps(first)}\n\n")
    for n in rest_names:
        payload = {
            "id": "chatcmpl-test",
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": {"tool_calls": [{"index": 0, "function": {"name": n}}]},
                    "finish_reason": None,
                }
            ],
        }
        lines.append(f"data: {json.dumps(payload)}\n\n")
    for a in arg_parts:
        payload = {
            "id": "chatcmpl-test",
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": {"tool_calls": [{"index": 0, "function": {"arguments": a}}]},
                    "finish_reason": None,
                }
            ],
        }
        lines.append(f"data: {json.dumps(payload)}\n\n")
    final = {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "model": model,
        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
    lines.append(f"data: {json.dumps(final)}\n\n")
    lines.append("data: [DONE]\n\n")
    return "".join(lines)


def sse_multi_tool_body(*, model: str = "gemma-local") -> str:
    """Two native tool calls in one response."""
    chunks = []
    for idx, name in enumerate(["read_file", "grep"]):
        payload = {
            "id": "chatcmpl-test",
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": idx,
                                "id": f"call_{idx}",
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": json.dumps(

                                {"path": "a.py"}
                                if name == "read_file"
                                else {"pattern": "x"}

                                    ),
                                },
                            }
                        ]
                    },
                    "finish_reason": None,
                }
            ],
        }
        chunks.append(f"data: {json.dumps(payload)}\n\n")
    final = {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "model": model,
        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
    }
    chunks.append(f"data: {json.dumps(final)}\n\n")
    chunks.append("data: [DONE]\n\n")
    return "".join(chunks)


def expect_health(
    httpserver: HTTPServer,
    *,
    status: int = 200,
    body: dict | str | None = None,
) -> None:
    if body is None:
        body = {"status": "ok"}
    if isinstance(body, dict):
        httpserver.expect_request("/health", method="GET").respond_with_json(
            body, status=status
        )
    else:
        httpserver.expect_request("/health", method="GET").respond_with_data(
            body, status=status, content_type="text/plain"
        )


def expect_models(
    httpserver: HTTPServer,
    model_ids: list[str] | None = None,
    *,
    status: int = 200,
) -> None:
    model_ids = model_ids if model_ids is not None else ["gemma-local"]
    httpserver.expect_request("/v1/models", method="GET").respond_with_json(
        {
            "object": "list",
            "data": [{"id": mid, "object": "model"} for mid in model_ids],
        },
        status=status,
    )


def expect_chat_stream(
    httpserver: HTTPServer,
    chunks: list[str],
    *,
    model: str = "gemma-local",
    status: int = 200,
    capture: list | None = None,
) -> None:
    body = sse_chat_body(chunks, model=model)

    def handler(request: Request) -> Response:
        if capture is not None:
            capture.append(json.loads(request.get_data(as_text=True)))
        return Response(body, status=status, content_type="text/event-stream")

    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_handler(
        handler
    )


def expect_chat_sequence(
    httpserver: HTTPServer,
    bodies: list[str],
    *,
    capture: list | None = None,
) -> None:
    """Respond with successive SSE bodies for multi-round agent tests."""
    idx = {"n": 0}

    def handler(request: Request) -> Response:
        if capture is not None:
            capture.append(json.loads(request.get_data(as_text=True)))
        i = min(idx["n"], len(bodies) - 1)
        idx["n"] += 1
        return Response(bodies[i], status=200, content_type="text/event-stream")

    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_handler(
        handler
    )


def expect_chat_error(
    httpserver: HTTPServer,
    *,
    status: int,
    body: str = "error",
    capture: list | None = None,
) -> None:
    def handler(request: Request) -> Response:
        if capture is not None:
            try:
                capture.append(json.loads(request.get_data(as_text=True)))
            except json.JSONDecodeError:
                capture.append(request.get_data(as_text=True))
        return Response(body, status=status, content_type="application/json")

    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_handler(
        handler
    )
