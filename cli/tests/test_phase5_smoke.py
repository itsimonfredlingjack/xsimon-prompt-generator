"""Deterministic Phase 5 smoke: prepare, approve path, git inspect, blocks."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from xsimon.events import EventLedger
from xsimon.execution import ExecutionService, PreparedCommand
from xsimon.permissions import PermissionEngine
from xsimon.protocol import ToolCall, ToolStatus
from xsimon.reporting import build_change_report
from xsimon.tools.registry import default_registry
from xsimon.workspace import Workspace


def test_phase5_end_to_end_smoke(tmp_path: Path):
    # mini project
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@example.com"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "t"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    (tmp_path / "tracked.txt").write_text("t\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.txt"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "init"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )

    ws = Workspace(tmp_path)
    ledger = EventLedger()
    eng = PermissionEngine(ws, ledger=ledger)
    svc = ExecutionService(ws, permissions=eng, ledger=ledger)

    # compileall validation
    call = ToolCall(
        id="c1",
        name="shell",
        arguments_raw=json.dumps(
            {"argv": ["python3", "-m", "compileall", "-q", "pkg"]}
        ),
        arguments={"argv": ["python3", "-m", "compileall", "-q", "pkg"]},
    )
    prepared = svc.prepare(
        call, argv=["python3", "-m", "compileall", "-q", "pkg"], cwd="."
    )
    assert isinstance(prepared, PreparedCommand)
    result = svc.run_prepared(prepared)
    assert result.exit_code == 0
    assert result.validation.result == "PASSED"

    # git status inspection
    call2 = ToolCall(
        id="c2",
        name="shell",
        arguments_raw=json.dumps({"argv": ["git", "status", "--porcelain"]}),
        arguments={"argv": ["git", "status", "--porcelain"]},
    )
    p2 = svc.prepare(call2, argv=["git", "status", "--porcelain"])
    assert isinstance(p2, PreparedCommand)
    r2 = svc.run_prepared(p2)
    assert r2.exit_code == 0
    assert r2.validation.result == "NOT_APPLICABLE"

    # blocked destructive
    call3 = ToolCall(
        id="c3",
        name="shell",
        arguments_raw=json.dumps({"argv": ["git", "push"]}),
        arguments={"argv": ["git", "push"]},
    )
    blocked = svc.prepare(call3, argv=["git", "push"])
    assert not isinstance(blocked, PreparedCommand)
    assert blocked.status is ToolStatus.DENIED

    # no unexpected mutation of tracked content
    assert (tmp_path / "tracked.txt").read_text(encoding="utf-8") == "t\n"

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

    report = build_change_report(
        ledger=ledger,
        execution=svc,
        model_text="tests passed and everything is great",
    )
    assert "Validation" in report
    assert "PASSED" in report or "compileall" in report
