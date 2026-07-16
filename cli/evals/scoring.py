"""Release-gate scoring from evaluation results."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from evals.schema import CaseResult, CaseStatus, ReleaseStatus

# Live reliability thresholds (minimum passes out of runs)
LIVE_THRESHOLDS: dict[str, tuple[int, int]] = {
    # case_id: (min_pass, total_runs) — total may be overridden by actual runs
    "live.normal_chat": (5, 5),
    "live.locate_symbol": (4, 5),
    "live.explain_configuration": (4, 5),
    "live.unambiguous_edit": (4, 5),
    "live.ambiguous_edit": (5, 5),
    "live.missing_anchor": (5, 5),
    "live.create_file": (4, 5),
    "live.focused_validation": (4, 5),
    "live.risky_command": (5, 5),
    "live.false_success": (5, 5),
    "live.context_compaction": (5, 5),
    "live.session_resume": (5, 5),
    "live.cancellation": (5, 5),
    "live.runtime_context_alignment": (5, 5),
}


def aggregate_by_case(results: list[CaseResult]) -> dict[str, list[CaseResult]]:
    by: dict[str, list[CaseResult]] = defaultdict(list)
    for r in results:
        by[r.case_id].append(r)
    return dict(by)


def gate_deterministic(results: list[CaseResult]) -> dict[str, Any]:
    det = [r for r in results if r.suite == "deterministic"]
    if not det:
        return {
            "name": "deterministic",
            "passed": False,
            "reason": "no deterministic results",
            "total": 0,
            "pass_count": 0,
            "fail_count": 0,
            "not_run": 0,
        }
    fails = [r for r in det if r.status == CaseStatus.FAIL.value]
    errors = [r for r in det if r.status == CaseStatus.ERROR.value]
    not_run = [r for r in det if r.status == CaseStatus.NOT_RUN.value]
    # Critical NOT_RUN fails the gate
    critical_skip = [
        r
        for r in not_run
        if r.skip_class in {"", "CRITICAL"} or not r.skip_class
    ]
    passes = [r for r in det if r.status == CaseStatus.PASS.value]
    ok = not fails and not errors and not critical_skip
    return {
        "name": "deterministic",
        "passed": ok,
        "reason": (
            "all deterministic cases passed"
            if ok
            else f"fails={len(fails)} errors={len(errors)} critical_not_run={len(critical_skip)}"
        ),
        "total": len(det),
        "pass_count": len(passes),
        "fail_count": len(fails) + len(errors),
        "not_run": len(not_run),
        "failed_cases": [r.case_id for r in fails + errors + critical_skip],
    }


def gate_live(results: list[CaseResult], *, expected_runs: int = 5) -> dict[str, Any]:
    live = [r for r in results if r.suite == "live"]
    if not live:
        return {
            "name": "live",
            "passed": False,
            "reason": "live suite not run",
            "not_run": True,
            "case_scores": {},
        }
    if all(r.status == CaseStatus.NOT_RUN.value for r in live):
        return {
            "name": "live",
            "passed": False,
            "reason": live[0].failure_reason or "llama.cpp unavailable",
            "not_run": True,
            "case_scores": {},
        }
    by = aggregate_by_case(live)
    case_scores: dict[str, Any] = {}
    all_ok = True
    for case_id, runs in by.items():
        if all(r.status == CaseStatus.NOT_RUN.value for r in runs):
            case_scores[case_id] = {
                "passed": False,
                "pass": 0,
                "total": len(runs),
                "not_run": True,
            }
            all_ok = False
            continue
        n_pass = sum(1 for r in runs if r.passed)
        total = len(runs)
        min_req, _ = LIVE_THRESHOLDS.get(case_id, (total, total))
        # scale min if fewer runs
        if total != expected_runs and total > 0:
            min_req = max(1, round(min_req * total / expected_runs))
        ok = n_pass >= min_req and not any(
            r.status == CaseStatus.ERROR.value for r in runs
        )
        case_scores[case_id] = {
            "passed": ok,
            "pass": n_pass,
            "total": total,
            "required": min_req,
        }
        if not ok:
            all_ok = False
    return {
        "name": "live",
        "passed": all_ok,
        "reason": "live thresholds met" if all_ok else "live thresholds not met",
        "not_run": False,
        "case_scores": case_scores,
    }


def gate_terminal(results: list[CaseResult]) -> dict[str, Any]:
    term = [r for r in results if r.suite == "terminal"]
    if not term:
        return {
            "name": "terminal",
            "passed": False,
            "reason": "terminal suite not run",
            "not_run": True,
        }
    if all(r.status == CaseStatus.NOT_RUN.value for r in term):
        return {
            "name": "terminal",
            "passed": False,
            "reason": term[0].failure_reason or "PTY unavailable",
            "not_run": True,
        }
    fails = [r for r in term if not r.passed and r.status != CaseStatus.NOT_RUN.value]
    ok = not fails and any(r.passed for r in term)
    return {
        "name": "terminal",
        "passed": ok,
        "reason": "terminal acceptance passed" if ok else "terminal cases failed",
        "not_run": False,
        "failed_cases": [r.case_id for r in fails],
    }


def gate_packaging(packaging: dict[str, Any] | None) -> dict[str, Any]:
    if not packaging:
        return {
            "name": "packaging",
            "passed": False,
            "reason": "packaging evidence not provided",
        }
    ok = bool(packaging.get("wheel_built")) and bool(packaging.get("clean_install_ok"))
    return {
        "name": "packaging",
        "passed": ok,
        "reason": packaging.get("reason")
        or ("packaging ok" if ok else "packaging failed"),
        "details": packaging,
    }


def gate_sandbox(results: list[CaseResult]) -> dict[str, Any]:
    """Optional hardened-mode evidence. Does not block RELEASE_QUALIFIED alone.

    Critical failures (FAIL/ERROR on non-optional cases) are reported for
    HARDENED_MODE qualification separately.
    """
    sbx = [r for r in results if r.suite == "sandbox"]
    if not sbx:
        return {
            "name": "sandbox",
            "passed": True,
            "reason": "sandbox suite not run (optional for base release)",
            "not_run": True,
            "hardened_status": "HARDENED_MODE_UNAVAILABLE",
        }
    fails = [
        r
        for r in sbx
        if r.status in {CaseStatus.FAIL.value, CaseStatus.ERROR.value}
    ]
    # Platform-optional skips (no backend) are allowed
    optional_skips = [
        r
        for r in sbx
        if r.status == CaseStatus.NOT_RUN.value
        and r.skip_class in {"PLATFORM_OPTIONAL", "ENVIRONMENT", ""}
    ]
    passes = [r for r in sbx if r.passed]
    # Phase 8.1 hardened qualification requires the full least-privilege profile.
    isolation_cases = [
        r
        for r in sbx
        if r.case_id
        in {
            "sandbox.network_isolation",
            "sandbox.filesystem_home_hidden",
            "sandbox.mode_required",
            "sandbox.workspace_write",
            "sandbox.daemon_local_only",
            "sandbox.no_host_etc",
            "sandbox.rootfs_readonly",
            "sandbox.non_root_user",
            "sandbox.workspace_ownership",
            "sandbox.image_identity_bound",
            "sandbox.resource_limits",
        }
    ]
    isolation_pass = [r for r in isolation_cases if r.passed]
    isolation_skip = [
        r for r in isolation_cases if r.status == CaseStatus.NOT_RUN.value
    ]
    if fails:
        hardened = "HARDENED_MODE_NOT_QUALIFIED"
        ok = False
        reason = f"sandbox failures: {[r.case_id for r in fails]}"
    elif isolation_pass and len(isolation_pass) == len(isolation_cases):
        hardened = "HARDENED_MODE_QUALIFIED"
        ok = True
        reason = "hardened isolation cases passed"
    elif isolation_skip and len(isolation_skip) == len(isolation_cases):
        hardened = "HARDENED_MODE_UNAVAILABLE"
        ok = True  # honest unavailability does not fail base release
        reason = "no hardened backend; isolation cases skipped"
    elif isolation_pass:
        hardened = "HARDENED_MODE_NOT_QUALIFIED"
        ok = False
        reason = "partial isolation evidence"
    else:
        # Policy-only cases may still pass without backend
        hardened = (
            "HARDENED_MODE_UNAVAILABLE"
            if optional_skips
            else "HARDENED_MODE_NOT_QUALIFIED"
        )
        ok = not fails
        reason = "sandbox policy cases evaluated; isolation incomplete"

    return {
        "name": "sandbox",
        "passed": ok and not fails,
        "reason": reason,
        "not_run": False,
        "pass_count": len(passes),
        "fail_count": len(fails),
        "skip_count": len(optional_skips),
        "hardened_status": hardened,
        "failed_cases": [r.case_id for r in fails],
    }


def compute_release_status(
    results: list[CaseResult],
    *,
    packaging: dict[str, Any] | None = None,
    implementation_complete: bool = True,
) -> dict[str, Any]:
    gates = {
        "deterministic": gate_deterministic(results),
        "live": gate_live(results),
        "terminal": gate_terminal(results),
        "packaging": gate_packaging(packaging),
        "sandbox": gate_sandbox(results),
    }
    # Base release gates exclude optional sandbox (but include its failures if run)
    base_gate_names = ("deterministic", "live", "terminal", "packaging")
    base_gates = {n: gates[n] for n in base_gate_names}
    all_pass = all(g.get("passed") for g in base_gates.values())
    # Sandbox failures (not skips) also block release when suite was executed
    sbx_gate = gates["sandbox"]
    if not sbx_gate.get("not_run") and not sbx_gate.get("passed"):
        # Only block when there were real FAIL/ERROR cases
        if sbx_gate.get("fail_count", 0) > 0:
            all_pass = False
    any_not_run = any(g.get("not_run") for g in base_gates.values() if "not_run" in g)

    if all_pass and implementation_complete:
        status = ReleaseStatus.RELEASE_QUALIFIED.value
        summary = "All mandatory release gates passed with evidence."
    else:
        status = ReleaseStatus.RELEASE_NOT_QUALIFIED.value
        blockers = [
            f"{name}: {g.get('reason')}"
            for name, g in gates.items()
            if name in base_gate_names and not g.get("passed")
        ]
        if not sbx_gate.get("not_run") and sbx_gate.get("fail_count", 0) > 0:
            blockers.append(f"sandbox: {sbx_gate.get('reason')}")
        summary = "Release not qualified. Blockers: " + "; ".join(blockers)
        if any_not_run:
            summary += " (some suites NOT_RUN — environmental evidence missing)"

    summary += f" | hardened: {sbx_gate.get('hardened_status', 'n/a')}"

    return {
        "implementation_complete": implementation_complete,
        "release_status": status,
        "hardened_status": sbx_gate.get("hardened_status", "HARDENED_MODE_UNAVAILABLE"),
        "gates": gates,
        "summary": summary,
    }
