"""Evaluation runner CLI.

Usage:
  python evals/runner.py --suite deterministic
  python evals/runner.py --suite live --runs 5
  python evals/runner.py --suite terminal
  python evals/runner.py --suite all --runs 5
  python -m evals.runner --suite deterministic
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

# Ensure cli/ and src/ are importable when run as a script.
_CLI_ROOT = Path(__file__).resolve().parents[1]
for _p in (_CLI_ROOT, _CLI_ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from evals.deterministic import run_deterministic  # noqa: E402
from evals.live import run_live  # noqa: E402
from evals.reporting import default_output_dir, write_results  # noqa: E402
from evals.sandbox import run_sandbox  # noqa: E402
from evals.schema import AggregateReport, CaseResult, ReleaseStatus  # noqa: E402
from evals.scoring import compute_release_status  # noqa: E402
from evals.terminal import run_terminal  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="xsimon evaluation runner (Phase 7–8)")
    p.add_argument(
        "--suite",
        choices=["deterministic", "live", "terminal", "sandbox", "all", "packaging"],
        default="deterministic",
    )
    p.add_argument("--base-url", default="http://localhost:8000/v1")
    p.add_argument("--model", default="")
    p.add_argument(
        "--tool-mode",
        default="native_with_fallback",
        choices=["native", "fallback", "native_with_fallback"],
    )
    p.add_argument("--runs", type=int, default=5)
    p.add_argument("--output", type=Path, default=None, help="Output directory")
    p.add_argument("--workspace-root", type=Path, default=None)
    p.add_argument("--case", default=None, help="Filter cases by substring")
    p.add_argument(
        "--fail-on-gate",
        action="store_true",
        help="Exit non-zero if release gates fail",
    )
    p.add_argument(
        "--packaging-json",
        type=Path,
        default=None,
        help="Optional packaging evidence JSON from release tests",
    )
    return p


def run_suites(
    suite: str,
    *,
    base_url: str,
    model: str,
    tool_mode: str,
    runs: int,
    case: str | None,
    packaging: dict[str, Any] | None = None,
) -> tuple[list[CaseResult], AggregateReport]:
    results: list[CaseResult] = []
    suites: list[str] = []

    if suite in {"deterministic", "all"}:
        suites.append("deterministic")
        results.extend(run_deterministic(case_filter=case))
    if suite in {"live", "all"}:
        suites.append("live")
        results.extend(
            run_live(
                base_url=base_url,
                model=model,
                tool_mode=tool_mode,
                runs=runs,
                case_filter=case,
            )
        )
    if suite in {"terminal", "all"}:
        suites.append("terminal")
        results.extend(run_terminal(case_filter=case))
    if suite in {"sandbox", "all"}:
        suites.append("sandbox")
        results.extend(run_sandbox(case_filter=case))
    if suite == "packaging":
        suites.append("packaging")

    scored = compute_release_status(
        results,
        packaging=packaging,
        implementation_complete=True,
    )
    report = AggregateReport(
        suites_run=suites,
        results=[r.to_dict() for r in results],
        gates=scored["gates"],
        release_status=scored["release_status"],
        implementation_complete=scored["implementation_complete"],
        summary=scored["summary"],
    )
    return results, report


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    packaging = None
    if args.packaging_json and args.packaging_json.is_file():
        packaging = json.loads(args.packaging_json.read_text(encoding="utf-8"))

    results, report = run_suites(
        args.suite,
        base_url=args.base_url,
        model=args.model,
        tool_mode=args.tool_mode,
        runs=args.runs,
        case=args.case,
        packaging=packaging,
    )
    out = args.output or default_output_dir()
    paths = write_results(results, report, output_dir=out)
    print(f"release_status: {report.release_status}")
    print(report.summary)
    print(f"wrote: {paths['json']}")
    print(f"wrote: {paths['markdown']}")
    for name, gate in report.gates.items():
        mark = "PASS" if gate.get("passed") else "FAIL"
        print(f"  gate[{name}]: {mark} — {gate.get('reason')}")

    if args.fail_on_gate and report.release_status != ReleaseStatus.RELEASE_QUALIFIED.value:
        return 1
    if args.suite == "deterministic":
        det = report.gates.get("deterministic") or {}
        return 0 if det.get("passed") else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
