"""Token counting, state capsule, and compaction tiers."""

from __future__ import annotations

from xsimon.context import (
    ContextBudget,
    TokenCounter,
    build_state_capsule,
    compact_working_context,
    deterministic_summary,
    estimate_request_tokens,
    render_state_capsule,
    validate_summary_against_capsule,
)


def test_fallback_token_count():
    c = TokenCounter(tokenize_fn=None)
    est = c.count("abcdef")  # 6 chars -> 2 tokens
    assert est.method == "fallback"
    assert not est.exact
    assert est.tokens == 2


def test_tokenizer_success():
    c = TokenCounter(tokenize_fn=lambda t: 42)
    est = c.count("anything")
    assert est.exact
    assert est.method == "tokenizer"
    assert est.tokens == 42
    # cache
    est2 = c.count("anything")
    assert est2.cached


def test_tokenizer_unavailable_falls_back():
    c = TokenCounter(tokenize_fn=lambda t: None)
    est = c.count("abcd")
    assert est.method == "fallback"


def test_budget_validation():
    ContextBudget().validate()
    bad = ContextBudget(receipt_threshold=5000, summary_threshold=4000)
    try:
        bad.validate()
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_state_capsule_authoritative_fields():
    capsule = build_state_capsule(
        session_id="sess_x",
        mode="agent",
        workspace="/ws",
        workspace_identity="wid",
        objective="Fix the bug",
        constraints=["never push"],
        mutation_receipts=[
            {
                "path": "a.py",
                "operation": "edit_file",
                "before_hash": "b",
                "after_hash": "a",
                "status": "applied",
            }
        ],
        validation_receipts=[{"result": "FAILED", "command": "pytest"}],
        pending_action={"kind": "mutation", "path": "a.py"},
        rounds_used=2,
        tool_calls_used=3,
    )
    assert capsule["objective"] == "Fix the bug"
    assert "never push" in capsule["constraints"]
    assert any(x.get("path") == "a.py" for x in capsule["files_changed"])
    assert capsule["pending_action"] is not None
    assert any("validation" in e for e in capsule["unresolved_errors"])
    text = render_state_capsule(capsule)
    assert "Fix the bug" in text
    assert "never push" in text


def test_summary_cannot_override_capsule():
    capsule = build_state_capsule(
        objective="OBJ",
        constraints=["C1"],
        mutation_receipts=[{"path": "f.py", "status": "applied"}],
    )
    capsule["unresolved_errors"] = ["err1"]
    weak = "chat was fine"
    fixed = validate_summary_against_capsule(weak, capsule)
    assert "OBJ" in fixed
    assert "C1" in fixed or "constraint" in fixed
    assert "f.py" in fixed


def test_compaction_preserves_full_transcript_identity():
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "start"},
    ]
    # inflate with tool pairs
    for i in range(20):
        messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"t{i}",
                        "type": "function",
                        "function": {
                            "name": "read_file",
                            "arguments": '{"path":"x.py"}',
                        },
                    }
                ],
            }
        )
        messages.append(
            {
                "role": "tool",
                "tool_call_id": f"t{i}",
                "content": json_big(i),
            }
        )
    full = list(messages)
    capsule = build_state_capsule(objective="o", messages=messages)
    counter = TokenCounter()
    # Force low thresholds
    budget = ContextBudget(
        context_window=8192,
        max_output_tokens=768,
        emergency_margin=512,
        max_input_tokens=6400,
        target_input_tokens=5800,
        receipt_threshold=100,
        summary_threshold=200,
        collapse_threshold=400,
    )
    result = compact_working_context(
        messages, capsule=capsule, counter=counter, budget=budget, force_tier=2
    )
    assert messages == full  # input list not required immutable but we copy
    assert result.tier >= 1
    assert result.after_tokens <= result.before_tokens or result.tier >= 1
    # Working context should not contain huge raw tool bodies for older tools
    big = sum(1 for m in result.working_context if len(str(m.get("content") or "")) > 5000)
    assert big <= 2


def json_big(i: int) -> str:
    payload = "Z" * 8000
    return (
        '{"tool":"read_file","status":"SUCCESS","path":"x.py","data":"'
        + payload
        + f'{i}"}}'
    )


def test_hard_collapse_keeps_objective():
    msgs = [{"role": "system", "content": "s"}]
    for i in range(30):
        msgs.append({"role": "user", "content": f"u{i} " + ("w" * 200)})
        msgs.append({"role": "assistant", "content": f"a{i} " + ("x" * 200)})
    capsule = build_state_capsule(objective="KEEP_OBJ", constraints=["C"], messages=msgs)
    budget = ContextBudget(
        receipt_threshold=50,
        summary_threshold=80,
        collapse_threshold=100,
        max_input_tokens=500,
        target_input_tokens=400,
    )
    result = compact_working_context(
        msgs,
        capsule=capsule,
        counter=TokenCounter(),
        budget=budget,
        force_tier=3,
    )
    joined = " ".join(str(m.get("content")) for m in result.working_context)
    assert "KEEP_OBJ" in joined or "KEEP_OBJ" in result.summary
    assert result.tier >= 2


def test_estimate_includes_tools_and_capsule():
    msgs = [{"role": "user", "content": "hi"}]
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]
    capsule = {"objective": "o", "constraints": [], "workspace": "/w"}
    est = estimate_request_tokens(
        msgs, counter=TokenCounter(), tools=tools, capsule=capsule
    )
    est2 = estimate_request_tokens(msgs, counter=TokenCounter(), tools=None, capsule=None)
    assert est.tokens >= est2.tokens


def test_deterministic_summary_bounded():
    capsule = build_state_capsule(objective="obj", constraints=["c"])
    s = deterministic_summary(
        [{"role": "user", "content": "hello"}], capsule, max_tokens=50
    )
    assert "obj" in s
    assert len(s) < 50 * 3 + 50
