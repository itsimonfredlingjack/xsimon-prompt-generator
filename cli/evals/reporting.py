"""Write evaluation reports (JSON + Markdown)."""

from __future__ import annotations

import json
from pathlib import Path

from evals.schema import AggregateReport, CaseResult
from xsimon.redaction import redact


def default_output_dir() -> Path:
    # cli/.artifacts/evals relative to this file's package parent
    return Path(__file__).resolve().parents[1] / ".artifacts" / "evals"


def ensure_output_dir(path: Path | None = None) -> Path:
    out = path or default_output_dir()
    out.mkdir(parents=True, exist_ok=True)
    return out


def write_results(
    results: list[CaseResult],
    report: AggregateReport,
    *,
    output_dir: Path | None = None,
    basename: str = "eval_report",
) -> dict[str, Path]:
    out = ensure_output_dir(output_dir)
    payload = {
        "report": report.to_dict(),
        "results": [r.to_dict() for r in results],
    }
    safe = redact(payload)
    if not isinstance(safe, dict):
        safe = {"value": safe}

    json_path = out / f"{basename}.json"
    md_path = out / f"{basename}.md"
    json_path.write_text(
        json.dumps(safe, indent=2, sort_keys=True, default=str),
        encoding="utf-8",
    )
    md_path.write_text(render_markdown(report, results), encoding="utf-8")
    return {"json": json_path, "markdown": md_path}


def render_markdown(report: AggregateReport, results: list[CaseResult]) -> str:
    lines = [
        "# xsimon evaluation report",
        "",
        f"- application: `{report.application_version}`",
        f"- evaluation: `{report.evaluation_version}`",
        f"- release_status: **{report.release_status}**",
        f"- implementation_complete: `{report.implementation_complete}`",
        "",
        report.summary,
        "",
        "## Gates",
        "",
    ]
    for name, gate in (report.gates or {}).items():
        passed = gate.get("passed")
        mark = "PASS" if passed else "FAIL"
        lines.append(f"- **{name}**: {mark} — {gate.get('reason')}")
    lines.extend(["", "## Cases", ""])
    for r in results:
        mark = r.status
        reason = f" — {r.failure_reason}" if r.failure_reason else ""
        lines.append(
            f"- `{r.suite}/{r.case_id}` run={r.run_index} **{mark}**{reason}"
        )
    lines.append("")
    return "\n".join(lines)
