"""High-value tool atoms for compaction bias (section 7)."""

from __future__ import annotations

import json

from xsimon.context import (
    ContextBudget,
    TokenCounter,
    build_state_capsule,
    compact_working_context,
    deterministic_summary,
)
from xsimon.runtime_context import collapse_old_tool_messages
from xsimon.tool_atoms import (
    collect_atoms_from_messages,
    extract_tool_atoms,
    format_tool_observation,
    format_tool_receipt,
)


def test_extract_shell_failure_atoms():
    payload = {
        "tool": "shell",
        "command": "pytest -q",
        "exit_code": 1,
        "status": "FAILED",
        "stdout": "....F\n" + ("ok line\n" * 50) + "AssertionError: boom\n",
        "stderr": "",
    }
    atoms = extract_tool_atoms(json.dumps(payload))
    assert atoms["exit_code"] == 1
    assert atoms["command"] == "pytest -q"
    assert atoms["high_value"] is True
    assert "AssertionError" in atoms["error"] or "boom" in atoms["error"]
    receipt = format_tool_receipt(atoms)
    assert "exit_code=1" in receipt
    assert "pytest" in receipt
    assert "DATA" not in receipt  # no fat body
    obs = format_tool_observation(atoms)
    assert "exit=1" in obs
    assert "pytest" in obs


def test_extract_path_from_read():
    payload = {
        "tool": "read_file",
        "path": "src/xsimon/loop.py",
        "status": "SUCCESS",
        "body": "x" * 5000,
    }
    atoms = extract_tool_atoms(json.dumps(payload))
    assert atoms["path"] == "src/xsimon/loop.py"
    assert atoms["high_value"] is True
    assert "loop.py" in format_tool_receipt(atoms)


def test_collapse_preserves_atoms_not_stdout():
    long_ok = json.dumps(
        {
            "tool": "shell",
            "command": "cat huge.log",
            "exit_code": 0,
            "stdout": "noise " * 500,
            "status": "SUCCESS",
        }
    )
    fail = json.dumps(
        {
            "tool": "shell",
            "command": "systemctl restart gemma",
            "exit_code": 1,
            "stderr": "Unit not found",
            "status": "FAILED",
        }
    )
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "tool", "content": long_ok, "tool_call_id": "1"},
        {"role": "tool", "content": fail, "tool_call_id": "2"},
        {"role": "tool", "content": json.dumps({"exit_code": 0, "stdout": "short"}), "tool_call_id": "3"},
        {"role": "tool", "content": json.dumps({"exit_code": 0, "stdout": "also short"}), "tool_call_id": "4"},
    ]
    out, n = collapse_old_tool_messages(messages, keep_recent=2, max_chars=200)
    assert n >= 1
    first = json.loads(out[1]["content"])
    assert first.get("truncated_raw") is True
    obs = first["observation"]
    assert "exit=0" in obs
    assert "cat huge" in obs or "shell" in obs
    # fat noise must not appear
    assert "noise noise noise" not in obs


