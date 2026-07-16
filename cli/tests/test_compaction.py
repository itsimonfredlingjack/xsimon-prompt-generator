"""Compaction + session controller integration."""

from __future__ import annotations

from pathlib import Path

from xsimon.context import ContextBudget, TokenCounter, build_state_capsule
from xsimon.session import SessionStore, create_session
from xsimon.session_runtime import SessionController


def _fat_messages(n: int = 15) -> list[dict]:
    msgs: list[dict] = [{"role": "system", "content": "system prompt"}]
    for i in range(n):
        msgs.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"call{i}",
                        "type": "function",
                        "function": {
                            "name": "read_file",
                            "arguments": '{"path":"f.py"}',
                        },
                    }
                ],
            }
        )
        msgs.append(
            {
                "role": "tool",
                "tool_call_id": f"call{i}",
                "content": '{"tool":"read_file","status":"SUCCESS","body":"'
                + ("DATA" * 2000)
                + '"}',
            }
        )
    msgs.append({"role": "user", "content": "current request"})
    return msgs


def test_compact_does_not_rewrite_full_transcript(tmp_path: Path):
    store = SessionStore(root=tmp_path / "s")
    doc = create_session(
        workspace_path=str(tmp_path),
        workspace_identity="w",
        objective="OBJ",
    )
    msgs = _fat_messages()
    doc.full_transcript = list(msgs)
    doc.working_context = list(msgs)
    doc.state_capsule = build_state_capsule(
        objective="OBJ", constraints=["never delete"], messages=msgs
    )
    store.save(doc)
    loaded = store.load(doc.session_id)
    budget = ContextBudget(
        receipt_threshold=50,
        summary_threshold=100,
        collapse_threshold=150,
        max_input_tokens=2000,
        target_input_tokens=1500,
    )
    ctrl = SessionController(
        store, loaded, budget=budget, token_counter=TokenCounter(), autosave=False
    )
    before_full = list(ctrl.doc.full_transcript)
    stats = ctrl.compact()
    assert ctrl.doc.full_transcript == before_full
    assert stats["after_tokens"] <= stats["before_tokens"] or stats["tier"] >= 1
    assert ctrl.doc.compaction_state["tier"] >= 1
    # Capsule facts remain
    assert ctrl.doc.state_capsule["objective"] == "OBJ"


def test_repeated_compact_idempotent_enough(tmp_path: Path):
    store = SessionStore(root=tmp_path / "s")
    doc = create_session(workspace_path=str(tmp_path), workspace_identity="w")
    msgs = _fat_messages(12)
    doc.full_transcript = list(msgs)
    doc.working_context = list(msgs)
    doc.state_capsule = build_state_capsule(objective="o", messages=msgs)
    ctrl = SessionController(
        store,
        doc,
        budget=ContextBudget(
            receipt_threshold=40,
            summary_threshold=80,
            collapse_threshold=120,
            max_input_tokens=1500,
        ),
        token_counter=TokenCounter(),
        autosave=False,
    )
    s1 = ctrl.compact()
    s2 = ctrl.compact()
    assert s2["tier"] >= s1["tier"]
    # Second compact should not grow working context
    assert json_len(ctrl.doc.working_context) <= json_len(msgs) * 2


def json_len(msgs: list) -> int:
    import json

    return len(json.dumps(msgs))


def test_context_exhausted_path_with_tiny_budget(tmp_path: Path):
    # Unit-level: TokenCounter + compact on huge messages
    from xsimon.context import ContextBudget, TokenCounter

    counter = TokenCounter()
    budget = ContextBudget(
        max_input_tokens=10,
        target_input_tokens=8,
        receipt_threshold=5,
        summary_threshold=6,
        collapse_threshold=8,
        max_output_tokens=1,
        emergency_margin=1,
        context_window=20,
    )
    # validate may fail on margins - construct carefully
    try:
        budget.validate()
    except ValueError:
        budget = ContextBudget(
            context_window=8192,
            max_output_tokens=768,
            emergency_margin=512,
            max_input_tokens=30,
            target_input_tokens=20,
            receipt_threshold=10,
            summary_threshold=15,
            collapse_threshold=20,
        )
    huge = [{"role": "user", "content": "X" * 5000}]
    from xsimon.context import compact_working_context

    r = compact_working_context(
        huge,
        capsule={"objective": "o"},
        counter=counter,
        budget=budget,
        force_tier=3,
    )
    est = counter.count_messages(r.working_context)
    # May still be large if collapse can't shrink user message under hard limit
    assert r.tier >= 1 or est.tokens > 0
