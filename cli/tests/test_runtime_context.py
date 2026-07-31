"""Section 5: runtime header, observation collapse, run_log."""

from __future__ import annotations

import json

from xsimon.events import EventLedger
from xsimon.runtime_context import (
    append_run_log,
    build_runtime_context_block,
    collapse_old_tool_messages,
    inject_runtime_context_into_system,
    recent_shell_lines,
    should_collapse_by_turns,
)


def test_build_runtime_context_block():
    led = EventLedger()
    led.append(
        "validation.completed",
        command="pytest -q",
        exit_code=0,
        result="PASSED",
    )
    block = build_runtime_context_block(
        workspace="/home/simon/proj",
        profile="operator",
        ledger=led,
    )
    assert "## Runtime context" in block
    assert "workspace: /home/simon/proj" in block
    assert "profile: operator" in block
    assert "pytest" in block
    assert "exit=0" in block


def test_recent_shell_from_tool_summary():
    led = EventLedger()
    led.append(
        "tool.completed",
        tool="shell",
        summary="exit=0 duration_s=0.1 — ok",
        status="success",
    )
    lines = recent_shell_lines(led, limit=3)
    assert lines
    assert "exit=0" in lines[0]


def test_collapse_old_tool_messages():
    long_payload = json.dumps({"stdout": "x" * 2000, "exit_code": 0, "command": "cat big"})
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "", "tool_calls": []},
        {"role": "tool", "content": long_payload, "tool_call_id": "1"},
        {"role": "assistant", "content": ""},
        {
            "role": "tool",
            "content": json.dumps({"exit_code": 0, "stdout": "short"}),
            "tool_call_id": "2",
        },
        {"role": "assistant", "content": ""},
        {
            "role": "tool",
            "content": json.dumps({"exit_code": 1, "stdout": "y" * 50}),
            "tool_call_id": "3",
        },
    ]
    out, n = collapse_old_tool_messages(messages, keep_recent=2, max_chars=200)
    assert n >= 1
    # Last two tools protected
    assert "truncated_raw" not in out[-1]["content"] or len(out[-1]["content"]) < 500
    # Older long tool collapsed
    first_tool = next(m for m in out if m.get("role") == "tool")
    body = json.loads(first_tool["content"])
    assert body.get("truncated_raw") is True
    assert "observation" in body


def test_should_collapse_by_turns():
    assert should_collapse_by_turns(5, every_n=5) is True
    assert should_collapse_by_turns(4, every_n=5) is False
    assert should_collapse_by_turns(0, every_n=5) is False


def test_inject_and_replace_runtime_context():
    msgs = [{"role": "system", "content": "You are xsimon.\n"}, {"role": "user", "content": "hi"}]
    b1 = build_runtime_context_block(workspace="/a", profile="coding", ledger=None)
    out = inject_runtime_context_into_system(msgs, b1)
    assert "## Runtime context" in out[0]["content"]
    assert "workspace: /a" in out[0]["content"]
    b2 = build_runtime_context_block(workspace="/b", profile="operator", ledger=None)
    out2 = inject_runtime_context_into_system(out, b2)
    assert out2[0]["content"].count("## Runtime context") == 1
    assert "workspace: /b" in out2[0]["content"]
    assert "workspace: /a" not in out2[0]["content"]


def test_append_run_log():
    cap = append_run_log(
        {},
        goal="restart nginx",
        tool_calls=3,
        verified=True,
        rounds=4,
        reason="COMPLETED",
    )
    assert "run_log" in cap
    assert cap["run_log"][0]["goal"] == "restart nginx"
    assert cap["run_log"][0]["tools"] == 3
    assert cap["run_log"][0]["verified"] is True
    assert cap["last_run"]["reason"] == "COMPLETED"
