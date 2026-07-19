"""Dynamic tool exposure modes and token footprint."""

from __future__ import annotations

from xsimon.prompts import build_system_prompt
from xsimon.tools.exposure import (
    ToolExposureMode,
    estimate_tools_tokens,
    exposed_tool_names,
    exposure_footprint,
    filter_openai_tools,
    normalize_exposure_mode,
)
from xsimon.tools.registry import default_registry


def test_normalize_exposure_modes():
    assert normalize_exposure_mode(None) is ToolExposureMode.FULL
    assert normalize_exposure_mode("explore") is ToolExposureMode.EXPLORE
    assert normalize_exposure_mode("READ_ONLY") is ToolExposureMode.READ_ONLY


def test_explore_hides_mutation_and_shell():
    names = exposed_tool_names("explore")
    assert "read_file" in names
    assert "grep" in names
    assert "list_files" in names
    assert "edit_file" not in names
    assert "write_file" not in names
    assert "shell" not in names


def test_edit_mode_has_edit_not_shell():
    names = exposed_tool_names("edit")
    assert "edit_file" in names
    assert "shell" not in names
    assert "write_file" not in names


def test_full_exposes_all_six():
    reg = default_registry()
    tools = reg.openai_tools(exposure="full")
    assert len(tools) == 6
    assert set(reg.exposed_names("full")) == set(reg.names())


def test_openai_tools_filter_preserves_backend_registry():
    reg = default_registry()
    assert len(reg.names()) == 6
    explore = reg.openai_tools(exposure="explore")
    assert len(explore) == 3
    assert reg.get("shell") is not None  # backend still registered
    assert not reg.is_exposed("shell", "explore")
    assert reg.is_exposed("read_file", "explore")


def test_explore_footprint_smaller_than_full():
    reg = default_registry()
    full_t = reg.tools_token_estimate(exposure="full")
    explore_t = reg.tools_token_estimate(exposure="explore")
    assert explore_t < full_t
    assert explore_t > 0


def test_exposure_footprint_structure():
    reg = default_registry()
    fp = exposure_footprint(reg.openai_tools())
    assert fp["full_count"] == 6
    assert fp["modes"]["explore"]["count"] == 3
    assert "shell" not in fp["modes"]["explore"]["names"]
    assert "shell" in fp["modes"]["full"]["names"]


def test_system_prompt_lists_only_exposed_tools():
    p = build_system_prompt(tool_exposure="explore")
    assert "Available tools this turn: grep, list_files, read_file" in p
    assert "edit_file" not in p.split("Available tools this turn:")[1].split("\n")[0]
    p_full = build_system_prompt(tool_exposure="full")
    assert "shell" in p_full


def test_filter_openai_tools_empty_safe():
    assert filter_openai_tools([], "full") == []
    assert estimate_tools_tokens([]) == 0
