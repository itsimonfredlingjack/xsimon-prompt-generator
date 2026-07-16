"""Deterministic Phase 4 integration smoke on a temporary workspace."""

from __future__ import annotations

import json
from pathlib import Path

from xsimon.editing import MutationService, content_hash
from xsimon.events import EventLedger
from xsimon.permissions import PermissionEngine
from xsimon.protocol import ToolCall
from xsimon.reporting import build_change_report
from xsimon.tools.registry import default_registry
from xsimon.workspace import Workspace


def _call(name: str, args: dict, cid: str = "c1") -> ToolCall:
    return ToolCall(id=cid, name=name, arguments_raw=json.dumps(args), arguments=args)


def test_phase4_end_to_end_smoke(tmp_path: Path):
    (tmp_path / "README.md").write_text("# Old title\n\nbody\n", encoding="utf-8")
    (tmp_path / "other.txt").write_text("untouched\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    ledger = EventLedger()
    eng = PermissionEngine(ws, ledger=ledger)
    svc = MutationService(ws, permissions=eng, ledger=ledger)

    # 1-5 edit Old title -> New title
    prepared = svc.prepare_edit(
        _call("edit_file", {
            "path": "README.md",
            "old_text": "Old title",
            "new_text": "New title",
        }),
        path="README.md",
        old_text="Old title",
        new_text="New title",
    )
    from xsimon.editing import AppliedMutation, PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == "# Old title\n\nbody\n"
    assert "Old title" in prepared.preview_diff or "-Old title" in prepared.preview_diff
    applied = svc.apply_prepared(prepared)
    assert isinstance(applied, AppliedMutation)
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == "# New title\n\nbody\n"
    assert applied.after_hash == content_hash((tmp_path / "README.md").read_bytes())

    # 6-7 undo restore
    undo = svc.undo_latest()
    assert undo["ok"] is True
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == "# Old title\n\nbody\n"

    # 8-11 write_file create
    prepared2 = svc.prepare_write(
        _call("write_file", {"path": "notes.md", "content": "hello\n"}, cid="c2"),
        path="notes.md",
        content="hello\n",
    )
    assert isinstance(prepared2, PreparedMutation)
    assert not (tmp_path / "notes.md").exists()
    applied2 = svc.apply_prepared(prepared2)
    assert isinstance(applied2, AppliedMutation)
    assert (tmp_path / "notes.md").read_text(encoding="utf-8") == "hello\n"
    assert applied2.after_hash == content_hash(b"hello\n")

    # 12-13 undo removes created file
    undo2 = svc.undo_latest()
    assert undo2["ok"] is True
    assert not (tmp_path / "notes.md").exists()

    # 14 unrelated file unchanged
    assert (tmp_path / "other.txt").read_text(encoding="utf-8") == "untouched\n"

    # ambiguous anchor
    (tmp_path / "dup.py").write_text("x x\n", encoding="utf-8")
    amb = svc.prepare_edit(
        _call("edit_file", {"path": "dup.py", "old_text": "x", "new_text": "y"}, cid="c3"),
        path="dup.py",
        old_text="x",
        new_text="y",
    )
    assert amb.error_code == "ANCHOR_AMBIGUOUS"
    assert (tmp_path / "dup.py").read_text(encoding="utf-8") == "x x\n"

    # stale preview
    (tmp_path / "stale.py").write_text("a b\n", encoding="utf-8")
    prep = svc.prepare_edit(
        _call("edit_file", {"path": "stale.py", "old_text": "b", "new_text": "c"}, cid="c4"),
        path="stale.py",
        old_text="b",
        new_text="c",
    )
    assert isinstance(prep, PreparedMutation)
    (tmp_path / "stale.py").write_text("changed\n", encoding="utf-8")
    stale = svc.apply_prepared(prep)
    assert stale.error_code == "STALE_PREVIEW"
    assert (tmp_path / "stale.py").read_text(encoding="utf-8") == "changed\n"

    # registry
    reg = default_registry()
    assert set(reg.names()) == {
        "edit_file",
        "grep",
        "list_files",
        "read_file",
        "shell",
        "write_file",
    }
    assert reg.has_forbidden_tools() is False

    report = build_change_report(ledger=ledger, mutations=svc, model_text="tests passed")
    assert "Validation" in report
    assert "NOT_RUN" in report or "Not run" in report
