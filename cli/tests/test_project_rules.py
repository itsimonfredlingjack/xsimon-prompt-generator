"""Project rules (AGENTS.md) injection and operator prompt skeleton."""

from __future__ import annotations

from pathlib import Path

from xsimon.profile import presets_for
from xsimon.project_rules import load_project_rules
from xsimon.prompts import build_system_prompt


def test_load_agents_md(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text(
        "# Rules\n\n- Prefer systemctl restart gemma\n- Never wipe volumes\n",
        encoding="utf-8",
    )
    rules = load_project_rules(tmp_path)
    assert rules is not None
    assert "gemma" in rules.body
    assert rules.source_path == "AGENTS.md"
    assert rules.truncated is False


def test_load_xsimon_rules_md(tmp_path: Path):
    (tmp_path / ".xsimon").mkdir()
    (tmp_path / ".xsimon" / "rules.md").write_text("use apt\n", encoding="utf-8")
    rules = load_project_rules(tmp_path)
    assert rules is not None
    assert "apt" in rules.body


def test_agents_preferred_over_claude_md(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text("from agents\n", encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_text("from claude\n", encoding="utf-8")
    rules = load_project_rules(tmp_path)
    assert rules is not None
    assert "from agents" in rules.body
    assert "from claude" not in rules.body


def test_missing_rules_none(tmp_path: Path):
    assert load_project_rules(tmp_path, include_user_global=False) is None


def test_truncation(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text("x" * 5000, encoding="utf-8")
    rules = load_project_rules(tmp_path, max_chars=200)
    assert rules is not None
    assert rules.truncated is True
    assert len(rules.body) <= 200


def test_inject_into_system_prompt(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text(
        "Never rm -rf /\nRestart: systemctl restart llama-server\n",
        encoding="utf-8",
    )
    prompt = build_system_prompt(
        profile="operator",
        workspace=tmp_path,
        workspace_label=str(tmp_path),
        tool_exposure="full",
    )
    assert "Project rules" in prompt
    assert "llama-server" in prompt
    assert "Never rm -rf" in prompt


def test_no_inject_when_missing(tmp_path: Path):
    prompt = build_system_prompt(
        profile="coding",
        workspace=tmp_path,
        load_rules=True,
        tool_exposure="full",
    )
    # No false "Project rules" block without a file
    assert "Project rules (from" not in prompt


def test_coding_also_gets_rules(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text("prefer ruff\n", encoding="utf-8")
    prompt = build_system_prompt(
        profile="coding",
        workspace=tmp_path,
        tool_exposure="full",
    )
    assert "prefer ruff" in prompt


def test_operator_prompt_skeleton_keywords():
    p = build_system_prompt(
        profile="operator",
        tool_exposure="full",
        load_rules=False,
        workspace_label="/ws",
    )
    assert "precise Ubuntu" in p or "xsimon operator" in p
    assert "MANDATORY LOOP" in p
    assert "run_shell" not in p
    assert "list_files" in p or "shell" in p
    assert "hedge" in p.lower() or "do not hedge" in p.lower()
    assert "ruthless" not in p.lower()
    assert "Active workspace: /ws" in p


def test_operator_no_progress_is_8():
    assert presets_for("operator").max_no_progress_rounds == 8
