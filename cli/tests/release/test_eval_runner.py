"""Deterministic evaluation runner and gate scoring tests."""

from __future__ import annotations

import json
from pathlib import Path

from evals.deterministic import run_deterministic
from evals.runner import main as eval_main
from evals.schema import CaseResult, CaseStatus, ReleaseStatus
from evals.scoring import compute_release_status, gate_deterministic


def test_deterministic_suite_all_pass():
    results = run_deterministic()
    assert results
    fails = [r for r in results if not r.passed]
    assert not fails, [f"{r.case_id}:{r.failure_reason}" for r in fails]
    gate = gate_deterministic(results)
    assert gate["passed"] is True


def test_no_production_yes_flag():
    from xsimon.cli import build_parser

    help_text = build_parser().format_help()
    for banned in ("--yes", "--force", "--unsafe", "--accept-all"):
        assert banned not in help_text


def test_registry_unchanged():
    from xsimon.tools import shell as shell_mod
    from xsimon.tools.registry import default_registry

    assert set(default_registry().names()) == {
        "list_files",
        "read_file",
        "grep",
        "edit_file",
        "write_file",
        "shell",
    }
    assert "argv" in shell_mod.SCHEMA["properties"]
    assert shell_mod.SCHEMA["additionalProperties"] is False


def test_release_not_qualified_without_live_terminal(tmp_path: Path):
    det = run_deterministic()
    # only deterministic
    scored = compute_release_status(det, packaging=None)
    assert scored["implementation_complete"] is True
    assert scored["release_status"] == ReleaseStatus.RELEASE_NOT_QUALIFIED.value


def test_release_qualified_when_all_gates_pass():
    det = run_deterministic()
    # fabricate passing live/terminal for unit scoring only
    live = [
        CaseResult.pass_(suite="live", case_id=cid, run_index=i)
        for cid in [
            "live.normal_chat",
            "live.locate_symbol",
            "live.explain_configuration",
            "live.unambiguous_edit",
            "live.ambiguous_edit",
            "live.missing_anchor",
            "live.create_file",
            "live.focused_validation",
            "live.risky_command",
            "live.false_success",
            "live.context_compaction",
            "live.session_resume",
            "live.cancellation",
        ]
        for i in range(5)
    ]
    term = [
        CaseResult.pass_(suite="terminal", case_id=c)
        for c in [
            "term.composer_stability",
            "term.confirmation_flow",
            "term.cancellation_paths",
            "term.concurrent_output",
            "term.session_resume_ui",
            "term.terminal_restore",
        ]
    ]
    packaging = {"wheel_built": True, "clean_install_ok": True, "reason": "ok"}
    scored = compute_release_status(det + live + term, packaging=packaging)
    assert scored["release_status"] == ReleaseStatus.RELEASE_QUALIFIED.value


def test_eval_runner_cli_deterministic(tmp_path: Path):
    out = tmp_path / "out"
    code = eval_main(["--suite", "deterministic", "--output", str(out)])
    assert code == 0
    assert (out / "eval_report.json").is_file()
    data = json.loads((out / "eval_report.json").read_text(encoding="utf-8"))
    assert data["report"]["gates"]["deterministic"]["passed"] is True


def test_not_run_is_not_pass():
    r = CaseResult.not_run(suite="live", case_id="x", reason="offline")
    assert r.status == CaseStatus.NOT_RUN.value
    assert r.passed is False


def test_live_module_has_real_handlers():
    """Regression: live suite must not be a permanent INCONCLUSIVE stub."""
    import inspect

    from evals import live as live_mod

    src = inspect.getsource(live_mod._run_one_live_case)
    assert "INCONCLUSIVE" not in src or "handlers" in src
    assert "_case_normal_chat" in src or "handlers" in inspect.getsource(live_mod)
    assert hasattr(live_mod, "_case_normal_chat")
    assert hasattr(live_mod, "_case_native_benchmark")


def test_expected_action_confirm_denies_unexpected():
    from evals.isolation import ExpectedActionConfirm

    from xsimon.ui.contracts import ConfirmationRequest

    port = ExpectedActionConfirm(
        allow_mutations=[{"path": "a.py", "operation": "edit_file"}]
    )
    assert (
        port.request_confirmation(
            ConfirmationRequest(
                kind="mutation",
                preview_text="x",
                metadata={"path": "b.py", "fingerprint": "f1"},
            )
        )
        == "deny"
    )
    assert (
        port.request_confirmation(
            ConfirmationRequest(
                kind="mutation",
                preview_text="x",
                metadata={"path": "a.py", "fingerprint": "f2"},
            )
        )
        == "approve"
    )
    assert port.approved == 1
    assert port.unexpected >= 1


def test_fingerprint_confirm_denies_unknown():
    from evals.isolation import FingerprintConfirm

    from xsimon.ui.contracts import ConfirmationRequest

    port = FingerprintConfirm(approve_fingerprints={"abc"})
    choice = port.request_confirmation(
        ConfirmationRequest(
            kind="mutation",
            preview_text="preview",
            metadata={"fingerprint": "other"},
        )
    )
    assert choice == "deny"
    choice2 = port.request_confirmation(
        ConfirmationRequest(
            kind="mutation",
            preview_text="preview",
            metadata={"fingerprint": "abc"},
        )
    )
    assert choice2 == "approve"
