"""Resume safety: no auto-exec, grants/confirmations stripped, UI reconstruction."""

from __future__ import annotations

import io
import json
from pathlib import Path

from xsimon.context import ContextBudget, TokenCounter
from xsimon.session import SessionStore, create_session
from xsimon.session_runtime import SessionController
from xsimon.ui.plain import PlainPresentation


def test_resume_pending_requires_revalidation(tmp_path: Path):
    store = SessionStore(root=tmp_path / "s")
    doc = create_session(
        workspace_path=str(tmp_path),
        workspace_identity="wid",
        objective="edit file",
    )
    doc.full_transcript = [
        {"role": "user", "content": "edit"},
        {"role": "assistant", "content": "preparing"},
    ]
    doc.working_context = list(doc.full_transcript)
    doc.pending_action = {
        "kind": "mutation",
        "path": "f.py",
        "confirmation_id": "OLD_CONFIRM",
        "grant_id": "OLD_GRANT",
        "summary": "edit f.py",
    }
    doc.mutation_receipts = [
        {
            "status": "applied",
            "operation": "edit_file",
            "path": "other.py",
            "before_hash": "a",
            "after_hash": "b",
        }
    ]
    store.save(doc)
    loaded = store.load(doc.session_id)
    assert loaded.pending_action is not None
    assert loaded.pending_action.get("requires_revalidation") is True
    assert "OLD_CONFIRM" not in json.dumps(loaded.pending_action)
    assert "OLD_GRANT" not in json.dumps(loaded.pending_action)
    # receipts survive
    assert loaded.mutation_receipts[0]["path"] == "other.py"


def test_resume_reconstructs_ui_scrollback(tmp_path: Path):
    store = SessionStore(root=tmp_path / "s")
    doc = create_session(
        workspace_path=str(tmp_path),
        workspace_identity="wid",
        objective="chat",
    )
    doc.full_transcript = [
        {"role": "user", "content": "Hello user"},
        {"role": "assistant", "content": "Hello assistant"},
    ]
    doc.working_context = list(doc.full_transcript)
    store.save(doc)
    loaded = store.load(doc.session_id)
    ctrl = SessionController(
        store, loaded, budget=ContextBudget(), token_counter=TokenCounter()
    )
    out, err = io.StringIO(), io.StringIO()
    ui = PlainPresentation(stdout=out, stderr=err)
    ctrl.apply_to_ui(ui)
    assert any("Hello user" in (i.body or "") for i in ui.state.scrollback)
    assert "Resumed session" in out.getvalue() or any(
        "Resumed" in (i.body or "") for i in ui.state.scrollback
    )


def test_working_context_distinct_from_transcript(tmp_path: Path):
    store = SessionStore(root=tmp_path / "s")
    doc = create_session(workspace_path=str(tmp_path), workspace_identity="w")
    big = [{"role": "user", "content": f"msg{i}"} for i in range(10)]
    doc.full_transcript = list(big)
    doc.working_context = big[-2:]
    doc.summary = "older stuff summarized"
    store.save(doc)
    loaded = store.load(doc.session_id)
    assert len(loaded.full_transcript) == 10
    assert len(loaded.working_context) == 2
    assert loaded.summary == "older stuff summarized"


def test_command_receipt_no_process_handles(tmp_path: Path):
    store = SessionStore(root=tmp_path / "s")
    doc = create_session(workspace_path=str(tmp_path), workspace_identity="w")
    doc.full_transcript = [{"role": "user", "content": "run"}]
    doc.working_context = list(doc.full_transcript)
    doc.command_receipts = [
        {
            "status": "completed",
            "argv": ["pytest", "-q"],
            "exit_code": 0,
            "cwd": ".",
        }
    ]
    saved = store.save(doc)
    raw = store.path_for(doc.session_id).read_text(encoding="utf-8")
    assert "pid" not in raw
    assert "temp_home" not in raw
    assert saved.command_receipts[0]["argv"] == ["pytest", "-q"]
