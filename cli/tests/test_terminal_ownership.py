"""Regression: core runtime modules must not own terminal I/O."""

from __future__ import annotations

import ast
from pathlib import Path

CORE_MODULES = [
    "agent.py",
    "client.py",
    "workspace.py",
    "permissions.py",
    "editing.py",
    "execution.py",
    "events.py",
    "reporting.py",
    "redaction.py",
    "protocol.py",
    "command_policy.py",
    "tools/list_files.py",
    "tools/read_file.py",
    "tools/grep.py",
    "tools/edit_file.py",
    "tools/write_file.py",
    "tools/shell.py",
    "tools/registry.py",
    "tools/base.py",
]

# Names that indicate terminal presentation ownership
FORBIDDEN_CALLS = {
    "print",
    "input",
}


def _src_root() -> Path:
    return Path(__file__).resolve().parents[1] / "src" / "xsimon"


def test_core_modules_no_print_or_input():
    root = _src_root()
    offenders: list[str] = []
    for rel in CORE_MODULES:
        path = root / rel
        assert path.is_file(), f"missing {rel}"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = None
                if isinstance(func, ast.Name):
                    name = func.id
                elif isinstance(func, ast.Attribute):
                    # sys.stdout.write / sys.stderr.write
                    if func.attr == "write":
                        # Allow only if not writing to stdout/stderr attributes
                        val = func.value
                        if isinstance(val, ast.Attribute) and val.attr in {
                            "stdout",
                            "stderr",
                        }:
                            offenders.append(f"{rel}:{node.lineno} sys.*.write")
                        elif isinstance(val, ast.Name) and val.id in {
                            "stdout",
                            "stderr",
                        }:
                            # stream_out.write is ok only for child pipes — flag
                            # direct stdout/stderr names
                            offenders.append(f"{rel}:{node.lineno} {val.id}.write")
                    name = func.attr
                if name in FORBIDDEN_CALLS:
                    offenders.append(f"{rel}:{node.lineno} {name}()")
    assert not offenders, "Core modules must not call print/input/stdout.write:\n" + "\n".join(
        offenders
    )


def test_presentation_layer_may_print():
    """Sanity: UI / CLI modules exist and are the presentation boundary."""
    root = _src_root()
    assert (root / "ui" / "plain.py").is_file()
    assert (root / "ui" / "interactive.py").is_file()
    assert (root / "cli.py").is_file()
    assert (root / "repl.py").is_file()


def test_execution_has_no_shell_true():
    text = (_src_root() / "execution.py").read_text(encoding="utf-8")
    assert "shell=True" not in text
    assert 'shell": True' not in text
    assert "shell=False" in text or '"shell": False' in text


def test_six_tools_unchanged():
    from xsimon.tools.registry import default_registry

    reg = default_registry()
    assert set(reg.names()) == {
        "list_files",
        "read_file",
        "grep",
        "edit_file",
        "write_file",
        "shell",
    }
    assert len(reg.names()) == 6
