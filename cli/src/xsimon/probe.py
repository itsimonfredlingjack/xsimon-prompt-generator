"""Native tool-call capability probe (process-cached)."""

from __future__ import annotations

import json
from typing import Any

from xsimon.client import LlamaClient
from xsimon.errors import HttpError, ServerLoadingError, ServerOfflineError
from xsimon.tools.registry import ECHO_VALUE_SCHEMA, echo_value_tool_definition

# Process-wide cache shared across clients when not set per-client.
_PROCESS_PROBE: bool | None = None
_PROBE_RAN = False


def reset_probe_cache() -> None:
    global _PROCESS_PROBE, _PROBE_RAN
    _PROCESS_PROBE = None
    _PROBE_RAN = False


def probe_native_tools(
    client: LlamaClient,
    *,
    force: bool = False,
) -> bool | None:
    """Probe whether the server handles native tool calls correctly.

    Returns:
      True  — native tools work
      False — native tools failed / unsupported
      None  — probe not run (server offline / unavailable)
    """
    global _PROCESS_PROBE, _PROBE_RAN

    cached = client.get_native_tools_supported()
    if cached is not None and not force:
        return cached
    if _PROBE_RAN and not force and _PROCESS_PROBE is not None:
        client.set_native_tools_supported(_PROCESS_PROBE)
        return _PROCESS_PROBE

    health = client.check_health()
    if health.state.value != "ready":
        # Do not claim success; do not cache failure from offline as permanent false
        # for "unavailable" — return None so callers use fallback safely without
        # falsely reporting probe success.
        return None

    tools = [echo_value_tool_definition()]
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You are a capability probe. Call the echo_value tool exactly once "
                'with {"value":"ping"}. Do not answer in plain text.'
            ),
        },
        {"role": "user", "content": "Probe: call echo_value with value ping."},
    ]

    try:
        response = client.complete(
            messages,
            tools=tools,
            tool_choice={
                "type": "function",
                "function": {"name": "echo_value"},
            },
            parallel_tool_calls=False,
        )
    except (ServerOfflineError, ServerLoadingError, HttpError):
        return None
    except Exception:
        _store(client, False)
        return False

    if len(response.tool_calls) != 1:
        _store(client, False)
        return False

    tc = response.tool_calls[0]
    if tc.name != "echo_value":
        _store(client, False)
        return False
    if not tc.id:
        _store(client, False)
        return False

    try:
        args = json.loads(tc.arguments_raw) if tc.arguments_raw else {}
    except json.JSONDecodeError:
        _store(client, False)
        return False
    if not isinstance(args, dict) or args.get("value") != "ping":
        # Accept any string value as partial success if schema-valid
        if not isinstance(args, dict) or "value" not in args:
            _store(client, False)
            return False
        from xsimon.schema_validate import SchemaValidationError, validate_schema

        try:
            validate_schema(args, ECHO_VALUE_SCHEMA)
        except SchemaValidationError:
            _store(client, False)
            return False

    # Continuation after tool result
    follow: list[dict[str, Any]] = [
        *messages,
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": "echo_value", "arguments": tc.arguments_raw},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": tc.id,
            "content": json.dumps({"ok": True, "value": args.get("value")}),
        },
        {"role": "user", "content": "Confirm the probe succeeded in one short sentence."},
    ]
    try:
        cont = client.complete(follow, tools=tools, parallel_tool_calls=False)
    except Exception:
        _store(client, False)
        return False

    # Any non-error completion after tool result counts as success
    if cont.finish_reason in {"stop", "end_turn", None} or cont.text or cont.tool_calls is not None:
        _store(client, True)
        return True

    _store(client, False)
    return False


def _store(client: LlamaClient, value: bool) -> None:
    global _PROCESS_PROBE, _PROBE_RAN
    _PROCESS_PROBE = value
    _PROBE_RAN = True
    client.set_native_tools_supported(value)
