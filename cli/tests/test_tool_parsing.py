"""Tool argument parsing, schema validation, and fallback protocol tests."""

from __future__ import annotations

import json

from xsimon.fallback import extract_fallback_tool_calls
from xsimon.protocol import ToolCallSource
from xsimon.tools.base import parse_tool_arguments, repair_json_syntax
from xsimon.tools.read_file import SCHEMA as READ_SCHEMA


def test_malformed_json_preserved():
    raw = "{path: not json"
    args, err, used = parse_tool_arguments(raw, READ_SCHEMA)
    assert args is None
    assert err is not None
    assert "JSON" in err or "parse" in err.lower()
    assert used == raw


def test_permitted_syntax_repair_trailing_comma_and_fence():
    raw = '```json\n{"path": "a.py",}\n```'
    repaired = repair_json_syntax(raw)
    assert repaired == '{"path": "a.py"}'
    args, err, _ = parse_tool_arguments(raw, READ_SCHEMA)
    assert err is None
    assert args == {"path": "a.py"}


def test_missing_required_field():
    raw = json.dumps({"start_line": 1})
    args, err, _ = parse_tool_arguments(raw, READ_SCHEMA)
    assert args is None
    assert err is not None
    assert "path" in err


def test_schema_type_mismatch():
    raw = json.dumps({"path": 123})
    args, err, _ = parse_tool_arguments(raw, READ_SCHEMA)
    assert args is None
    assert err is not None


def test_never_replaces_with_empty_object():
    raw = "not-json-at-all"
    args, err, used = parse_tool_arguments(raw, READ_SCHEMA)
    assert args is None
    assert used == raw


def test_valid_fallback_tool_call():
    text = (
        'I will read the file.\n'
        "<tool_call>\n"
        '{"name":"read_file","arguments":{"path":"src/app.py","start_line":1,"end_line":120}}\n'
        "</tool_call>\n"
    )
    calls, err = extract_fallback_tool_calls(text)
    assert err is None
    assert len(calls) == 1
    assert calls[0].name == "read_file"
    assert calls[0].source is ToolCallSource.FALLBACK
    assert json.loads(calls[0].arguments_raw)["path"] == "src/app.py"


def test_fallback_looking_prose_does_not_execute():
    text = 'You could use tool_call with {"name":"read_file"} but I will not.'
    calls, err = extract_fallback_tool_calls(text)
    assert calls == []
    assert err is None


def test_markdown_code_block_not_parsed_as_tool():
    text = '```json\n{"name":"read_file","arguments":{"path":"x"}}\n```'
    calls, err = extract_fallback_tool_calls(text)
    assert calls == []


def test_multiple_fallback_blocks_rejected():
    text = (
        "<tool_call>{\"name\":\"read_file\",\"arguments\":{\"path\":\"a\"}}</tool_call>\n"
        "<tool_call>{\"name\":\"grep\",\"arguments\":{\"pattern\":\"x\"}}</tool_call>"
    )
    calls, err = extract_fallback_tool_calls(text)
    assert calls == []
    assert err == "MULTIPLE_TOOL_CALLS_UNSUPPORTED"
