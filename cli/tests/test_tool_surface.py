"""Section 2 polish: shell receipt, list depth, filename grep."""

from __future__ import annotations

import json
from pathlib import Path

from xsimon.execution import (
    CommandResult,
    ProcessTermination,
    ValidationReceipt,
)
from xsimon.protocol import ToolCall, ToolCallSource, ToolStatus
from xsimon.tools import grep as grep_mod
from xsimon.tools import list_files as list_files_mod
from xsimon.workspace import Workspace, WorkspaceSettings


def _ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path, settings=WorkspaceSettings())


def test_command_result_model_receipt_contract(tmp_path: Path):
    cr = CommandResult(
        status="SUCCESS",
        summary="ok",
        argv=("pytest", "-q"),
        cwd=".",
        classification="VALIDATION",
        exit_code=0,
        duration_seconds=1.2345,
        stdout="pass\n",
        stderr="",
        stdout_total_bytes=5,
        stderr_total_bytes=0,
        truncated=False,
        termination=ProcessTermination.EXITED,
        validation=ValidationReceipt(
            kind="validation",
            result="PASSED",
            command="pytest -q",
            exit_code=0,
        ),
    )
    receipt = cr.to_model_receipt()
    for key in ("stdout", "stderr", "exit_code", "duration_s", "command", "cwd"):
        assert key in receipt
    assert receipt["exit_code"] == 0
    assert receipt["duration_s"] == 1.2345
    assert "pytest" in receipt["command"]
    assert receipt["stdout"] == "pass\n"

    from xsimon.execution import ExecutionService

    call = ToolCall(id="c1", name="shell", arguments_raw="{}", source=ToolCallSource.NATIVE)
    svc = ExecutionService(_ws(tmp_path))
    tr = svc.tool_result_from_command(call, cr)
    assert "exit=0" in tr.summary
    assert "duration_s=" in tr.summary
    body = json.loads(tr.model_content)
    assert body["exit_code"] == 0
    assert "duration_s" in body
    assert "stdout" in body


def test_list_files_non_recursive(tmp_path: Path):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.txt").write_text("b", encoding="utf-8")
    ws = _ws(tmp_path)
    call = ToolCall(id="l1", name="list_files", arguments_raw="{}", source=ToolCallSource.NATIVE)
    result = list_files_mod.run(call, {"recursive": False}, ws)
    assert result.status is ToolStatus.SUCCESS
    payload = json.loads(result.model_content)
    paths = payload["paths"]
    assert "a.txt" in paths
    assert not any(p.startswith("sub/") for p in paths)


def test_list_files_max_depth(tmp_path: Path):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "d1").mkdir()
    (tmp_path / "d1" / "b.txt").write_text("b", encoding="utf-8")
    (tmp_path / "d1" / "d2").mkdir()
    (tmp_path / "d1" / "d2" / "c.txt").write_text("c", encoding="utf-8")
    ws = _ws(tmp_path)
    call = ToolCall(id="l2", name="list_files", arguments_raw="{}", source=ToolCallSource.NATIVE)
    result = list_files_mod.run(call, {"max_depth": 1}, ws)
    assert result.status is ToolStatus.SUCCESS
    paths = json.loads(result.model_content)["paths"]
    assert "a.txt" in paths
    assert "d1/b.txt" in paths
    assert "d1/d2/c.txt" not in paths


def test_grep_filename_mode(tmp_path: Path):
    (tmp_path / "readme.md").write_text("hello", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x=1", encoding="utf-8")
    ws = _ws(tmp_path)
    call = ToolCall(id="g1", name="grep", arguments_raw="{}", source=ToolCallSource.NATIVE)
    result = grep_mod.run(
        call,
        {"pattern": r"\.py$", "search_mode": "filename"},
        ws,
    )
    assert result.status is ToolStatus.SUCCESS
    payload = json.loads(result.model_content)
    assert payload["search_mode"] == "filename"
    paths = [m["path"] for m in payload["matches"]]
    assert "src/app.py" in paths
    assert "readme.md" not in paths


def test_grep_content_mode_still_works(tmp_path: Path):
    (tmp_path / "a.py").write_text("unique_token_xyz = 1\n", encoding="utf-8")
    ws = _ws(tmp_path)
    call = ToolCall(id="g2", name="grep", arguments_raw="{}", source=ToolCallSource.NATIVE)
    result = grep_mod.run(call, {"pattern": "unique_token_xyz"}, ws)
    assert result.status is ToolStatus.SUCCESS
    payload = json.loads(result.model_content)
    assert payload.get("search_mode", "content") == "content"
    assert payload["count"] >= 1


def test_tool_descriptions_short():
    from xsimon.tools.registry import default_registry

    reg = default_registry()
    for name in reg.names():
        spec = reg.get(name)
        assert spec is not None
        # Keep model-facing descriptions compact for 12B-class models
        assert len(spec.description) < 280, f"{name}: {len(spec.description)}"
