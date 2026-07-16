"""Undo journal and /diff behavior tests."""

from __future__ import annotations

import json
from pathlib import Path

from xsimon.editing import MutationService, content_hash
from xsimon.events import EventLedger
from xsimon.permissions import PermissionEngine
from xsimon.protocol import ToolCall
from xsimon.workspace import Workspace


def _call(name: str, args: dict) -> ToolCall:
    return ToolCall(id="c1", name=name, arguments_raw=json.dumps(args), arguments=args)


def test_undo_after_edit(tmp_path: Path):
    (tmp_path / "a.py").write_bytes(b"line1\r\nline2\r\n")
    mode = (tmp_path / "a.py").stat().st_mode
    ws = Workspace(tmp_path)
    ledger = EventLedger()
    eng = PermissionEngine(ws, ledger=ledger)
    svc = MutationService(ws, permissions=eng, ledger=ledger)
    prepared = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "line2", "new_text": "LINE2"}),
        path="a.py",
        old_text="line2",
        new_text="LINE2",
    )
    from xsimon.editing import AppliedMutation, PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    applied = svc.apply_prepared(prepared)
    assert isinstance(applied, AppliedMutation)
    assert (tmp_path / "a.py").read_bytes() == b"line1\r\nLINE2\r\n"
    out = svc.undo_latest()
    assert out["ok"] is True
    assert (tmp_path / "a.py").read_bytes() == b"line1\r\nline2\r\n"
    assert (tmp_path / "a.py").stat().st_mode == mode
    assert "reverse_diff" in out


def test_undo_after_create(tmp_path: Path):
    ws = Workspace(tmp_path)
    svc = MutationService(ws, ledger=EventLedger())
    prepared = svc.prepare_write(
        _call("write_file", {"path": "n.py", "content": "hi\n"}),
        path="n.py",
        content="hi\n",
    )
    from xsimon.editing import AppliedMutation, PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    applied = svc.apply_prepared(prepared)
    assert isinstance(applied, AppliedMutation)
    assert (tmp_path / "n.py").exists()
    out = svc.undo_latest()
    assert out["ok"] is True
    assert not (tmp_path / "n.py").exists()


def test_undo_stale_after_user_edit(tmp_path: Path):
    (tmp_path / "a.py").write_text("aa bb\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    svc = MutationService(ws, ledger=EventLedger())
    prepared = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "bb", "new_text": "cc"}),
        path="a.py",
        old_text="bb",
        new_text="cc",
    )
    from xsimon.editing import AppliedMutation, PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    applied = svc.apply_prepared(prepared)
    assert isinstance(applied, AppliedMutation)
    (tmp_path / "a.py").write_text("user changed\n", encoding="utf-8")
    out = svc.undo_latest()
    assert out["ok"] is False
    assert out["error_code"] == "UNDO_STALE"
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "user changed\n"


def test_undo_create_stale_if_modified(tmp_path: Path):
    ws = Workspace(tmp_path)
    svc = MutationService(ws, ledger=EventLedger())
    prepared = svc.prepare_write(
        _call("write_file", {"path": "n.py", "content": "hi\n"}),
        path="n.py",
        content="hi\n",
    )
    from xsimon.editing import AppliedMutation, PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    applied = svc.apply_prepared(prepared)
    assert isinstance(applied, AppliedMutation)
    (tmp_path / "n.py").write_text("changed\n", encoding="utf-8")
    out = svc.undo_latest()
    assert out["ok"] is False
    assert out["error_code"] == "UNDO_STALE"
    assert (tmp_path / "n.py").exists()


def test_failed_mutation_not_undoable(tmp_path: Path):
    (tmp_path / "a.py").write_text("x\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    svc = MutationService(ws, ledger=EventLedger())
    result = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "nope", "new_text": "y"}),
        path="a.py",
        old_text="nope",
        new_text="y",
    )
    assert result.error_code == "ANCHOR_NOT_FOUND"
    out = svc.undo_latest()
    assert out["ok"] is False
    assert out["error_code"] == "NO_TRANSACTION"


def test_undo_already_undone(tmp_path: Path):
    (tmp_path / "a.py").write_text("p q\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    svc = MutationService(ws, ledger=EventLedger())
    prepared = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "q", "new_text": "r"}),
        path="a.py",
        old_text="q",
        new_text="r",
    )
    from xsimon.editing import PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    svc.apply_prepared(prepared)
    assert svc.undo_latest()["ok"] is True
    out = svc.undo_latest()
    assert out["ok"] is False
    assert out["error_code"] == "NO_TRANSACTION"


def test_latest_diff_pending_and_success(tmp_path: Path):
    (tmp_path / "a.py").write_text("a b\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    svc = MutationService(ws, ledger=EventLedger())
    prepared = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "b", "new_text": "c"}),
        path="a.py",
        old_text="b",
        new_text="c",
    )
    from xsimon.editing import PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    svc.register_pending(prepared, confirmation_id="x")
    diff = svc.latest_diff_text()
    assert diff and "a.py" in diff
    svc.apply_prepared(prepared)
    diff2 = svc.latest_diff_text()
    assert diff2


def test_hashes_match_bytes(tmp_path: Path):
    (tmp_path / "a.py").write_text("z y\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    svc = MutationService(ws, ledger=EventLedger())
    prepared = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "y", "new_text": "x"}),
        path="a.py",
        old_text="y",
        new_text="x",
    )
    from xsimon.editing import AppliedMutation, PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    before = content_hash((tmp_path / "a.py").read_bytes())
    assert prepared.original_hash == before
    applied = svc.apply_prepared(prepared)
    assert isinstance(applied, AppliedMutation)
    assert applied.after_hash == content_hash((tmp_path / "a.py").read_bytes())
