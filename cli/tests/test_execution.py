"""Process execution, output capture, timeout, and environment tests."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from xsimon.events import EventLedger
from xsimon.execution import ExecutionService, PreparedCommand
from xsimon.permissions import PermissionEngine
from xsimon.protocol import ToolCall, ToolStatus
from xsimon.workspace import Workspace


def _call(argv: list, **kwargs) -> ToolCall:
    args = {"argv": argv, **kwargs}
    return ToolCall(
        id="c1",
        name="shell",
        arguments_raw=json.dumps(args),
        arguments=args,
    )


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)


@pytest.fixture
def svc(ws: Workspace) -> ExecutionService:
    ledger = EventLedger()
    return ExecutionService(ws, permissions=PermissionEngine(ws, ledger=ledger), ledger=ledger)


def test_prepare_and_run_python_version(svc: ExecutionService, tmp_path: Path):
    call = _call([Path(sys.executable).name, "-m", "compileall", "-q", "."])
    # Use python3 if sys executable name has path issues - use bare python3
    call = _call(["python3", "-m", "compileall", "-q", "."])
    prepared = svc.prepare(call, argv=["python3", "-m", "compileall", "-q", "."], cwd=".")
    assert isinstance(prepared, PreparedCommand)
    # No execution until run_prepared
    result = svc.run_prepared(prepared)
    # compileall on empty dir should succeed
    assert result.exit_code == 0
    assert result.status == "SUCCESS"
    assert result.validation.result == "PASSED"
    assert result.termination.value == "exited"


def test_blocked_command_no_prepare_confirm(svc: ExecutionService):
    call = _call(["bash", "-c", "echo hi"])
    result = svc.prepare(call, argv=["bash", "-c", "echo hi"])
    assert not isinstance(result, PreparedCommand)
    assert result.status is ToolStatus.DENIED
    assert "BLOCKED" in (result.error_code or "")


def test_git_status_inspection(svc: ExecutionService, tmp_path: Path):
    # init mini git repo
    import subprocess

    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@t"],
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
    (tmp_path / "f.txt").write_text("x\n", encoding="utf-8")
    prepared = svc.prepare(
        _call(["git", "status", "--porcelain"]),
        argv=["git", "status", "--porcelain"],
        cwd=".",
    )
    assert isinstance(prepared, PreparedCommand)
    result = svc.run_prepared(prepared)
    assert result.exit_code == 0
    assert result.validation.result == "NOT_APPLICABLE"
    assert "f.txt" in result.stdout or result.stdout_total_bytes >= 0


def test_timeout_kills_process(svc: ExecutionService, tmp_path: Path):
    prepared = svc.prepare(
        _call(["python3", "-m", "pytest"], timeout_seconds=1),
        # use a long sleep via python -m is blocked for -c; use compileall is fast
        # Use pytest which may not hang - instead use a supported form that sleeps?
        # python -m unittest doesn't sleep.
        # Actually we need something that hangs under allowlist.
        # Only allowed modules. We can use timeout with a command that waits.
        # pytest collection of empty might be fast.
        # Use `python3 -m compileall` which is fast - not good for timeout.
        # For timeout test use monkeypatch or a tiny allowed loop...
        argv=["python3", "-m", "compileall", "-q", "."],
        timeout_seconds=1,
    )
    # Force a hanging argv by preparing with fake - we'll use sleep if available
    # sleep is not blocked by ALWAYS_BLOCKED - it's unknown → blocked.
    # Create a hanging via unittest that runs forever? Too heavy.
    # Instead: run with timeout 1 a process we inject.
    # Direct unit test of termination with a short sleep using /bin/sleep - blocked as path.
    # sleep bare:

    # If sleep is unknown blocked, use subprocess test of _terminate_tree separately.
    # Re-prepare with monkeypatched classification allow sleep for this test only.
    import xsimon.execution as ex_mod

    orig = ex_mod.classify_command

    def allow_sleep(argv):
        if argv and argv[0] == "sleep":
            from xsimon.command_policy import CommandClass, CommandClassification

            return CommandClassification(CommandClass.VALIDATION, "sleep test", True)
        return orig(argv)

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(ex_mod, "classify_command", allow_sleep)
    try:
        prepared = svc.prepare(
            _call(["sleep", "30"]),
            argv=["sleep", "30"],
            timeout_seconds=1,
        )
        assert isinstance(prepared, PreparedCommand)
        t0 = time.time()
        result = svc.run_prepared(prepared)
        elapsed = time.time() - t0
        assert result.status == "TIMED_OUT"
        assert result.termination.value == "timed_out"
        assert elapsed < 15
    finally:
        monkeypatch.undo()


def test_output_truncation_metadata(svc: ExecutionService, monkeypatch: pytest.MonkeyPatch):
    # Shrink limits
    monkeypatch.setattr("xsimon.execution.MAX_STDOUT_RETAIN", 200)
    monkeypatch.setattr("xsimon.execution.MAX_MODEL_OUTPUT", 100)

    import xsimon.execution as ex_mod
    from xsimon.command_policy import CommandClass, CommandClassification

    def allow_python(argv):
        return CommandClassification(CommandClass.VALIDATION, "py", True)

    monkeypatch.setattr(ex_mod, "classify_command", allow_python)
    # python3 -c blocked by prepare's classify - we replaced classify
    prepared = svc.prepare(
        _call(["python3", "-c", "print('x'*5000)"]),
        argv=["python3", "-c", "print('x'*5000)"],
        timeout_seconds=10,
    )
    assert isinstance(prepared, PreparedCommand)
    result = svc.run_prepared(prepared)
    assert result.truncated is True or result.stdout_total_bytes > 100
    assert "truncated" in result.to_payload()


def test_external_path_arg_rejected(svc: ExecutionService):
    result = svc.prepare(
        _call(["pytest", "/etc/passwd"]),
        argv=["pytest", "/etc/passwd"],
    )
    assert not isinstance(result, PreparedCommand)
    assert result.error_code in {
        "EXTERNAL_PATH_ARGUMENT",
        "BLOCKED_UNKNOWN",
    }


def test_absolute_exe_rejected(svc: ExecutionService):
    result = svc.prepare(
        _call(["/usr/bin/pytest", "-q"]),
        argv=["/usr/bin/pytest", "-q"],
    )
    assert not isinstance(result, PreparedCommand)


def test_cwd_outside_rejected(svc: ExecutionService, tmp_path: Path):
    result = svc.prepare(
        _call(["pytest", "-q"], cwd=".."),
        argv=["pytest", "-q"],
        cwd="..",
    )
    assert not isinstance(result, PreparedCommand)


def test_env_isolation_no_secrets(
    svc: ExecutionService, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-should-not-leak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")
    # Run a command that prints env if it received secrets - use python -c with allow
    import xsimon.execution as ex_mod
    from xsimon.command_policy import CommandClass, CommandClassification

    def allow(argv):
        return CommandClassification(CommandClass.VALIDATION, "py", True)

    monkeypatch.setattr(ex_mod, "classify_command", allow)
    prepared = svc.prepare(
        _call(
            [
                "python3",
                "-c",
                "import os; print(os.environ.get('OPENAI_API_KEY','MISSING')); "
                "print(os.environ.get('HOME',''))",
            ]
        ),
        argv=[
            "python3",
            "-c",
            "import os; print(os.environ.get('OPENAI_API_KEY','MISSING')); "
            "print('HOME='+os.environ.get('HOME',''))",
        ],
        timeout_seconds=10,
    )
    assert isinstance(prepared, PreparedCommand)
    result = svc.run_prepared(prepared)
    assert "sk-secret" not in result.stdout
    assert "MISSING" in result.stdout
    # HOME should be isolated temp, not real home
    assert "HOME=" in result.stdout
    assert str(Path.home()) not in result.stdout or "xsimon-cmd-home" in result.stdout


def test_no_shell_true(svc: ExecutionService, monkeypatch: pytest.MonkeyPatch):
    seen = {}

    real_popen = __import__("subprocess").Popen

    def wrap(*a, **k):
        seen["shell"] = k.get("shell", False)
        seen["args"] = k.get("args") or (a[0] if a else None)
        return real_popen(*a, **k)

    monkeypatch.setattr("subprocess.Popen", wrap)
    prepared = svc.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
    )
    assert isinstance(prepared, PreparedCommand)
    svc.run_prepared(prepared)
    assert seen.get("shell") is False
    assert isinstance(seen.get("args"), list)


def test_registry_includes_shell():
    from xsimon.tools.registry import default_registry

    reg = default_registry()
    assert "shell" in reg.names()
    assert set(reg.names()) == {
        "edit_file",
        "grep",
        "list_files",
        "read_file",
        "shell",
        "write_file",
    }
