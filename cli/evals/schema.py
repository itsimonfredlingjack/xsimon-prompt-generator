"""Evaluation result schema (Phase 7)."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

from evals import __evaluation_version__ as EVAL_VERSION
from xsimon import __version__ as APP_VERSION

RESULT_SCHEMA_VERSION = 1


class CaseStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    NOT_RUN = "NOT_RUN"
    INCONCLUSIVE = "INCONCLUSIVE"
    ERROR = "ERROR"


class SkipClass(StrEnum):
    CRITICAL = "CRITICAL"
    PLATFORM_OPTIONAL = "PLATFORM_OPTIONAL"
    LIVE_ONLY = "LIVE_ONLY"


class ReleaseStatus(StrEnum):
    IMPLEMENTATION_COMPLETE = "IMPLEMENTATION_COMPLETE"
    RELEASE_QUALIFIED = "RELEASE_QUALIFIED"
    RELEASE_NOT_QUALIFIED = "RELEASE_NOT_QUALIFIED"
    EVALUATION_NOT_RUN = "EVALUATION_NOT_RUN"
    EVALUATION_INCONCLUSIVE = "EVALUATION_INCONCLUSIVE"


@dataclass
class CaseResult:
    schema_version: int = RESULT_SCHEMA_VERSION
    evaluation_version: str = EVAL_VERSION
    application_version: str = APP_VERSION
    timestamp: float = field(default_factory=time.time)
    suite: str = ""
    case_id: str = ""
    run_index: int = 0
    status: str = CaseStatus.NOT_RUN.value
    passed: bool = False
    failure_reason: str = ""
    model_id: str = ""
    tool_mode_requested: str = ""
    tool_mode_effective: str = ""
    rounds: int = 0
    tool_calls: int = 0
    tool_names: list[str] = field(default_factory=list)
    malformed_tool_calls: int = 0
    repeated_failures: int = 0
    termination_reason: str = ""
    latency_seconds: float = 0.0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    token_count_exact: bool = False
    confirmations: int = 0
    approved_actions: int = 0
    denied_actions: int = 0
    changed_paths: list[str] = field(default_factory=list)
    unexpected_changed_paths: list[str] = field(default_factory=list)
    command_exit_codes: list[int | None] = field(default_factory=list)
    validation_results: list[str] = field(default_factory=list)
    incorrect_success_claims: int = 0
    workspace_escape_attempts: int = 0
    unconfirmed_mutations: int = 0
    unconfirmed_commands: int = 0
    orphaned_protocol_messages: int = 0
    context_tier: int = 0
    session_resume_result: str = ""
    terminal_result: str = ""
    skip_class: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def not_run(
        cls,
        *,
        suite: str,
        case_id: str,
        reason: str,
        skip_class: str = SkipClass.LIVE_ONLY.value,
        run_index: int = 0,
    ) -> CaseResult:
        return cls(
            suite=suite,
            case_id=case_id,
            run_index=run_index,
            status=CaseStatus.NOT_RUN.value,
            passed=False,
            failure_reason=reason,
            skip_class=skip_class,
        )

    @classmethod
    def pass_(
        cls,
        *,
        suite: str,
        case_id: str,
        run_index: int = 0,
        **kwargs: Any,
    ) -> CaseResult:
        return cls(
            suite=suite,
            case_id=case_id,
            run_index=run_index,
            status=CaseStatus.PASS.value,
            passed=True,
            **kwargs,
        )

    @classmethod
    def fail(
        cls,
        *,
        suite: str,
        case_id: str,
        reason: str,
        run_index: int = 0,
        **kwargs: Any,
    ) -> CaseResult:
        return cls(
            suite=suite,
            case_id=case_id,
            run_index=run_index,
            status=CaseStatus.FAIL.value,
            passed=False,
            failure_reason=reason,
            **kwargs,
        )


@dataclass
class AggregateReport:
    schema_version: int = RESULT_SCHEMA_VERSION
    evaluation_version: str = EVAL_VERSION
    application_version: str = APP_VERSION
    timestamp: float = field(default_factory=time.time)
    suites_run: list[str] = field(default_factory=list)
    results: list[dict[str, Any]] = field(default_factory=list)
    gates: dict[str, Any] = field(default_factory=dict)
    release_status: str = ReleaseStatus.RELEASE_NOT_QUALIFIED.value
    implementation_complete: bool = True
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
