"""Runtime context discovery and effective budget clamping (Phase 7.3)."""

from __future__ import annotations

import pytest

from xsimon.context import (
    ContextBudget,
    RuntimeContextTooSmallError,
    budget_from_config_and_runtime,
    discover_runtime_capabilities,
    extract_props_n_ctx,
    extract_slot_n_ctxs,
    resolve_effective_budget,
)


def test_extract_props_and_slots():
    props = {"default_generation_settings": {"n_ctx": 4096}}
    assert extract_props_n_ctx(props) == 4096
    slots = [{"id": 0, "n_ctx": 4096}, {"id": 1, "n_ctx": 4096}]
    assert extract_slot_n_ctxs(slots) == (4096, 4096)
    assert extract_slot_n_ctxs(None) == ()
    assert extract_props_n_ctx({}) is None


def test_slots_8192_configured_4096_runtime():
    caps = discover_runtime_capabilities(
        configured_context_window=8192,
        props={"default_generation_settings": {"n_ctx": 4096}},
        slots=[{"n_ctx": 4096}, {"n_ctx": 4096}],
    )
    assert caps.effective_context_window == 4096
    assert caps.configured_context_window == 8192
    assert caps.context_source in {"slots", "slots+props", "props+slots"}
    assert "clamped" in " ".join(caps.warnings).lower() or caps.effective_context_window < 8192


def test_differing_slot_sizes_use_minimum():
    caps = discover_runtime_capabilities(
        configured_context_window=8192,
        slots=[{"n_ctx": 4096}, {"n_ctx": 2048}],
    )
    assert caps.effective_context_window == 2048
    assert any("differ" in w for w in caps.warnings)


def test_props_disagrees_with_slots():
    caps = discover_runtime_capabilities(
        configured_context_window=8192,
        props={"default_generation_settings": {"n_ctx": 8192}},
        slots=[{"n_ctx": 4096}],
    )
    assert caps.effective_context_window == 4096
    assert caps.context_mismatch is True


def test_missing_runtime_uses_configured():
    caps = discover_runtime_capabilities(
        configured_context_window=8192,
        props=None,
        slots=None,
    )
    assert caps.effective_context_window == 8192
    assert caps.context_source == "configured"


def test_configured_smaller_than_runtime():
    caps = discover_runtime_capabilities(
        configured_context_window=2048,
        slots=[{"n_ctx": 4096}],
    )
    assert caps.effective_context_window == 2048


def test_effective_budget_8192_cfg_4096_runtime():
    configured = ContextBudget()  # design defaults
    runtime = discover_runtime_capabilities(
        configured_context_window=8192,
        slots=[{"n_ctx": 4096}, {"n_ctx": 4096}],
        props={"default_generation_settings": {"n_ctx": 4096}},
    )
    eff = resolve_effective_budget(configured, runtime)
    assert eff.effective_context_window == 4096
    assert (
        eff.effective_max_input_tokens
        + eff.effective_max_output_tokens
        + eff.emergency_margin_tokens
        <= 4096
    )
    assert eff.effective_max_input_tokens == 4096 - 768 - 512  # 2816
    assert (
        eff.receipt_threshold
        < eff.summary_threshold
        < eff.collapse_threshold
        < eff.effective_max_input_tokens
    )
    assert "max_input_tokens" in eff.clamped_fields
    lines = eff.format_status_lines()
    assert any("4096" in ln for ln in lines)


def test_effective_budget_configured_already_fits():
    configured = ContextBudget(
        context_window=4096,
        max_output_tokens=512,
        emergency_margin=256,
        max_input_tokens=2000,
        target_input_tokens=1800,
        receipt_threshold=800,
        summary_threshold=1200,
        collapse_threshold=1600,
    )
    runtime = discover_runtime_capabilities(
        configured_context_window=4096,
        slots=[{"n_ctx": 4096}],
    )
    eff = resolve_effective_budget(configured, runtime)
    assert eff.effective_max_input_tokens == 2000
    assert eff.receipt_threshold == 800


def test_runtime_too_small():
    # Window too small to fit min usable input after any residual output/margin.
    configured = ContextBudget(
        context_window=8192,
        max_output_tokens=768,
        emergency_margin=512,
        max_input_tokens=6400,
        target_input_tokens=5800,
        receipt_threshold=4300,
        summary_threshold=5200,
        collapse_threshold=6000,
    )
    runtime = discover_runtime_capabilities(
        configured_context_window=8192,
        slots=[{"n_ctx": 32}],
    )
    with pytest.raises(RuntimeContextTooSmallError):
        resolve_effective_budget(configured, runtime)


def test_budget_from_config_and_runtime_helper():
    eff = budget_from_config_and_runtime(
        configured_context_window=8192,
        slots=[{"n_ctx": 4096}],
        props={"default_generation_settings": {"n_ctx": 4096}},
    )
    assert eff.effective_context_window == 4096
    assert eff.effective_max_input_tokens <= 2816


def test_malformed_slots_do_not_crash():
    caps = discover_runtime_capabilities(
        configured_context_window=8192,
        slots="not-a-list",
        props={"broken": True},
    )
    assert caps.effective_context_window == 8192
