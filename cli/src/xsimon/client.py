"""HTTP client for a local llama.cpp OpenAI-compatible server."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import httpx

from xsimon.config import (
    Config,
    chat_completions_url,
    health_url,
    models_url,
    props_url,
    server_root_url,
    slots_url,
    tokenize_url,
)
from xsimon.errors import EmptyResponseError, HttpError, ServerLoadingError, ServerOfflineError
from xsimon.protocol import ModelResponse, ToolCall, ToolCallSource
from xsimon.tool_parse import tool_calls_from_native_fragments

OFFLINE_HINT_TEMPLATE = """Local llama.cpp server is unavailable at {display_url}.

Start it with:
  cd ~/llama-cpp && docker compose up -d
"""


class HealthState(StrEnum):
    READY = "ready"
    LOADING = "loading"
    OFFLINE = "offline"


@dataclass(frozen=True, slots=True)
class HealthResult:
    state: HealthState
    message: str
    model_ids: tuple[str, ...] = ()
    status_code: int | None = None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class UsageInfo:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


@dataclass(slots=True)
class ChatResult:
    text: str
    model: str
    usage: UsageInfo | None = None
    elapsed_seconds: float | None = None
    finish_reason: str | None = None


@dataclass
class StreamState:
    """Tracks stream progress for retry policy and tool-call assembly."""

    visible_emitted: bool = False
    text_parts: list[str] = field(default_factory=list)
    usage: UsageInfo | None = None
    finish_reason: str | None = None
    model: str | None = None
    # index -> {id, name, arguments}
    tool_fragments: dict[int, dict[str, str]] = field(default_factory=dict)


def display_base(base_url: str) -> str:
    """Human-facing host root (without trailing /v1)."""
    return server_root_url(base_url) or base_url


def offline_message(base_url: str) -> str:
    return OFFLINE_HINT_TEMPLATE.format(display_url=display_base(base_url))


def _auth_headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


class LlamaClient:
    """Thin client around llama.cpp server endpoints."""

    def __init__(
        self,
        config: Config,
        *,
        transport: httpx.BaseTransport | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.config = config
        self._owns_client = client is None
        timeout = httpx.Timeout(config.model.request_timeout_seconds)
        self._client = client or httpx.Client(
            timeout=timeout,
            headers=_auth_headers(config.model.api_key),
            transport=transport,
            follow_redirects=True,
        )
        self._last_stream_state: StreamState | None = None
        # Process-level native tool probe cache: None=unknown, True/False
        self._native_tools_supported: bool | None = None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> LlamaClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _get(self, url: str) -> httpx.Response:
        try:
            return self._client.get(url)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.NetworkError) as exc:
            raise ServerOfflineError(offline_message(self.config.base_url)) from exc
        except httpx.TimeoutException as exc:
            raise ServerOfflineError(offline_message(self.config.base_url)) from exc

    def check_health(self) -> HealthResult:
        """Probe health with distinct ready / loading / offline states."""
        base = self.config.base_url
        try:
            response = self._get(health_url(base))
        except ServerOfflineError:
            return HealthResult(
                state=HealthState.OFFLINE,
                message=offline_message(base),
            )

        if response.status_code == 503:
            detail = _safe_text(response)
            return HealthResult(
                state=HealthState.LOADING,
                message="Local llama.cpp server is loading the model.",
                status_code=503,
                detail=detail or None,
            )

        if response.status_code >= 500:
            return HealthResult(
                state=HealthState.LOADING,
                message=f"Local llama.cpp server returned HTTP {response.status_code} (not ready).",
                status_code=response.status_code,
                detail=_safe_text(response) or None,
            )

        if response.status_code != 200:
            return HealthResult(
                state=HealthState.LOADING,
                message=(
                    f"Local llama.cpp server health check returned "
                    f"HTTP {response.status_code}."
                ),
                status_code=response.status_code,
                detail=_safe_text(response) or None,
            )

        model_ids = self._try_list_models()
        body = _safe_json(response)
        status = ""
        if isinstance(body, dict):
            status = str(body.get("status", "")).lower()
        if status == "loading":
            return HealthResult(
                state=HealthState.LOADING,
                message="Local llama.cpp server is loading the model.",
                status_code=200,
                model_ids=model_ids,
            )

        return HealthResult(
            state=HealthState.READY,
            message="Local llama.cpp server is ready.",
            model_ids=model_ids,
            status_code=200,
        )

    def _try_list_models(self) -> tuple[str, ...]:
        try:
            return self.list_models()
        except (ServerOfflineError, ServerLoadingError, HttpError):
            return ()

    def tokenize(self, text: str) -> int | None:
        """Return token count via llama.cpp /tokenize, or None if unavailable.

        Never raises for offline servers — callers use fallback estimation.
        """
        if not isinstance(text, str):
            text = str(text)
        url = tokenize_url(self.config.base_url)
        try:
            response = self._client.post(url, json={"content": text})
        except Exception:
            return None
        if response.status_code != 200:
            # Some builds use "tokens" field with list; try alternate body
            try:
                response = self._client.post(url, json={"text": text})
            except Exception:
                return None
            if response.status_code != 200:
                return None
        data = _safe_json(response)
        if not isinstance(data, dict):
            return None
        if "tokens" in data:
            tokens = data["tokens"]
            if isinstance(tokens, list):
                return len(tokens)
            if isinstance(tokens, int):
                return tokens
        if "count" in data and isinstance(data["count"], int):
            return data["count"]
        if "n_tokens" in data and isinstance(data["n_tokens"], int):
            return data["n_tokens"]
        return None

    def list_models(self) -> tuple[str, ...]:
        response = self._get(models_url(self.config.base_url))
        if response.status_code == 503:
            raise ServerLoadingError("Local llama.cpp server is loading the model.")
        if response.status_code != 200:
            raise HttpError(
                f"Failed to list models: HTTP {response.status_code}",
                status_code=response.status_code,
            )
        data = _safe_json(response)
        if not isinstance(data, dict):
            return ()
        items = data.get("data") or []
        ids: list[str] = []
        for item in items:
            if isinstance(item, dict) and item.get("id"):
                ids.append(str(item["id"]))
        return tuple(ids)

    def get_props(self) -> dict[str, Any]:
        response = self._get(props_url(self.config.base_url))
        if response.status_code == 503:
            raise ServerLoadingError("Local llama.cpp server is loading the model.")
        if response.status_code != 200:
            raise HttpError(
                f"Failed to get props: HTTP {response.status_code}",
                status_code=response.status_code,
            )
        data = _safe_json(response)
        return data if isinstance(data, dict) else {}

    def get_slots(self) -> list[Any]:
        """Return llama.cpp /slots list, or [] if unavailable."""
        try:
            response = self._get(slots_url(self.config.base_url))
        except (ServerOfflineError, ServerLoadingError):
            return []
        if response.status_code != 200:
            return []
        data = _safe_json(response)
        return data if isinstance(data, list) else []

    def discover_runtime_capabilities(self) -> Any:
        """Discover effective context from /slots and /props (safe on failure)."""
        from xsimon.context import discover_runtime_capabilities

        props: dict[str, Any] | None = None
        slots: list[Any] | None = None
        model_id = ""
        try:
            props = self.get_props()
        except Exception:
            props = None
        try:
            slots = self.get_slots()
        except Exception:
            slots = None
        try:
            models = self.list_models()
            if models:
                model_id = models[0]
        except Exception:
            model_id = self.config.model.model or ""
        return discover_runtime_capabilities(
            configured_context_window=self.config.model.context_window,
            props=props,
            slots=slots,
            model_id=model_id or self.config.model.model or "",
        )

    def resolve_model(self, override: str | None = None) -> str:
        """Return explicit model, config model, or first discovered model id."""
        if override:
            return override
        if self.config.model.model:
            return self.config.model.model
        models = self.list_models()
        if not models:
            raise HttpError("No models available from /v1/models.")
        return models[0]

    def stream_chat(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        model: str | None = None,
        cancel_flag: list[bool] | None = None,
    ) -> Iterator[str]:
        """Stream assistant text deltas (Phase 1 plain chat — no tools)."""
        model_id = self.resolve_model(model)
        payload = self._build_chat_payload(messages, model_id, tools=None)
        state = StreamState(model=model_id)
        yield from self._stream_with_retries(payload, state, cancel_flag=cancel_flag)
        self._last_stream_state = state

    def chat(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        model: str | None = None,
        on_token: Callable[[str], Any] | None = None,
        cancel_flag: list[bool] | None = None,
    ) -> ChatResult:
        """Collect a full streamed text completion (no tools)."""
        started = time.perf_counter()
        parts: list[str] = []
        for chunk in self.stream_chat(messages, model=model, cancel_flag=cancel_flag):
            parts.append(chunk)
            if on_token is not None:
                on_token(chunk)
        text = "".join(parts)
        elapsed = time.perf_counter() - started
        state = self._last_stream_state
        if not text.strip():
            raise EmptyResponseError("Model returned an empty response.")
        return ChatResult(
            text=text,
            model=(state.model if state and state.model else self.resolve_model(model)),
            usage=state.usage if state else None,
            elapsed_seconds=elapsed,
            finish_reason=state.finish_reason if state else None,
        )

    def complete(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        model: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        on_token: Callable[[str], Any] | None = None,
        cancel_flag: list[bool] | None = None,
        parallel_tool_calls: bool = False,
    ) -> ModelResponse:
        """Stream a completion and return structured ModelResponse (with tool calls)."""
        model_id = self.resolve_model(model)
        payload = self._build_chat_payload(
            messages,
            model_id,
            tools=tools,
            tool_choice=tool_choice,
            parallel_tool_calls=parallel_tool_calls,
        )
        state = StreamState(model=model_id)
        started = time.perf_counter()
        for chunk in self._stream_with_retries(payload, state, cancel_flag=cancel_flag):
            if on_token is not None and chunk:
                on_token(chunk)
        elapsed = time.perf_counter() - started
        self._last_stream_state = state
        text = "".join(state.text_parts)
        tool_calls = tuple(tool_calls_from_native_fragments(state.tool_fragments))
        usage_dict = None
        if state.usage is not None:
            usage_dict = {
                "prompt_tokens": state.usage.prompt_tokens,
                "completion_tokens": state.usage.completion_tokens,
                "total_tokens": state.usage.total_tokens,
            }
        raw_msg: dict[str, Any] = {"role": "assistant", "content": text or None}
        if tool_calls:
            raw_msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.arguments_raw},
                }
                for tc in tool_calls
            ]
        return ModelResponse(
            text=text,
            tool_calls=tool_calls,
            finish_reason=state.finish_reason,
            model=state.model or model_id,
            usage=usage_dict,
            elapsed_seconds=elapsed,
            raw_assistant_message=raw_msg,
        )

    def set_native_tools_supported(self, value: bool | None) -> None:
        self._native_tools_supported = value

    def get_native_tools_supported(self) -> bool | None:
        return self._native_tools_supported

    def _stream_with_retries(
        self,
        payload: dict[str, Any],
        state: StreamState,
        *,
        cancel_flag: list[bool] | None = None,
    ) -> Iterator[str]:
        attempts = self.config.model.max_retries + 1
        last_error: Exception | None = None

        for attempt in range(attempts):
            state.visible_emitted = False
            state.text_parts.clear()
            state.tool_fragments.clear()
            state.usage = None
            state.finish_reason = None
            try:
                yield from self._stream_once(payload, state, cancel_flag=cancel_flag)
                return
            except (ServerOfflineError, ServerLoadingError, HttpError) as exc:
                last_error = exc
                if state.visible_emitted or state.tool_fragments:
                    raise
                if attempt + 1 >= attempts:
                    raise
                time.sleep(min(0.05 * (attempt + 1), 0.5))
            except httpx.TimeoutException as exc:
                last_error = ServerOfflineError(offline_message(self.config.base_url))
                if state.visible_emitted or state.tool_fragments:
                    raise last_error from exc
                if attempt + 1 >= attempts:
                    raise last_error from exc
                time.sleep(min(0.05 * (attempt + 1), 0.5))

        if last_error:
            raise last_error
        raise HttpError("Chat stream failed without a specific error.")

    def _build_chat_payload(
        self,
        messages: Sequence[dict[str, Any]],
        model_id: str,
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        parallel_tool_calls: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": list(messages),
            "stream": True,
            "temperature": self.config.model.temperature,
            "max_tokens": self.config.model.max_output_tokens,
            "stream_options": {"include_usage": True},
        }
        if tools:
            payload["tools"] = tools
            payload["parallel_tool_calls"] = parallel_tool_calls
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
            else:
                payload["tool_choice"] = "auto"
        # Phase 1 plain path: never include tools / tool_choice / functions
        return payload

    def _stream_once(
        self,
        payload: dict[str, Any],
        state: StreamState,
        *,
        cancel_flag: list[bool] | None = None,
    ) -> Iterator[str]:
        url = chat_completions_url(self.config.base_url)
        try:
            with self._client.stream(
                "POST",
                url,
                json=payload,
                headers=_auth_headers(self.config.api_key),
            ) as response:
                if response.status_code == 503:
                    response.read()
                    raise ServerLoadingError("Local llama.cpp server is loading the model.")
                if response.status_code >= 400:
                    body = response.read().decode("utf-8", errors="replace")
                    raise HttpError(
                        f"Chat completion failed: HTTP {response.status_code}"
                        + (f" — {body[:300]}" if body else ""),
                        status_code=response.status_code,
                    )
                try:
                    for line in response.iter_lines():
                        if cancel_flag and cancel_flag[0]:
                            response.close()
                            return
                        if not line:
                            continue
                        if line.startswith(":"):
                            continue
                        if not line.startswith("data:"):
                            continue
                        data = line[len("data:") :].strip()
                        if data == "[DONE]":
                            break
                        try:
                            event = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(event, dict):
                            continue
                        if "usage" in event and isinstance(event["usage"], dict):
                            state.usage = _parse_usage(event["usage"])
                        if event.get("model"):
                            state.model = str(event["model"])
                        choices = event.get("choices") or []
                        if not choices:
                            continue
                        choice0 = choices[0] if isinstance(choices[0], dict) else {}
                        if choice0.get("finish_reason"):
                            state.finish_reason = str(choice0["finish_reason"])
                        delta = choice0.get("delta") or {}
                        # Accumulate native tool call fragments (do not yield as text)
                        tcs = delta.get("tool_calls")
                        if isinstance(tcs, list):
                            for tc in tcs:
                                if not isinstance(tc, dict):
                                    continue
                                idx = int(tc.get("index") or 0)
                                frag = state.tool_fragments.setdefault(
                                    idx, {"id": "", "name": "", "arguments": ""}
                                )
                                if tc.get("id"):
                                    frag["id"] = str(tc["id"])
                                fn = tc.get("function") or {}
                                if isinstance(fn, dict):
                                    if fn.get("name"):
                                        frag["name"] = frag.get("name", "") + str(fn["name"])
                                    if "arguments" in fn and fn["arguments"] is not None:
                                        frag["arguments"] = frag.get("arguments", "") + str(
                                            fn["arguments"]
                                        )
                                state.visible_emitted = True  # for retry policy
                        content = delta.get("content")
                        if content:
                            state.visible_emitted = True
                            state.text_parts.append(str(content))
                            yield str(content)
                        message = choice0.get("message") or {}
                        if isinstance(message, dict):
                            msg_content = message.get("content")
                            if msg_content and not content:
                                state.visible_emitted = True
                                state.text_parts.append(str(msg_content))
                                yield str(msg_content)
                            msg_tcs = message.get("tool_calls")
                            if isinstance(msg_tcs, list):
                                for i, tc in enumerate(msg_tcs):
                                    if not isinstance(tc, dict):
                                        continue
                                    idx = int(tc.get("index") if tc.get("index") is not None else i)
                                    frag = state.tool_fragments.setdefault(
                                        idx, {"id": "", "name": "", "arguments": ""}
                                    )
                                    if tc.get("id"):
                                        frag["id"] = str(tc["id"])
                                    fn = tc.get("function") or {}
                                    if isinstance(fn, dict):
                                        if fn.get("name"):
                                            frag["name"] = str(fn["name"])
                                        if fn.get("arguments") is not None:
                                            frag["arguments"] = str(fn["arguments"])
                except KeyboardInterrupt:
                    try:
                        response.close()
                    except Exception:
                        pass
                    raise
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.NetworkError) as exc:
            raise ServerOfflineError(offline_message(self.config.base_url)) from exc


def _safe_text(response: httpx.Response) -> str:
    try:
        return response.text.strip()
    except Exception:
        return ""


def _safe_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except Exception:
        return None


def _parse_usage(raw: dict[str, Any]) -> UsageInfo:
    def _int(key: str) -> int | None:
        val = raw.get(key)
        if val is None:
            return None
        try:
            return int(val)
        except (TypeError, ValueError):
            return None

    return UsageInfo(
        prompt_tokens=_int("prompt_tokens"),
        completion_tokens=_int("completion_tokens"),
        total_tokens=_int("total_tokens"),
    )


def build_tool_message(tool_call_id: str, content: str) -> dict[str, Any]:
    return {"role": "tool", "tool_call_id": tool_call_id, "content": content}


def build_assistant_tool_message(
    text: str | None,
    tool_calls: Sequence[ToolCall],
) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": text or None}
    if tool_calls:
        msg["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": tc.arguments_raw,
                },
            }
            for tc in tool_calls
            if tc.source is ToolCallSource.NATIVE
        ]
        if not msg["tool_calls"]:
            # Fallback protocol: keep text containing the block
            msg["content"] = text
            del msg["tool_calls"]
    return msg
