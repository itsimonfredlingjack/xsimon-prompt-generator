"""Malformed tool-history sanitizer for resume / llama.cpp edge cases."""

from __future__ import annotations

import json

from xsimon.session import assert_valid_history, sanitize_tool_history


def test_sanitize_unpaired_tool_call():
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"path":"a.py"}'},
                }
            ],
        },
    ]
    out, notes = sanitize_tool_history(msgs)
    assert any("unpaired" in n for n in notes)
    assert out[-1]["role"] == "tool"
    assert out[-1]["tool_call_id"] == "call_1"
    body = json.loads(out[-1]["content"])
    assert body["ok"] is False
    assert body["error_code"] == "cancelled"


def test_sanitize_malformed_arguments_kept_raw():
    msgs = [
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": "{not json"},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "c1",
            "content": '{"ok":false}',
        },
    ]
    out, notes = sanitize_tool_history(msgs)
    assert any("malformed_arguments_json" in n for n in notes)
    tc = out[0]["tool_calls"][0]
    assert tc["function"]["arguments"] == "{not json"
    assert out[1]["role"] == "tool"


def test_sanitize_non_string_arguments_coerced():
    msgs = [
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": {"path": "a.py"}},
                }
            ],
        }
    ]
    out, notes = sanitize_tool_history(msgs)
    assert any("coerced_arguments" in n for n in notes)
    args = out[0]["tool_calls"][0]["function"]["arguments"]
    assert isinstance(args, str)
    assert json.loads(args)["path"] == "a.py"
    # unpaired cancelled
    assert out[-1]["role"] == "tool"


def test_sanitize_empty_tool_name():
    msgs = [
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "", "arguments": "{}"},
                }
            ],
        }
    ]
    out, notes = sanitize_tool_history(msgs)
    assert any("empty_tool_name" in n for n in notes)
    assert out[0]["tool_calls"][0]["function"]["name"] == "unknown_tool"


def test_sanitize_orphan_tool_result_dropped():
    msgs = [
        {"role": "user", "content": "x"},
        {"role": "tool", "tool_call_id": "ghost", "content": "nope"},
    ]
    out, notes = sanitize_tool_history(msgs)
    assert any("orphan_tool_result" in n for n in notes)
    assert all(m.get("role") != "tool" for m in out)


def test_assert_valid_history_repair_accepts_unpaired():
    msgs = [
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "c9",
                    "type": "function",
                    "function": {"name": "grep", "arguments": '{"pattern":"x"}'},
                }
            ],
        }
    ]
    fixed = assert_valid_history(msgs, repair=True)
    assert fixed[-1]["role"] == "tool"
    assert fixed[-1]["tool_call_id"] == "c9"
