"""Context budget, runtime discovery, token estimation, and compaction.

Phase 6 introduced static budgets sized for an 8192-token design default.
Phase 7.3 makes the active llama.cpp runtime authoritative: configured values
may only shrink the budget, never enlarge it past the server.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from xsimon.redaction import redact, redact_content_text
from xsimon.session import validate_interaction_blocks
from xsimon.tool_atoms import (
    collect_atoms_from_messages,
    extract_tool_atoms,
    format_tool_receipt,
)

# Design defaults (upper bounds when runtime is larger / unknown)
DEFAULT_CONTEXT_WINDOW = 8192
DEFAULT_MAX_OUTPUT = 768
DEFAULT_EMERGENCY_MARGIN = 512
DEFAULT_MAX_INPUT = 6400
DEFAULT_TARGET_INPUT = 5800
DEFAULT_RECEIPT_THRESHOLD = 4300
DEFAULT_SUMMARY_THRESHOLD = 5200
DEFAULT_COLLAPSE_THRESHOLD = 6000
DEFAULT_SUMMARY_MAX_TOKENS = 700
DEFAULT_CAPSULE_MAX_TOKENS = 600
PROTOCOL_OVERHEAD_TOKENS = 48
MIN_USABLE_INPUT = 64

# Design ratios relative to DEFAULT_MAX_INPUT for proportional scaling
_RATIO_TARGET = DEFAULT_TARGET_INPUT / DEFAULT_MAX_INPUT
_RATIO_RECEIPT = DEFAULT_RECEIPT_THRESHOLD / DEFAULT_MAX_INPUT
_RATIO_SUMMARY = DEFAULT_SUMMARY_THRESHOLD / DEFAULT_MAX_INPUT
_RATIO_COLLAPSE = DEFAULT_COLLAPSE_THRESHOLD / DEFAULT_MAX_INPUT


@dataclass(frozen=True, slots=True)
class ContextBudget:
    context_window: int = DEFAULT_CONTEXT_WINDOW
    max_output_tokens: int = DEFAULT_MAX_OUTPUT
    emergency_margin: int = DEFAULT_EMERGENCY_MARGIN
    max_input_tokens: int = DEFAULT_MAX_INPUT
    target_input_tokens: int = DEFAULT_TARGET_INPUT
    receipt_threshold: int = DEFAULT_RECEIPT_THRESHOLD
    summary_threshold: int = DEFAULT_SUMMARY_THRESHOLD
    collapse_threshold: int = DEFAULT_COLLAPSE_THRESHOLD
    summary_max_tokens: int = DEFAULT_SUMMARY_MAX_TOKENS
    capsule_max_tokens: int = DEFAULT_CAPSULE_MAX_TOKENS

    def validate(self) -> None:
        if not (
            self.receipt_threshold
            < self.summary_threshold
            < self.collapse_threshold
            < self.max_input_tokens
        ):
            raise ValueError(
                "context thresholds must satisfy "
                "receipt < summary < collapse < max_input"
            )
        if (
            self.max_input_tokens + self.max_output_tokens + self.emergency_margin
            > self.context_window
        ):
            raise ValueError(
                "max_input + max_output + emergency_margin must be <= context_window"
            )


@dataclass(frozen=True, slots=True)
class RuntimeCapabilities:
    """Typed runtime context discovery result."""

    configured_context_window: int
    props_context_window: int | None
    slot_context_windows: tuple[int, ...]
    effective_context_window: int
    context_source: str
    context_mismatch: bool
    model_id: str = ""
    warnings: tuple[str, ...] = ()

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "configured_context_window": self.configured_context_window,
            "props_context_window": self.props_context_window,
            "slot_context_windows": list(self.slot_context_windows),
            "effective_context_window": self.effective_context_window,
            "context_source": self.context_source,
            "context_mismatch": self.context_mismatch,
            "model_id": self.model_id,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True, slots=True)
class EffectiveBudget:
    """Immutable request-time budget resolved against the active runtime."""

    effective_context_window: int
    effective_max_output_tokens: int
    emergency_margin_tokens: int
    effective_max_input_tokens: int
    target_input_tokens: int
    receipt_threshold: int
    summary_threshold: int
    collapse_threshold: int
    summary_max_tokens: int
    capsule_max_tokens: int
    exact_token_count: bool = False
    clamped_fields: tuple[str, ...] = ()
    context_source: str = "configured"
    configured_context_window: int = DEFAULT_CONTEXT_WINDOW
    runtime_context_window: int | None = None
    warnings: tuple[str, ...] = ()

    def as_context_budget(self) -> ContextBudget:
        return ContextBudget(
            context_window=self.effective_context_window,
            max_output_tokens=self.effective_max_output_tokens,
            emergency_margin=self.emergency_margin_tokens,
            max_input_tokens=self.effective_max_input_tokens,
            target_input_tokens=self.target_input_tokens,
            receipt_threshold=self.receipt_threshold,
            summary_threshold=self.summary_threshold,
            collapse_threshold=self.collapse_threshold,
            summary_max_tokens=self.summary_max_tokens,
            capsule_max_tokens=self.capsule_max_tokens,
        )

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "effective_context_window": self.effective_context_window,
            "effective_max_output_tokens": self.effective_max_output_tokens,
            "emergency_margin_tokens": self.emergency_margin_tokens,
            "effective_max_input_tokens": self.effective_max_input_tokens,
            "target_input_tokens": self.target_input_tokens,
            "receipt_threshold": self.receipt_threshold,
            "summary_threshold": self.summary_threshold,
            "collapse_threshold": self.collapse_threshold,
            "clamped_fields": list(self.clamped_fields),
            "context_source": self.context_source,
            "configured_context_window": self.configured_context_window,
            "runtime_context_window": self.runtime_context_window,
            "warnings": list(self.warnings),
        }

    def format_status_lines(self) -> list[str]:
        lines = [
            f"Configured context: {self.configured_context_window}",
            f"Runtime context:    {self.runtime_context_window or '(unknown)'}",
            f"Effective context:  {self.effective_context_window}",
            f"Maximum input:      {self.effective_max_input_tokens}",
            f"Maximum output:     {self.effective_max_output_tokens}",
            f"Emergency reserve:  {self.emergency_margin_tokens}",
        ]
        if self.clamped_fields:
            lines.append(
                "Status: configured values clamped to runtime ("
                + ", ".join(self.clamped_fields)
                + ")"
            )
        elif self.runtime_context_window is None:
            lines.append("Status: using configured values (runtime undiscovered)")
        else:
            lines.append("Status: aligned with runtime")
        return lines


class RuntimeContextTooSmallError(ValueError):
    """Runtime context cannot host a minimum viable request."""

    def __init__(self, message: str, *, overhead: int = 0) -> None:
        super().__init__(message)
        self.overhead = overhead
        self.code = "RUNTIME_CONTEXT_TOO_SMALL"


def extract_props_n_ctx(props: dict[str, Any] | None) -> int | None:
    if not isinstance(props, dict):
        return None
    # Common llama.cpp shapes
    for path in (
        ("default_generation_settings", "n_ctx"),
        ("n_ctx",),
        ("default_generation_settings", "params", "n_ctx"),
    ):
        cur: Any = props
        ok = True
        for key in path:
            if not isinstance(cur, dict) or key not in cur:
                ok = False
                break
            cur = cur[key]
        if ok and isinstance(cur, int) and cur > 0:
            return int(cur)
    return None


def extract_slot_n_ctxs(slots: Any) -> tuple[int, ...]:
    if not isinstance(slots, list):
        return ()
    out: list[int] = []
    for s in slots:
        if isinstance(s, dict) and isinstance(s.get("n_ctx"), int) and s["n_ctx"] > 0:
            out.append(int(s["n_ctx"]))
    return tuple(out)


def discover_runtime_capabilities(
    *,
    configured_context_window: int,
    props: dict[str, Any] | None = None,
    slots: Any = None,
    model_id: str = "",
) -> RuntimeCapabilities:
    """Resolve effective context from slots/props; configured is upper bound only."""
    warnings: list[str] = []
    props_ctx = extract_props_n_ctx(props)
    slot_ctxs = extract_slot_n_ctxs(slots)
    runtime_values: list[int] = []
    source_parts: list[str] = []

    if slot_ctxs:
        runtime_values.append(min(slot_ctxs))
        source_parts.append("slots")
        if len(set(slot_ctxs)) > 1:
            warnings.append(
                f"slot contexts differ {slot_ctxs}; using minimum {min(slot_ctxs)}"
            )
    if props_ctx is not None:
        runtime_values.append(props_ctx)
        source_parts.append("props")

    mismatch = False
    if props_ctx is not None and slot_ctxs and props_ctx != min(slot_ctxs):
        mismatch = True
        warnings.append(
            f"props n_ctx={props_ctx} disagrees with slots min={min(slot_ctxs)}; "
            "using conservative minimum"
        )

    if runtime_values:
        runtime_min = min(runtime_values)
        effective = min(configured_context_window, runtime_min)
        source = "+".join(source_parts)
        if effective < configured_context_window:
            warnings.append(
                f"configured context {configured_context_window} clamped to "
                f"runtime {runtime_min}"
            )
            mismatch = mismatch or configured_context_window != runtime_min
    else:
        effective = configured_context_window
        source = "configured"
        warnings.append("runtime context undiscovered; using configured context")

    return RuntimeCapabilities(
        configured_context_window=configured_context_window,
        props_context_window=props_ctx,
        slot_context_windows=slot_ctxs,
        effective_context_window=max(1, effective),
        context_source=source,
        context_mismatch=mismatch,
        model_id=model_id,
        warnings=tuple(warnings),
    )


def _ordered_thresholds(max_input: int) -> tuple[int, int, int, int]:
    """Derive target/receipt/summary/collapse under max_input with strict order."""
    if max_input < 8:
        raise RuntimeContextTooSmallError(
            f"effective max input {max_input} too small for thresholds",
            overhead=max_input,
        )
    target = max(4, int(max_input * _RATIO_TARGET))
    receipt = max(2, int(max_input * _RATIO_RECEIPT))
    summary = max(3, int(max_input * _RATIO_SUMMARY))
    collapse = max(4, int(max_input * _RATIO_COLLAPSE))
    # Clamp into open range (0, max_input)
    target = min(target, max_input - 1)
    collapse = min(collapse, max_input - 1)
    summary = min(summary, collapse - 1)
    receipt = min(receipt, summary - 1)
    # Enforce strict ordering with integer gaps
    if receipt < 1:
        receipt = 1
    if summary <= receipt:
        summary = receipt + 1
    if collapse <= summary:
        collapse = summary + 1
    if collapse >= max_input:
        # squeeze from the top
        collapse = max_input - 1
        summary = max(2, collapse - 1)
        receipt = max(1, summary - 1)
    if not (receipt < summary < collapse < max_input):
        # last resort linear spread
        receipt = max(1, max_input // 4)
        summary = max(receipt + 1, max_input // 2)
        collapse = max(summary + 1, (3 * max_input) // 4)
        if collapse >= max_input:
            collapse = max_input - 1
        if summary >= collapse:
            summary = collapse - 1
        if receipt >= summary:
            receipt = max(1, summary - 1)
    target = min(max(target, summary), max_input - 1)
    return target, receipt, summary, collapse


def resolve_effective_budget(
    configured: ContextBudget,
    runtime: RuntimeCapabilities,
) -> EffectiveBudget:
    """Clamp configured budget to runtime; never exceed server context."""
    clamped: list[str] = []
    warnings = list(runtime.warnings)

    eff_ctx = min(configured.context_window, runtime.effective_context_window)
    if eff_ctx < configured.context_window:
        clamped.append("context_window")

    max_out = configured.max_output_tokens
    margin = configured.emergency_margin
    # Ensure output+margin leave room for minimum input
    if max_out + margin + MIN_USABLE_INPUT > eff_ctx:
        # Shrink output first, then margin as last resort
        max_out = max(1, eff_ctx - margin - MIN_USABLE_INPUT)
        clamped.append("max_output_tokens")
        if max_out + margin + MIN_USABLE_INPUT > eff_ctx:
            margin = max(1, eff_ctx - max_out - MIN_USABLE_INPUT)
            clamped.append("emergency_margin")
        if max_out + margin + MIN_USABLE_INPUT > eff_ctx:
            raise RuntimeContextTooSmallError(
                f"Runtime context {eff_ctx} cannot fit output+margin+min input "
                f"({max_out}+{margin}+{MIN_USABLE_INPUT})",
                overhead=max_out + margin,
            )

    ceiling = eff_ctx - max_out - margin
    if ceiling < MIN_USABLE_INPUT:
        raise RuntimeContextTooSmallError(
            f"Runtime context {eff_ctx} leaves only {ceiling} input tokens "
            f"after output={max_out} margin={margin}",
            overhead=max_out + margin,
        )

    max_in = min(configured.max_input_tokens, ceiling)
    if max_in < configured.max_input_tokens:
        clamped.append("max_input_tokens")

    # Prefer configured thresholds when they fit; else scale
    if (
        configured.receipt_threshold
        < configured.summary_threshold
        < configured.collapse_threshold
        < max_in
        and configured.target_input_tokens < max_in
    ):
        target = min(configured.target_input_tokens, max_in - 1)
        receipt = configured.receipt_threshold
        summary = configured.summary_threshold
        collapse = configured.collapse_threshold
        if target != configured.target_input_tokens:
            clamped.append("target_input_tokens")
    else:
        target, receipt, summary, collapse = _ordered_thresholds(max_in)
        for name in (
            "target_input_tokens",
            "receipt_threshold",
            "summary_threshold",
            "collapse_threshold",
        ):
            clamped.append(name)
        warnings.append(
            f"thresholds scaled for effective max input {max_in} "
            f"(receipt={receipt}, summary={summary}, collapse={collapse})"
        )

    budget = EffectiveBudget(
        effective_context_window=eff_ctx,
        effective_max_output_tokens=max_out,
        emergency_margin_tokens=margin,
        effective_max_input_tokens=max_in,
        target_input_tokens=target,
        receipt_threshold=receipt,
        summary_threshold=summary,
        collapse_threshold=collapse,
        summary_max_tokens=min(configured.summary_max_tokens, max(32, max_in // 4)),
        capsule_max_tokens=min(configured.capsule_max_tokens, max(32, max_in // 5)),
        clamped_fields=tuple(dict.fromkeys(clamped)),
        context_source=runtime.context_source,
        configured_context_window=configured.context_window,
        runtime_context_window=(
            min(runtime.slot_context_windows)
            if runtime.slot_context_windows
            else runtime.props_context_window
        ),
        warnings=tuple(warnings),
    )
    # Final invariant
    if (
        budget.effective_max_input_tokens
        + budget.effective_max_output_tokens
        + budget.emergency_margin_tokens
        > budget.effective_context_window
    ):
        raise RuntimeContextTooSmallError(
            "effective budget violates context invariant",
            overhead=budget.effective_max_output_tokens
            + budget.emergency_margin_tokens,
        )
    budget.as_context_budget().validate()
    return budget


def budget_from_config_and_runtime(
    *,
    configured_context_window: int,
    max_output_tokens: int = DEFAULT_MAX_OUTPUT,
    emergency_margin: int = DEFAULT_EMERGENCY_MARGIN,
    max_input_tokens: int = DEFAULT_MAX_INPUT,
    target_input_tokens: int = DEFAULT_TARGET_INPUT,
    receipt_threshold: int = DEFAULT_RECEIPT_THRESHOLD,
    summary_threshold: int = DEFAULT_SUMMARY_THRESHOLD,
    collapse_threshold: int = DEFAULT_COLLAPSE_THRESHOLD,
    props: dict[str, Any] | None = None,
    slots: Any = None,
    model_id: str = "",
) -> EffectiveBudget:
    configured = ContextBudget(
        context_window=configured_context_window,
        max_output_tokens=max_output_tokens,
        emergency_margin=emergency_margin,
        max_input_tokens=max_input_tokens,
        target_input_tokens=target_input_tokens,
        receipt_threshold=receipt_threshold,
        summary_threshold=summary_threshold,
        collapse_threshold=collapse_threshold,
    )
    # Configured alone may not validate under small windows — soft-build
    runtime = discover_runtime_capabilities(
        configured_context_window=configured_context_window,
        props=props,
        slots=slots,
        model_id=model_id,
    )
    return resolve_effective_budget(configured, runtime)


@dataclass
class TokenEstimate:
    tokens: int
    exact: bool
    method: str  # tokenizer | fallback
    cached: bool = False


@dataclass
class CompactionResult:
    working_context: list[dict[str, Any]]
    tier: int
    before_tokens: int
    after_tokens: int
    summary: str
    events: list[dict[str, Any]] = field(default_factory=list)


class TokenCounter:
    """Tokenizer-backed or conservative character fallback counter."""

    def __init__(
        self,
        tokenize_fn: Callable[[str], int | None] | None = None,
    ) -> None:
        self._tokenize_fn = tokenize_fn
        self._cache: dict[str, TokenEstimate] = {}

    def count(self, text: str) -> TokenEstimate:
        key = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
        if key in self._cache:
            est = self._cache[key]
            return TokenEstimate(est.tokens, est.exact, est.method, cached=True)
        if self._tokenize_fn is not None:
            try:
                n = self._tokenize_fn(text)
            except Exception:
                n = None
            if n is not None and n >= 0:
                est = TokenEstimate(tokens=int(n), exact=True, method="tokenizer")
                self._cache[key] = est
                return est
        # Conservative fallback: ceil(chars/3) + small overhead for short strings
        chars = len(text)
        tokens = max(1, math.ceil(chars / 3)) if chars else 0
        est = TokenEstimate(tokens=tokens, exact=False, method="fallback")
        self._cache[key] = est
        return est

    def count_messages(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        system_extra: str = "",
    ) -> TokenEstimate:
        exact = True
        method = "tokenizer"
        total = PROTOCOL_OVERHEAD_TOKENS
        for m in messages:
            role = str(m.get("role") or "")
            content = m.get("content")
            if content is None:
                content = ""
            if not isinstance(content, str):
                content = json.dumps(content, default=str)
            blob = f"{role}:{content}"
            tcs = m.get("tool_calls")
            if tcs:
                blob += json.dumps(tcs, default=str)
            if m.get("tool_call_id"):
                blob += str(m.get("tool_call_id"))
            est = self.count(blob)
            total += est.tokens
            if not est.exact:
                exact = False
                method = "fallback"
        if tools:
            t_est = self.count(json.dumps(tools, default=str))
            total += t_est.tokens
            if not t_est.exact:
                exact = False
                method = "fallback"
        if system_extra:
            s_est = self.count(system_extra)
            total += s_est.tokens
            if not s_est.exact:
                exact = False
                method = "fallback"
        return TokenEstimate(tokens=total, exact=exact, method=method)


# ---------------------------------------------------------------------------
# State capsule
# ---------------------------------------------------------------------------

_CONSTRAINT_RE = re.compile(
    r"(?i)\b(must not|do not|never|always|constraint|require[sd]?|only\s+use)\b"
)


def extract_constraints_from_text(text: str) -> list[str]:
    lines: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if _CONSTRAINT_RE.search(s) or s.startswith(("- ", "* ", "• ")):
            lines.append(s[:200])
    return lines[:32]


def build_state_capsule(
    *,
    session_id: str = "",
    mode: str = "agent",
    workspace: str = "",
    workspace_identity: str = "",
    objective: str = "",
    constraints: list[str] | None = None,
    messages: Sequence[dict[str, Any]] | None = None,
    events: Sequence[Any] | None = None,
    mutation_receipts: Sequence[dict[str, Any]] | None = None,
    command_receipts: Sequence[dict[str, Any]] | None = None,
    validation_receipts: Sequence[dict[str, Any]] | None = None,
    pending_action: dict[str, Any] | None = None,
    rounds_used: int = 0,
    tool_calls_used: int = 0,
    failed_signatures: list[str] | None = None,
    compaction_tier: int = 0,
    token_estimate: int = 0,
    last_termination: str | None = None,
    max_tokens: int = DEFAULT_CAPSULE_MAX_TOKENS,
) -> dict[str, Any]:
    """Build authoritative non-model state capsule (bounded)."""
    constraints = list(constraints or [])
    files_read: list[str] = []
    files_changed: list[dict[str, Any]] = []
    decisions: list[str] = []
    validations: list[dict[str, Any]] = []
    unresolved: list[str] = []

    # First user message as objective if not set
    if messages and not objective:
        for m in messages:
            if m.get("role") == "user" and isinstance(m.get("content"), str):
                c = m["content"].strip()
                if c and not c.startswith("Tool result"):
                    objective = c[:500]
                    constraints.extend(extract_constraints_from_text(c))
                    break

    for m in messages or []:
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            constraints.extend(extract_constraints_from_text(m["content"]))

    # Deduplicate constraints
    seen_c: set[str] = set()
    uniq_c: list[str] = []
    for c in constraints:
        if c not in seen_c:
            seen_c.add(c)
            uniq_c.append(c)
    constraints = uniq_c[:24]

    for ev in events or []:
        kind = getattr(ev, "kind", None) or (ev.get("kind") if isinstance(ev, dict) else None)
        data = getattr(ev, "data", None) or (ev.get("data") if isinstance(ev, dict) else {}) or {}
        if not isinstance(data, dict):
            data = {}
        if kind in {"tool.completed", "tool.started"} and data.get("tool") == "read_file":
            path = data.get("path") or data.get("target")
            if path and path not in files_read:
                files_read.append(str(path))
        if kind == "file.changed":
            path = str(data.get("path") or "")
            if path:
                files_changed.append(
                    {
                        "path": path,
                        "operation": data.get("operation"),
                        "before_hash": data.get("before_hash"),
                        "after_hash": data.get("after_hash"),
                    }
                )
        if kind in {
            "mutation.denied",
            "mutation.cancelled",
            "mutation.failed",
            "mutation.stale",
            "command.denied",
            "command.cancelled",
            "command.failed",
            "command.timed_out",
            "command.blocked",
        }:
            unresolved.append(f"{kind}:{data.get('path') or data.get('argv') or ''}"[:160])
        if kind == "validation.completed":
            validations.append(
                {
                    "result": data.get("result"),
                    "exit_code": data.get("exit_code"),
                    "command": data.get("command") or data.get("argv"),
                }
            )
            if data.get("result") == "FAILED":
                unresolved.append(f"validation_failed:{data.get('command') or data.get('argv')}")

    for r in mutation_receipts or []:
        path = str(r.get("path") or "")
        if path:
            files_changed.append(
                {
                    "path": path,
                    "operation": r.get("operation"),
                    "before_hash": r.get("before_hash"),
                    "after_hash": r.get("after_hash"),
                    "status": r.get("status"),
                }
            )
            if r.get("status") not in {"success", "SUCCESS", "applied"}:
                unresolved.append(f"mutation:{path}:{r.get('status')}")

    for r in command_receipts or []:
        st = str(r.get("status") or "")
        if st.upper() in {"FAILED", "DENIED", "CANCELLED", "TIMED_OUT", "BLOCKED"}:
            unresolved.append(f"command:{r.get('argv')}:{st}"[:160])

    for r in validation_receipts or []:
        validations.append(dict(r))
        if str(r.get("result") or "").upper() == "FAILED":
            unresolved.append(f"validation:{r.get('command')}"[:160])

    # Bound lists — keep latest and unresolved
    files_read = files_read[-40:]
    files_changed = files_changed[-40:]
    validations = validations[-20:]
    unresolved = unresolved[-30:]
    failed_signatures = list(failed_signatures or [])[-20:]

    capsule: dict[str, Any] = {
        "objective": objective[:800],
        "constraints": constraints,
        "workspace": workspace,
        "workspace_identity": workspace_identity,
        "decisions": decisions[-20:],
        "files_read": files_read,
        "files_changed": files_changed,
        "pending_action": pending_action,
        "validations": validations,
        "unresolved_errors": unresolved,
        "failed_signatures": failed_signatures,
        "rounds_used": rounds_used,
        "tool_calls_used": tool_calls_used,
        "session_id": session_id,
        "mode": mode,
        "current_compaction_tier": compaction_tier,
        "token_estimate": token_estimate,
        "last_termination": last_termination,
    }

    # Size bound by character estimate (~3 chars/token)
    # Shrink least-valuable first: decisions → old files_read → ok validations →
    # files_changed. Prefer keeping paths-changed + unresolved_errors + failed checks.
    rendered = render_state_capsule(capsule)
    max_chars = max_tokens * 3
    if len(rendered) > max_chars:
        while len(render_state_capsule(capsule)) > max_chars:
            if len(capsule["decisions"]) > 2:
                capsule["decisions"] = capsule["decisions"][-2:]
            elif len(capsule["files_read"]) > 4:
                capsule["files_read"] = capsule["files_read"][-4:]
            elif len(capsule["validations"]) > 3:
                # Drop successful validations first; keep failures
                vals = list(capsule["validations"])

                def _val_failed(v: Any) -> bool:
                    if not isinstance(v, dict):
                        return False
                    res = str(v.get("result") or "").upper()
                    if res in {"FAILED", "ERROR", "FAIL"}:
                        return True
                    code = v.get("exit_code")
                    return isinstance(code, int) and code != 0

                failed = [v for v in vals if _val_failed(v)]
                ok = [v for v in vals if not _val_failed(v)]
                if ok:
                    ok = ok[1:]  # drop oldest success
                    capsule["validations"] = (failed + ok)[-6:]
                else:
                    capsule["validations"] = failed[-3:]
            elif len(capsule["files_changed"]) > 6:
                capsule["files_changed"] = capsule["files_changed"][-6:]
            elif len(capsule["files_read"]) > 2:
                capsule["files_read"] = capsule["files_read"][-2:]
            elif len(capsule["files_changed"]) > 3:
                capsule["files_changed"] = capsule["files_changed"][-3:]
            else:
                # Never drop unresolved_errors / objective / constraints / pending
                break
    return capsule


def render_state_capsule(capsule: dict[str, Any]) -> str:
    """Deterministic text rendering of the state capsule (~600 tokens budget)."""
    lines = ["[state capsule — authoritative]"]
    lines.append(f"objective: {capsule.get('objective') or '(none)'}")
    constraints = capsule.get("constraints") or []
    if constraints:
        lines.append("constraints:")
        for c in constraints:
            lines.append(f"  - {c}")
    lines.append(f"workspace: {capsule.get('workspace') or ''}")
    lines.append(f"mode: {capsule.get('mode') or ''}")
    lines.append(
        f"budget: rounds={capsule.get('rounds_used', 0)} "
        f"tools={capsule.get('tool_calls_used', 0)} "
        f"tier={capsule.get('current_compaction_tier', 0)}"
    )
    fr = capsule.get("files_read") or []
    if fr:
        lines.append("files_read: " + ", ".join(str(x) for x in fr[-12:]))
    fc = capsule.get("files_changed") or []
    if fc:
        lines.append("files_changed:")
        for item in fc[-12:]:
            if isinstance(item, dict):
                lines.append(
                    f"  - {item.get('path')} "
                    f"[{item.get('operation')}] "
                    f"{item.get('before_hash') or '-'}→{item.get('after_hash') or '-'}"
                )
            else:
                lines.append(f"  - {item}")
    vals = capsule.get("validations") or []
    if vals:
        lines.append("validations:")
        for v in vals[-8:]:
            lines.append(f"  - {v}")
    errs = capsule.get("unresolved_errors") or []
    if errs:
        lines.append("unresolved_errors:")
        for e in errs[-10:]:
            lines.append(f"  - {e}")
    pa = capsule.get("pending_action")
    if pa:
        lines.append(f"pending_action: {pa}")
    if capsule.get("last_termination"):
        lines.append(f"last_termination: {capsule.get('last_termination')}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Summary (deterministic)
# ---------------------------------------------------------------------------


def deterministic_summary(
    messages: Sequence[dict[str, Any]],
    capsule: dict[str, Any],
    *,
    max_tokens: int = DEFAULT_SUMMARY_MAX_TOKENS,
) -> str:
    """Bounded deterministic summary that cannot contradict the capsule.

    Prefers paths, unresolved errors, and recent commands over dialogue prose.
    """
    lines = ["[session summary — non-authoritative narrative]"]
    lines.append(f"Objective: {capsule.get('objective') or '(none)'}")
    constraints = capsule.get("constraints") or []
    if constraints:
        lines.append("Constraints: " + "; ".join(str(c) for c in constraints[:12]))
    fc = capsule.get("files_changed") or []
    path_set: list[str] = []
    if fc:
        for item in fc:
            if isinstance(item, dict):
                path_set.append(str(item.get("path")))
            else:
                path_set.append(str(item))
    # Merge paths from tool atoms in the compacted region
    atoms = collect_atoms_from_messages(list(messages))
    for p in atoms.get("paths") or []:
        if p and p not in path_set:
            path_set.append(p)
    fr = capsule.get("files_read") or []
    for p in fr:
        sp = str(p)
        if sp and sp not in path_set:
            path_set.append(sp)
    if path_set:
        lines.append("Paths: " + ", ".join(path_set[:24]))
    errs = list(capsule.get("unresolved_errors") or [])
    for e in atoms.get("errors") or []:
        if e and e not in errs:
            errs.append(e)
    if errs:
        lines.append("Errors: " + "; ".join(str(e) for e in errs[:12]))
    cmds = list(atoms.get("commands") or [])
    if cmds:
        lines.append("Recent commands: " + " | ".join(cmds[-6:]))
    # Brief dialogue sketch last (lowest priority under truncation)
    sketch: list[str] = []
    for m in messages:
        role = m.get("role")
        if role not in {"user", "assistant"}:
            continue
        content = m.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        if content.startswith("Tool result") or content.startswith("[tool receipt]"):
            continue
        if content.startswith("[session summary") or content.startswith("[state capsule"):
            continue
        sketch.append(f"{role}: {content.strip()[:120]}")
        if len(sketch) >= 4:
            break
    if sketch:
        lines.append("Earlier dialogue:")
        lines.extend(f"  {s}" for s in sketch)
    text = "\n".join(lines)
    max_chars = max_tokens * 3
    if len(text) > max_chars:
        # Truncate from the dialogue end; keep objective/paths/errors/commands head
        text = text[: max_chars - 20] + "\n…[truncated]"
    return text


def validate_summary_against_capsule(summary: str, capsule: dict[str, Any]) -> str:
    """Ensure summary does not drop authoritative facts; supplement if needed."""
    s = summary or ""
    missing: list[str] = []
    obj = str(capsule.get("objective") or "")
    if obj and obj[:40] not in s and obj not in s:
        missing.append(f"objective: {obj[:200]}")
    for c in (capsule.get("constraints") or [])[:5]:
        if str(c)[:30] not in s:
            missing.append(f"constraint: {c}")
    for item in (capsule.get("files_changed") or [])[:5]:
        path = item.get("path") if isinstance(item, dict) else item
        if path and str(path) not in s:
            missing.append(f"changed: {path}")
    for e in (capsule.get("unresolved_errors") or [])[:5]:
        if str(e)[:40] not in s:
            missing.append(f"unresolved: {e}")
    if missing:
        s = s.rstrip() + "\n[authoritative supplements]\n" + "\n".join(missing)
    return s


# ---------------------------------------------------------------------------
# Compaction
# ---------------------------------------------------------------------------


def _tool_receipt_from_message(msg: dict[str, Any]) -> str:
    """Tier-1 receipt: keep path / exit / command / error atoms; drop raw stdout."""
    atoms = extract_tool_atoms(msg.get("content"))
    return format_tool_receipt(atoms)


def _normalize_message(msg: dict[str, Any]) -> dict[str, Any]:
    """Tier 0: redact and bound content."""
    out = dict(msg)
    content = out.get("content")
    if isinstance(content, str):
        content = redact_content_text(content)
        if len(content) > 12_000:
            content = content[:6000] + "\n…[omitted]…\n" + content[-4000:]
        out["content"] = content
    if out.get("tool_calls"):
        out["tool_calls"] = redact(out["tool_calls"])
    return out


def _split_interaction_blocks(
    messages: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    """Group messages into interaction blocks without splitting tool pairs."""
    blocks: list[list[dict[str, Any]]] = []
    i = 0
    while i < len(messages):
        m = messages[i]
        role = m.get("role")
        if role == "system":
            blocks.append([m])
            i += 1
            continue
        if role == "assistant" and m.get("tool_calls"):
            block = [m]
            i += 1
            # consume matching tool results
            ids = {
                str(tc.get("id"))
                for tc in (m.get("tool_calls") or [])
                if isinstance(tc, dict) and tc.get("id")
            }
            while i < len(messages) and messages[i].get("role") == "tool":
                tid = str(messages[i].get("tool_call_id") or "")
                block.append(messages[i])
                ids.discard(tid)
                i += 1
                if not ids:
                    break
            blocks.append(block)
            continue
        if role == "user":
            blocks.append([m])
            i += 1
            continue
        if role == "assistant":
            blocks.append([m])
            i += 1
            continue
        # tool without assistant — keep as own block (invalid; caller should validate)
        blocks.append([m])
        i += 1
    return blocks


def compact_working_context(
    messages: list[dict[str, Any]],
    *,
    capsule: dict[str, Any],
    counter: TokenCounter,
    tools: list[dict[str, Any]] | None = None,
    budget: ContextBudget | None = None,
    force_tier: int | None = None,
    existing_summary: str = "",
) -> CompactionResult:
    """Apply deterministic compaction tiers to working context only."""
    budget = budget or ContextBudget()
    budget.validate()
    events: list[dict[str, Any]] = []

    # Tier 0 normalization
    working = [_normalize_message(m) for m in messages]
    before = counter.count_messages(working, tools=tools).tokens
    events.append(
        {
            "kind": "context.measured",
            "tokens": before,
            "method": counter.count_messages(working, tools=tools).method,
        }
    )

    tier = int((capsule or {}).get("current_compaction_tier") or 0)
    summary = existing_summary

    def measure(msgs: list[dict[str, Any]]) -> int:
        return counter.count_messages(msgs, tools=tools).tokens

    target_tier = force_tier
    if target_tier is None:
        t = measure(working)
        if t >= budget.collapse_threshold:
            target_tier = 3
        elif t >= budget.summary_threshold:
            target_tier = 2
        elif t >= budget.receipt_threshold:
            target_tier = 1
        else:
            target_tier = max(tier, 0)

    target_tier = max(target_tier, tier)

    if target_tier >= 1 and measure(working) >= budget.receipt_threshold:
        events.append({"kind": "context.compaction_started", "tier": 1})
        # Convert older tool outputs to atom receipts; keep latest 2 full tool msgs.
        # Also keep one extra full payload for the most recent high-value failure
        # outside that window (nonzero exit / explicit error) if still short enough.
        tool_indices = [i for i, m in enumerate(working) if m.get("role") == "tool"]
        keep_full = set(tool_indices[-2:])
        # Prefer retaining the last high-value failed tool as a denser receipt
        # (still receipt form if outside keep_full — atoms only, not raw stdout).
        new_working: list[dict[str, Any]] = []
        for i, m in enumerate(working):
            if m.get("role") == "tool" and i not in keep_full:
                new_working.append(
                    {
                        "role": "tool",
                        "tool_call_id": m.get("tool_call_id"),
                        "content": _tool_receipt_from_message(m),
                    }
                )
            else:
                new_working.append(m)
        working = new_working
        tier = max(tier, 1)

    if target_tier >= 2 and measure(working) >= budget.summary_threshold:
        events.append({"kind": "context.compaction_started", "tier": 2})
        blocks = _split_interaction_blocks(working)
        # Keep system + last 4 non-system blocks + inject summary for older
        system_blocks = [b for b in blocks if b and b[0].get("role") == "system"]
        other = [b for b in blocks if not (b and b[0].get("role") == "system")]
        keep_n = 4
        older = other[:-keep_n] if len(other) > keep_n else []
        recent = other[-keep_n:] if other else []
        if older:
            flat_older = [m for b in older for m in b]
            summary = deterministic_summary(
                flat_older, capsule, max_tokens=budget.summary_max_tokens
            )
            summary = validate_summary_against_capsule(summary, capsule)
            events.append({"kind": "summary.generated", "method": "deterministic"})
            capsule_msg = {
                "role": "system",
                "content": render_state_capsule(capsule),
            }
            summary_msg = {
                "role": "system",
                "content": summary,
            }
            working = (
                [m for b in system_blocks for m in b]
                + [capsule_msg, summary_msg]
                + [m for b in recent for m in b]
            )
        tier = max(tier, 2)

    if target_tier >= 3 and measure(working) >= budget.collapse_threshold:
        events.append({"kind": "context.compaction_started", "tier": 3})
        blocks = _split_interaction_blocks(working)
        system_blocks = [b for b in blocks if b and b[0].get("role") == "system"]
        other = [b for b in blocks if not (b and b[0].get("role") == "system")]
        # Keep current user request (last user) + latest 2 blocks
        last_user = None
        for b in reversed(other):
            if b and b[0].get("role") == "user":
                last_user = b
                break
        recent = other[-2:] if other else []
        if last_user and last_user not in recent:
            recent = recent + [last_user]
        if not summary:
            summary = deterministic_summary(
                [m for b in other for m in b],
                capsule,
                max_tokens=budget.summary_max_tokens,
            )
            summary = validate_summary_against_capsule(summary, capsule)
        capsule_msg = {"role": "system", "content": render_state_capsule(capsule)}
        summary_msg = {"role": "system", "content": summary}
        # Dedupe system messages
        working = [m for b in system_blocks for m in b]
        # Remove old capsule/summary system extras — keep first system only
        if working:
            working = [working[0]]
        working = working + [capsule_msg, summary_msg] + [m for b in recent for m in b]
        tier = max(tier, 3)

    after = measure(working)
    # Hard limit: if still over max_input, mark exhausted (caller handles)
    events.append(
        {
            "kind": "context.compacted",
            "tier": tier,
            "before_tokens": before,
            "after_tokens": after,
        }
    )
    # Integrity: must not leave unpaired tool calls
    if validate_interaction_blocks(working):
        # If compaction broke pairs (shouldn't), refuse by restoring originals normalized
        working = [_normalize_message(m) for m in messages]
        after = measure(working)
        events.append({"kind": "context.compaction_failed", "reason": "interaction_integrity"})

    return CompactionResult(
        working_context=working,
        tier=tier,
        before_tokens=before,
        after_tokens=after,
        summary=summary,
        events=events,
    )


def inject_capsule_into_messages(
    messages: list[dict[str, Any]],
    capsule: dict[str, Any],
) -> list[dict[str, Any]]:
    """Ensure working context includes an authoritative capsule system message."""
    cap_text = render_state_capsule(capsule)
    out: list[dict[str, Any]] = []
    inserted = False
    for m in messages:
        out.append(m)
        if not inserted and m.get("role") == "system":
            # Insert after first system prompt
            out.append({"role": "system", "content": cap_text})
            inserted = True
    if not inserted:
        out.insert(0, {"role": "system", "content": cap_text})
    return out


def estimate_request_tokens(
    messages: list[dict[str, Any]],
    *,
    counter: TokenCounter,
    tools: list[dict[str, Any]] | None = None,
    capsule: dict[str, Any] | None = None,
) -> TokenEstimate:
    msgs = list(messages)
    if capsule:
        msgs = inject_capsule_into_messages(msgs, capsule)
    return counter.count_messages(msgs, tools=tools)
