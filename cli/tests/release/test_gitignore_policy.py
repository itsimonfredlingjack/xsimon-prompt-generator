"""Verify cli/.gitignore classifies generated vs source paths (Phase 8.2)."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

CLI_ROOT = Path(__file__).resolve().parents[2]


def _git_check_ignore(repo: Path, paths: list[str]) -> dict[str, bool]:
    """Return whether each path is ignored (True) or not (False)."""
    # git check-ignore -q returns 0 if ignored
    out: dict[str, bool] = {}
    for rel in paths:
        proc = subprocess.run(
            ["git", "check-ignore", "-q", "--", rel],
            cwd=str(repo),
            check=False,
        )
        out[rel] = proc.returncode == 0
    return out


def test_gitignore_classifies_generated_and_source():
    gi_text = (CLI_ROOT / ".gitignore").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="xsimon-gi-") as tmp:
        root = Path(tmp)
        # Minimal git repo with only our ignore file
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        (root / ".gitignore").write_text(gi_text, encoding="utf-8")
        # Create representative paths
        samples = {
            ".venv/bin/python": True,
            "venv/lib/x": True,
            "dist/xsimon-0.0.0-py3-none-any.whl": True,
            "build/lib/x": True,
            ".artifacts/evals/eval_report.json": True,
            ".pytest_cache/v/cache/nodeids": True,
            ".ruff_cache/0.0.0": True,
            ".mypy_cache/3.12": True,
            ".coverage": True,
            "htmlcov/index.html": True,
            "src/xsimon/__pycache__/cli.cpython-312.pyc": True,
            "pkg.egg-info/PKG-INFO": True,
            "src/xsimon/cli.py": False,
            "tests/test_package.py": False,
            "evals/runner.py": False,
            "README.md": False,
            "pyproject.toml": False,
            "THREAT_MODEL.md": False,
            ".gitignore": False,
        }
        for rel in samples:
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.write_text("x\n", encoding="utf-8")

        # Need files tracked? check-ignore works without add for untracked
        result = _git_check_ignore(root, list(samples))
        for rel, should_ignore in samples.items():
            assert result[rel] is should_ignore, (
                f"{rel}: expected ignored={should_ignore}, got {result[rel]}"
            )