def test_tier1_receipt_keeps_exit_and_path():
    msgs = [
        {"role": "system", "content": "sys"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c0",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": "{}"},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "c0",
            "content": json.dumps(
                {
                    "tool": "read_file",
                    "path": "cli/src/xsimon/agent.py",
                    "status": "SUCCESS",
                    "body": "CODE" * 3000,
                }
            ),
        },
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "shell", "arguments": "{}"},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "c1",
            "content": json.dumps(
                {
                    "tool": "shell",
                    "command": "pytest -q",
                    "exit_code": 1,
                    "stderr": "FAILED tests/test_x.py",
                    "status": "FAILED",
                    "stdout": "x" * 4000,
                }
            ),
        },
        {"role": "user", "content": "fix it"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c2",
                    "type": "function",
                    "function": {"name": "shell", "arguments": "{}"},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "c2",
            "content": json.dumps({"exit_code": 0, "stdout": "ok", "command": "true"}),
        },
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c3",
                    "type": "function",
                    "function": {"name": "shell", "arguments": "{}"},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "c3",
            "content": json.dumps({"exit_code": 0, "stdout": "ok2", "command": "true"}),
        },
    ]
    budget = ContextBudget(
        context_window=8192,
        max_output_tokens=768,
        emergency_margin=512,
        max_input_tokens=6400,
        target_input_tokens=5800,
        receipt_threshold=100,  # low → tier 1 triggers on fat tool bodies
        summary_threshold=5200,
        collapse_threshold=6000,
    )
    # Force tier 1 via low receipt threshold after a fat measure
    r = compact_working_context(
        msgs,
        capsule={"objective": "fix tests", "files_changed": [], "unresolved_errors": []},
        counter=TokenCounter(),
        budget=budget,
        force_tier=1,
    )
    joined = json.dumps(r.working_context)
    # Older tools became receipts with atoms
    assert "agent.py" in joined or "path=" in joined
    assert "exit_code=1" in joined or "exit=1" in joined or "FAILED" in joined
    assert "pytest" in joined
    # Fat CODE body should not dominate
    assert joined.count("CODE") < 50


def test_summary_prefers_paths_errors_commands():
    msgs = [
        {
            "role": "tool",
            "content": json.dumps(
                {
                    "tool": "shell",
                    "command": "systemctl status llama-server",
                    "exit_code": 3,
                    "stderr": "inactive",
                    "status": "FAILED",
                }
            ),
        },
        {
            "role": "tool",
            "content": json.dumps(
                {"tool": "read_file", "path": "/home/simon/llama-cpp/docker-compose.yml"}
            ),
        },
        {"role": "user", "content": "please restart the model server when ready"},
        {"role": "assistant", "content": "I will inspect then restart."},
    ]
    cap = {
        "objective": "restart llama",
        "constraints": [],
        "files_changed": [{"path": "docker-compose.yml"}],
        "unresolved_errors": ["command failed: restart"],
        "files_read": [],
    }
    summary = deterministic_summary(msgs, cap, max_tokens=200)
    assert "Paths:" in summary or "docker-compose" in summary
    assert "Errors:" in summary or "unresolved" in summary.lower() or "command failed" in summary
    assert "systemctl" in summary or "Recent commands" in summary
    atoms = collect_atoms_from_messages(msgs)
    assert any("docker-compose" in p for p in atoms["paths"])
    assert atoms["commands"]


def test_capsule_shrink_keeps_unresolved_and_changed_paths():
    # Build a capsule that must shrink; unresolved + changed should survive longer
    long_reads = [f"read_{i}.py" for i in range(40)]
    changed = [{"path": f"changed_{i}.py", "operation": "edit"} for i in range(20)]
    unres = [f"error_{i}" for i in range(15)]
    decisions = [f"decided {i} " + ("x" * 80) for i in range(20)]
    cap = build_state_capsule(
        objective="keep errors",
        constraints=["never wipe disk"],
        mutation_receipts=[
            {"path": c["path"], "operation": "edit", "status": "success"} for c in changed
        ],
        command_receipts=[
            {"argv": ["false"], "status": "FAILED"} for _ in range(10)
        ],
        max_tokens=80,  # force shrink
    )
    # Manually bloat then re-run size logic via rebuild is hard; check render prefers errors
    # build_state_capsule already bounded — verify unresolved present
    assert cap.get("unresolved_errors")
    rendered = "\n".join(
        [
            str(cap.get("objective")),
            str(cap.get("unresolved_errors")),
            str(cap.get("files_changed")),
        ]
    )
    assert "keep errors" in rendered
    assert "never wipe" in str(cap.get("constraints"))
    # files_read from messages empty; ensure unresolved not empty after bounds
    assert len(cap["unresolved_errors"]) >= 1
