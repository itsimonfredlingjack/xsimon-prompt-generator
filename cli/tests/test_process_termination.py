"""Process group termination on timeout and cancel."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from xsimon.command_policy import CommandClass, CommandClassification
from xsimon.events import EventLedger
from xsimon.execution import ExecutionService, ProcessTermination
from xsimon.permissions import PermissionEngine
from xsimon.protocol import ToolCall
from xsimon.workspace import Workspace


def test_cancel_flag_terminates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import xsimon.execution as ex_mod

    def allow_sleep(argv):
        return CommandClassification(CommandClass.VALIDATION, "sleep", True)

    monkeypatch.setattr(ex_mod, "classify_command", allow_sleep)
    ws = Workspace(tmp_path)
    ledger = EventLedger()
    eng = PermissionEngine(ws, ledger=ledger)
    svc = ExecutionService(ws, permissions=eng, ledger=ledger)
    call = ToolCall(
        id="c1",
        name="shell",
        arguments_raw='{"argv":["sleep","20"]}',
        arguments={"argv": ["sleep", "20"]},
    )
    prepared = svc.prepare(call, argv=["sleep", "20"], timeout_seconds=30)
    from xsimon.execution import PreparedCommand

    assert isinstance(prepared, PreparedCommand)
    cancel = [False]

    def flip():
        time.sleep(0.3)
        cancel[0] = True

    import threading

    threading.Thread(target=flip, daemon=True).start()
    t0 = time.time()
    result = svc.run_prepared(prepared, cancel_flag=cancel)
    assert time.time() - t0 < 15
    assert result.termination is ProcessTermination.CANCELLED
    assert result.status == "CANCELLED"


def test_timeout_escalation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import xsimon.execution as ex_mod

    def allow_sleep(argv):
        return CommandClassification(CommandClass.VALIDATION, "sleep", True)

    monkeypatch.setattr(ex_mod, "classify_command", allow_sleep)
    ws = Workspace(tmp_path)
    svc = ExecutionService(ws, ledger=EventLedger())
    call = ToolCall(
        id="c1",
        name="shell",
        arguments_raw='{"argv":["sleep","60"]}',
        arguments={"argv": ["sleep", "60"]},
    )
    prepared = svc.prepare(call, argv=["sleep", "60"], timeout_seconds=1)
    from xsimon.execution import PreparedCommand

    assert isinstance(prepared, PreparedCommand)
    t0 = time.time()
    result = svc.run_prepared(prepared)
    assert time.time() - t0 < 20
    assert result.termination is ProcessTermination.TIMED_OUT
    assert result.status == "TIMED_OUT"
    assert result.validation.result == "FAILED"
