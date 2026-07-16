"""Integration smoke: workspace boundary for list/read/grep tools."""

from __future__ import annotations

import json
from pathlib import Path

from xsimon.events import EventLedger
from xsimon.permissions import PermissionEngine
from xsimon.protocol import ToolCall, ToolStatus
from xsimon.tools import grep as grep_mod
from xsimon.tools import list_files as list_files_mod
from xsimon.tools import read_file as read_file_mod
from xsimon.tools.registry import default_registry
from xsimon.workspace import Workspace


def _call(name: str, args: dict) -> ToolCall:
    return ToolCall(id="t1", name=name, arguments_raw=json.dumps(args), arguments=args)


def test_ordinary_file_list_read_grep(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text(
        "def createLmStudioProvider():\n    return True\n",
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text("SECRET=do-not-leak\n", encoding="utf-8")
    outside = tmp_path.parent / "outside_p3.txt"
    outside.write_text("external", encoding="utf-8")
    (tmp_path / "ext_link").symlink_to(outside)

    ws = Workspace(tmp_path)
    ledger = EventLedger()
    perms = PermissionEngine(ws, ledger=ledger)

    listed = list_files_mod.run(_call("list_files", {}), {}, ws, permissions=perms)
    assert listed.status is ToolStatus.SUCCESS
    paths = json.loads(listed.model_content)["paths"]
    assert "src/app.py" in paths
    assert not any(".env" in p for p in paths)

    read = read_file_mod.run(
        _call("read_file", {"path": "src/app.py"}),
        {"path": "src/app.py"},
        ws,
        permissions=perms,
    )
    assert read.status is ToolStatus.SUCCESS
    assert "createLmStudioProvider" in json.loads(read.model_content)["content"]

    grepped = grep_mod.run(
        _call("grep", {"pattern": "createLmStudioProvider"}),
        {"pattern": "createLmStudioProvider"},
        ws,
        permissions=perms,
    )
    assert grepped.status is ToolStatus.SUCCESS
    matches = json.loads(grepped.model_content)["matches"]
    assert matches and matches[0]["path"] == "src/app.py"

    # .env not searchable
    env_grep = grep_mod.run(
        _call("grep", {"pattern": "SECRET"}),
        {"pattern": "SECRET"},
        ws,
        permissions=perms,
    )
    env_matches = json.loads(env_grep.model_content)["matches"]
    assert not any(m["path"] == ".env" for m in env_matches)

    # direct .env denied
    denied = read_file_mod.run(
        _call("read_file", {"path": ".env"}),
        {"path": ".env"},
        ws,
        permissions=perms,
    )
    assert denied.status is ToolStatus.DENIED
    assert "SECRET=do-not-leak" not in denied.model_content

    # external symlink denied
    ext = read_file_mod.run(
        _call("read_file", {"path": "ext_link"}),
        {"path": "ext_link"},
        ws,
        permissions=perms,
    )
    assert ext.status is ToolStatus.DENIED

    # no mutation
    assert (tmp_path / "src" / "app.py").read_text(encoding="utf-8").startswith("def ")
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "SECRET=do-not-leak\n"

    # permission events recorded
    assert "permission.evaluated" in ledger.kinds()
    # no durable audit files
    assert list(tmp_path.rglob("*.jsonl")) == []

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


def test_events_jsonl_and_permission_coverage(tmp_path: Path):
    from xsimon.permissions import ActionCategory

    ws = Workspace(tmp_path)
    ledger = EventLedger()
    eng = PermissionEngine(ws, ledger=ledger)
    eng.evaluate_read("read_file", "a.py")
    eng.evaluate(ActionCategory.WRITE, "write_file", "b.py")

    lines = ledger.to_jsonl().splitlines()
    assert lines
    for line in lines:
        obj = json.loads(line)
        assert set(obj) >= {"sequence", "timestamp", "event_type", "safe_payload"}
    seqs = [json.loads(line)["sequence"] for line in lines]
    assert seqs == sorted(seqs)
    assert seqs == list(range(1, len(seqs) + 1))
    assert "permission.evaluated" in ledger.kinds()
    assert "permission.confirmation_created" in ledger.kinds()
