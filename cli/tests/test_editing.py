"""Phase 4 edit_file / write_file prepare-and-apply tests."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from xsimon.editing import MutationService, content_hash
from xsimon.events import EventLedger
from xsimon.permissions import PermissionEngine
from xsimon.protocol import ToolCall, ToolStatus
from xsimon.tools.registry import default_registry
from xsimon.workspace import Workspace


def _call(name: str, args: dict, cid: str = "c1") -> ToolCall:
    return ToolCall(
        id=cid,
        name=name,
        arguments_raw=json.dumps(args),
        arguments=args,
    )


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)


@pytest.fixture
def svc(ws: Workspace) -> MutationService:
    ledger = EventLedger()
    eng = PermissionEngine(ws, ledger=ledger)
    return MutationService(ws, permissions=eng, ledger=ledger)


def test_exact_one_match_edit(svc: MutationService, tmp_path: Path):
    (tmp_path / "a.py").write_text("hello world\n", encoding="utf-8")
    call = _call("edit_file", {"path": "a.py", "old_text": "world", "new_text": "xsimon"})
    prepared = svc.prepare_edit(call, path="a.py", old_text="world", new_text="xsimon")
    assert not isinstance(prepared, type(call)) or True
    from xsimon.editing import PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    assert "world" in prepared.preview_diff or "-world" in prepared.preview_diff.replace(
        " ", ""
    ) or "-world" in prepared.preview_diff
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "hello world\n"  # no mutation yet
    applied = svc.apply_prepared(prepared)
    from xsimon.editing import AppliedMutation

    assert isinstance(applied, AppliedMutation)
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "hello xsimon\n"
    assert applied.after_hash == content_hash(b"hello xsimon\n")


def test_zero_matches(svc: MutationService, tmp_path: Path):
    (tmp_path / "a.py").write_text("abc\n", encoding="utf-8")
    call = _call("edit_file", {"path": "a.py", "old_text": "zzz", "new_text": "y"})
    result = svc.prepare_edit(call, path="a.py", old_text="zzz", new_text="y")
    assert result.status is ToolStatus.FAILED
    assert result.error_code == "ANCHOR_NOT_FOUND"
    body = json.loads(result.model_content)
    assert body["occurrences"] == 0
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "abc\n"


def test_multiple_matches(svc: MutationService, tmp_path: Path):
    (tmp_path / "a.py").write_text("xx yy xx\n", encoding="utf-8")
    call = _call("edit_file", {"path": "a.py", "old_text": "xx", "new_text": "z"})
    result = svc.prepare_edit(call, path="a.py", old_text="xx", new_text="z")
    assert result.error_code == "ANCHOR_AMBIGUOUS"
    assert json.loads(result.model_content)["occurrences"] == 2
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "xx yy xx\n"


def test_empty_anchor(svc: MutationService, tmp_path: Path):
    (tmp_path / "a.py").write_text("x\n", encoding="utf-8")
    call = _call("edit_file", {"path": "a.py", "old_text": "   ", "new_text": "y"})
    result = svc.prepare_edit(call, path="a.py", old_text="   ", new_text="y")
    assert result.error_code == "EMPTY_ANCHOR"


def test_old_equals_new(svc: MutationService, tmp_path: Path):
    (tmp_path / "a.py").write_text("same\n", encoding="utf-8")
    call = _call("edit_file", {"path": "a.py", "old_text": "same", "new_text": "same"})
    result = svc.prepare_edit(call, path="a.py", old_text="same", new_text="same")
    assert result.error_code == "NO_OP"


def test_full_file_replace_blocked(svc: MutationService, tmp_path: Path):
    content = "entire file\n"
    (tmp_path / "a.py").write_text(content, encoding="utf-8")
    call = _call("edit_file", {"path": "a.py", "old_text": content, "new_text": "other\n"})
    result = svc.prepare_edit(call, path="a.py", old_text=content, new_text="other\n")
    assert result.error_code == "FULL_FILE_REPLACE_BLOCKED"


def test_crlf_preservation(svc: MutationService, tmp_path: Path):
    raw = b"line1\r\nline2\r\n"
    (tmp_path / "a.py").write_bytes(raw)
    call = _call(
        "edit_file",
        {"path": "a.py", "old_text": "line2", "new_text": "LINE2"},
    )
    prepared = svc.prepare_edit(call, path="a.py", old_text="line2", new_text="LINE2")
    from xsimon.editing import PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    applied = svc.apply_prepared(prepared)
    from xsimon.editing import AppliedMutation

    assert isinstance(applied, AppliedMutation)
    out = (tmp_path / "a.py").read_bytes()
    assert b"\r\n" in out
    assert out == b"line1\r\nLINE2\r\n"


def test_lf_and_missing_final_newline(svc: MutationService, tmp_path: Path):
    (tmp_path / "a.py").write_bytes(b"alpha beta")
    prepared = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "beta", "new_text": "gamma"}),
        path="a.py",
        old_text="beta",
        new_text="gamma",
    )
    from xsimon.editing import AppliedMutation, PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    applied = svc.apply_prepared(prepared)
    assert isinstance(applied, AppliedMutation)
    assert (tmp_path / "a.py").read_bytes() == b"alpha gamma"


def test_unicode_edit(svc: MutationService, tmp_path: Path):
    (tmp_path / "a.py").write_text("café résumé\n", encoding="utf-8")
    prepared = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "résumé", "new_text": "ok"}),
        path="a.py",
        old_text="résumé",
        new_text="ok",
    )
    from xsimon.editing import AppliedMutation, PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    applied = svc.apply_prepared(prepared)
    assert isinstance(applied, AppliedMutation)
    assert "ok" in (tmp_path / "a.py").read_text(encoding="utf-8")


def test_sensitive_and_absolute_and_traversal(svc: MutationService, tmp_path: Path):
    (tmp_path / ".env").write_text("S=1\n", encoding="utf-8")
    r = svc.prepare_edit(
        _call("edit_file", {"path": ".env", "old_text": "S=1", "new_text": "S=2"}),
        path=".env",
        old_text="S=1",
        new_text="S=2",
    )
    assert r.error_code == "SENSITIVE_PATH"
    r2 = svc.prepare_edit(
        _call("edit_file", {"path": "/etc/passwd", "old_text": "x", "new_text": "y"}),
        path="/etc/passwd",
        old_text="x",
        new_text="y",
    )
    assert r2.error_code == "ABSOLUTE_PATH_NOT_ALLOWED"
    r3 = svc.prepare_edit(
        _call("edit_file", {"path": "../x", "old_text": "x", "new_text": "y"}),
        path="../x",
        old_text="x",
        new_text="y",
    )
    assert r3.error_code == "PATH_TRAVERSAL"


def test_symlink_target_mutation_denied(svc: MutationService, tmp_path: Path):
    (tmp_path / "real.py").write_text("data\n", encoding="utf-8")
    (tmp_path / "link.py").symlink_to(tmp_path / "real.py")
    r = svc.prepare_edit(
        _call("edit_file", {"path": "link.py", "old_text": "data", "new_text": "x"}),
        path="link.py",
        old_text="data",
        new_text="x",
    )
    assert r.error_code in {"SYMLINK_DISABLED", "SYMLINK_ESCAPE"}
    assert (tmp_path / "real.py").read_text(encoding="utf-8") == "data\n"


def test_directory_target(svc: MutationService, tmp_path: Path):
    (tmp_path / "d").mkdir()
    r = svc.prepare_edit(
        _call("edit_file", {"path": "d", "old_text": "x", "new_text": "y"}),
        path="d",
        old_text="x",
        new_text="y",
    )
    assert r.error_code == "NOT_REGULAR_FILE"


def test_preview_too_large(svc: MutationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("xsimon.editing.MAX_PREVIEW_CHARS", 50)
    (tmp_path / "a.py").write_text("short\n" + ("x" * 20) + "\n", encoding="utf-8")
    r = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "short", "new_text": "LONG" * 40}),
        path="a.py",
        old_text="short",
        new_text="LONG" * 40,
    )
    assert r.error_code == "PREVIEW_TOO_LARGE"


def test_write_new_file(svc: MutationService, tmp_path: Path):
    call = _call("write_file", {"path": "new.py", "content": "print(1)\n"})
    prepared = svc.prepare_write(call, path="new.py", content="print(1)\n")
    from xsimon.editing import AppliedMutation, PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    assert not (tmp_path / "new.py").exists()
    applied = svc.apply_prepared(prepared)
    assert isinstance(applied, AppliedMutation)
    data = (tmp_path / "new.py").read_bytes()
    assert data == b"print(1)\n"
    assert stat.S_IMODE((tmp_path / "new.py").stat().st_mode) == 0o644
    assert applied.after_hash == content_hash(data)


def test_write_rejects_existing(svc: MutationService, tmp_path: Path):
    (tmp_path / "a.py").write_text("x\n", encoding="utf-8")
    r = svc.prepare_write(
        _call("write_file", {"path": "a.py", "content": "y\n"}),
        path="a.py",
        content="y\n",
    )
    assert r.error_code == "TARGET_EXISTS"


def test_write_rejects_symlink(svc: MutationService, tmp_path: Path):
    (tmp_path / "t").write_text("x\n", encoding="utf-8")
    (tmp_path / "link").symlink_to(tmp_path / "t")
    r = svc.prepare_write(
        _call("write_file", {"path": "link", "content": "y\n"}),
        path="link",
        content="y\n",
    )
    assert r.error_code == "TARGET_EXISTS"


def test_write_missing_parent(svc: MutationService, tmp_path: Path):
    r = svc.prepare_write(
        _call("write_file", {"path": "nope/file.py", "content": "x\n"}),
        path="nope/file.py",
        content="x\n",
    )
    assert r.error_code in {"NOT_FOUND", "NOT_DIRECTORY"}


def test_write_nul_content(svc: MutationService, tmp_path: Path):
    r = svc.prepare_write(
        _call("write_file", {"path": "a.py", "content": "a\x00b"}),
        path="a.py",
        content="a\x00b",
    )
    assert r.error_code == "NUL_CONTENT"


def test_stale_preview_hash(svc: MutationService, tmp_path: Path):
    (tmp_path / "a.py").write_text("one two\n", encoding="utf-8")
    prepared = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "two", "new_text": "three"}),
        path="a.py",
        old_text="two",
        new_text="three",
    )
    from xsimon.editing import PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    (tmp_path / "a.py").write_text("one changed\n", encoding="utf-8")
    result = svc.apply_prepared(prepared)
    assert result.error_code == "STALE_PREVIEW"
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "one changed\n"


def test_stale_new_file_appears(svc: MutationService, tmp_path: Path):
    prepared = svc.prepare_write(
        _call("write_file", {"path": "n.py", "content": "x\n"}),
        path="n.py",
        content="x\n",
    )
    from xsimon.editing import PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    (tmp_path / "n.py").write_text("race\n", encoding="utf-8")
    result = svc.apply_prepared(prepared)
    assert result.error_code == "STALE_PREVIEW"
    assert (tmp_path / "n.py").read_text(encoding="utf-8") == "race\n"


def test_mode_preserved_on_edit(svc: MutationService, tmp_path: Path):
    p = tmp_path / "a.py"
    p.write_text("foo bar\n", encoding="utf-8")
    os.chmod(p, 0o640)
    prepared = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "bar", "new_text": "baz"}),
        path="a.py",
        old_text="bar",
        new_text="baz",
    )
    from xsimon.editing import AppliedMutation, PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    applied = svc.apply_prepared(prepared)
    assert isinstance(applied, AppliedMutation)
    assert stat.S_IMODE(p.stat().st_mode) == 0o640


def test_registry_six_tools():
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


def test_no_temp_files_left(svc: MutationService, tmp_path: Path):
    (tmp_path / "a.py").write_text("aa bb\n", encoding="utf-8")
    prepared = svc.prepare_edit(
        _call("edit_file", {"path": "a.py", "old_text": "bb", "new_text": "cc"}),
        path="a.py",
        old_text="bb",
        new_text="cc",
    )
    from xsimon.editing import PreparedMutation

    assert isinstance(prepared, PreparedMutation)
    svc.apply_prepared(prepared)
    leftovers = [p for p in tmp_path.iterdir() if p.name.startswith(".xsimon-")]
    assert leftovers == []
