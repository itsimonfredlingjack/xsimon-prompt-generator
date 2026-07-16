"""Read-only workspace tools: list_files, read_file, grep confinement tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from xsimon.protocol import ToolCall, ToolStatus
from xsimon.tools import grep as grep_mod
from xsimon.tools import list_files as list_files_mod
from xsimon.tools import read_file as read_file_mod
from xsimon.tools.registry import default_registry
from xsimon.workspace import Workspace, WorkspaceError


def _call(name: str, args: dict) -> ToolCall:
    import json

    return ToolCall(
        id="t1",
        name=name,
        arguments_raw=json.dumps(args),
        arguments=args,
    )


def test_deterministic_file_listing(tmp_path: Path):
    (tmp_path / "b.txt").write_text("b", encoding="utf-8")
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "c.txt").write_text("c", encoding="utf-8")
    ws = Workspace(tmp_path)
    result = list_files_mod.run(_call("list_files", {}), {}, ws)
    assert result.status is ToolStatus.SUCCESS
    import json

    payload = json.loads(result.model_content)
    assert payload["paths"] == sorted(payload["paths"])
    assert "a.txt" in payload["paths"]
    assert "sub/c.txt" in payload["paths"]


def test_list_truncation(tmp_path: Path):
    for i in range(250):
        (tmp_path / f"f{i:04d}.txt").write_text("x", encoding="utf-8")
    ws = Workspace(tmp_path)
    result = list_files_mod.run(_call("list_files", {}), {}, ws)
    import json

    payload = json.loads(result.model_content)
    assert payload["truncated"] is True
    assert payload["count"] <= 200
    assert payload["total"] >= 250


def test_ignored_directory(tmp_path: Path):
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "secret.js").write_text("x", encoding="utf-8")
    (tmp_path / "ok.py").write_text("ok", encoding="utf-8")
    ws = Workspace(tmp_path)
    result = list_files_mod.run(_call("list_files", {}), {}, ws)
    import json

    paths = json.loads(result.model_content)["paths"]
    assert "ok.py" in paths
    assert not any("node_modules" in p for p in paths)


def test_read_file_line_numbers(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("line1\nline2\nline3\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    result = read_file_mod.run(
        _call("read_file", {"path": "src/app.py", "start_line": 2, "end_line": 3}),
        {"path": "src/app.py", "start_line": 2, "end_line": 3},
        ws,
    )
    assert result.status is ToolStatus.SUCCESS
    import json

    payload = json.loads(result.model_content)
    assert "     2|line2" in payload["content"]
    assert payload["total_lines"] == 3
    assert "content_hash" in payload


def test_read_truncation(tmp_path: Path):
    lines = "\n".join(f"L{i}" for i in range(1, 500))
    (tmp_path / "big.py").write_text(lines, encoding="utf-8")
    ws = Workspace(tmp_path)
    result = read_file_mod.run(
        _call("read_file", {"path": "big.py"}),
        {"path": "big.py"},
        ws,
    )
    import json

    payload = json.loads(result.model_content)
    assert payload["truncated"] is True
    assert result.truncated is True


def test_unknown_file(tmp_path: Path):
    ws = Workspace(tmp_path)
    result = read_file_mod.run(
        _call("read_file", {"path": "missing.py"}),
        {"path": "missing.py"},
        ws,
    )
    assert result.status is ToolStatus.INVALID
    assert result.error_code == "NOT_FOUND"


def test_directory_passed_to_read_file(tmp_path: Path):
    (tmp_path / "d").mkdir()
    ws = Workspace(tmp_path)
    result = read_file_mod.run(
        _call("read_file", {"path": "d"}),
        {"path": "d"},
        ws,
    )
    assert result.status is ToolStatus.INVALID
    assert result.error_code == "NOT_REGULAR_FILE"


def test_binary_file(tmp_path: Path):
    (tmp_path / "bin.dat").write_bytes(b"hello\x00world")
    ws = Workspace(tmp_path)
    result = read_file_mod.run(
        _call("read_file", {"path": "bin.dat"}),
        {"path": "bin.dat"},
        ws,
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code == "binary_file"


def test_invalid_utf8(tmp_path: Path):
    (tmp_path / "bad.txt").write_bytes(b"\xff\xfe not utf8")
    ws = Workspace(tmp_path)
    result = read_file_mod.run(
        _call("read_file", {"path": "bad.txt"}),
        {"path": "bad.txt"},
        ws,
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code == "invalid_utf8"


def test_oversized_file(tmp_path: Path):
    (tmp_path / "huge.txt").write_bytes(b"x" * (256 * 1024 + 1))
    ws = Workspace(tmp_path)
    result = read_file_mod.run(
        _call("read_file", {"path": "huge.txt"}),
        {"path": "huge.txt"},
        ws,
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code == "oversized_file"


def test_sensitive_file(tmp_path: Path):
    (tmp_path / ".env").write_text("SECRET=1", encoding="utf-8")
    ws = Workspace(tmp_path)
    result = read_file_mod.run(
        _call("read_file", {"path": ".env"}),
        {"path": ".env"},
        ws,
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code == "SENSITIVE_PATH"


def test_workspace_escape_dotdot(tmp_path: Path):
    outside = tmp_path.parent / "outside_secret.txt"
    outside.write_text("nope", encoding="utf-8")
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("../outside_secret.txt")
    assert ei.value.code == "PATH_TRAVERSAL"
    result = read_file_mod.run(
        _call("read_file", {"path": "../outside_secret.txt"}),
        {"path": "../outside_secret.txt"},
        ws,
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code == "PATH_TRAVERSAL"


def test_absolute_external_path(tmp_path: Path):
    ws = Workspace(tmp_path)
    result = read_file_mod.run(
        _call("read_file", {"path": "/etc/passwd"}),
        {"path": "/etc/passwd"},
        ws,
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code == "ABSOLUTE_PATH_NOT_ALLOWED"


def test_symlink_escape(tmp_path: Path):
    outside = tmp_path.parent / "escape_target.txt"
    outside.write_text("secret", encoding="utf-8")
    link = tmp_path / "link.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks not supported")
    ws = Workspace(tmp_path)
    result = read_file_mod.run(
        _call("read_file", {"path": "link.txt"}),
        {"path": "link.txt"},
        ws,
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code in {"SYMLINK_ESCAPE", "OUTSIDE_WORKSPACE", "SYMLINK_DISABLED"}


def test_grep_line_numbers(tmp_path: Path):
    (tmp_path / "a.py").write_text("foo\nbar match here\nbaz\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    result = grep_mod.run(
        _call("grep", {"pattern": "match"}),
        {"pattern": "match"},
        ws,
    )
    assert result.status is ToolStatus.SUCCESS
    import json

    payload = json.loads(result.model_content)
    assert payload["matches"][0]["line"] == 2
    assert payload["matches"][0]["path"] == "a.py"


def test_grep_truncation(tmp_path: Path):
    lines = "\n".join(f"hit {i}" for i in range(200))
    (tmp_path / "many.txt").write_text(lines, encoding="utf-8")
    ws = Workspace(tmp_path)
    result = grep_mod.run(
        _call("grep", {"pattern": "hit"}),
        {"pattern": "hit"},
        ws,
    )
    import json

    payload = json.loads(result.model_content)
    assert payload["truncated"] is True
    assert payload["count"] <= 80
    assert payload["omitted"] > 0


def test_grep_invalid_pattern(tmp_path: Path):
    ws = Workspace(tmp_path)
    result = grep_mod.run(
        _call("grep", {"pattern": "[unterminated"}),
        {"pattern": "[unterminated"},
        ws,
    )
    assert result.status is ToolStatus.INVALID
    assert result.error_code == "invalid_pattern"


def test_no_write_or_shell_tools():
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
    assert reg.has_write_or_shell() is False
    assert reg.get("delete_file") is None
    assert reg.get("bash") is None


def test_registry_unknown_tool(tmp_path: Path):
    reg = default_registry()
    ws = Workspace(tmp_path)
    result = reg.execute(
        ToolCall(id="x", name="delete_file", arguments_raw='{"path":"a"}'),
        ws,
    )
    assert result.status is ToolStatus.INVALID
    assert result.error_code == "unknown_tool"


def test_no_subprocess_starts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import subprocess

    def boom(*_a, **_k):
        raise AssertionError("subprocess must not be used")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(os, "system", boom)
    (tmp_path / "a.py").write_text("hello world", encoding="utf-8")
    ws = Workspace(tmp_path)
    reg = default_registry()
    reg.execute(_call("list_files", {}), ws)
    reg.execute(_call("read_file", {"path": "a.py"}), ws)
    reg.execute(_call("grep", {"pattern": "hello"}), ws)


def test_no_filesystem_mutation(tmp_path: Path):
    target = tmp_path / "a.py"
    target.write_text("original", encoding="utf-8")
    before = list(tmp_path.rglob("*"))
    mtime = target.stat().st_mtime_ns
    ws = Workspace(tmp_path)
    reg = default_registry()
    reg.execute(_call("list_files", {}), ws)
    reg.execute(_call("read_file", {"path": "a.py"}), ws)
    reg.execute(_call("grep", {"pattern": "orig"}), ws)
    assert target.read_text(encoding="utf-8") == "original"
    assert target.stat().st_mtime_ns == mtime
    assert list(tmp_path.rglob("*")) == before
