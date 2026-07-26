"""Release-boundary integrity checks (Phase 8.2).

These tests verify that the CLI package source tree contains required modules
and notices, that the six tools remain registered, and that generated/local
state is not part of the intended source layout when walking the tree with
standard exclusions.

They do not require a Git index and run against the working tree under cli/.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import xsimon

CLI_ROOT = Path(__file__).resolve().parents[2]
SRC = CLI_ROOT / "src" / "xsimon"

REQUIRED_DOCS = (
    "README.md",
    "SECURITY.md",
    "THREAT_MODEL.md",
    "THIRD_PARTY_NOTICES.md",
    "CHANGELOG.md",
    "RELEASE_CHECKLIST.md",
    ".gitignore",
    "pyproject.toml",
)

REQUIRED_MODULES = (
    "agent.py",
    "cli.py",
    "client.py",
    "command_policy.py",
    "config.py",
    "context.py",
    "editing.py",
    "events.py",
    "execution.py",
    "permissions.py",
    "protocol.py",
    "sandbox.py",
    "session.py",
    "workspace.py",
)

FORBIDDEN_SOURCE_NAME_FRAGMENTS = (
    ".venv",
    "/dist/",
    ".artifacts",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".egg-info",
    "__pycache__",
)

SIX_TOOLS = (
    "list_files",
    "read_file",
    "grep",
    "edit_file",
    "write_file",
    "shell",
)


def _iter_source_files() -> list[Path]:
    skip_dir_names = {
        ".venv",
        "venv",
        "dist",
        "build",
        ".artifacts",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "htmlcov",
        "__pycache__",
    }
    out: list[Path] = []
    for path in CLI_ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(CLI_ROOT).parts
        if any(p in skip_dir_names for p in rel_parts):
            continue
        if path.suffix in {".pyc", ".pyo", ".whl"}:
            continue
        if path.name.endswith(".egg-info"):
            continue
        out.append(path)
    return out


def test_package_version_matches_pyproject():
    data = tomllib.loads((CLI_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == xsimon.__version__


def test_required_docs_and_metadata_exist():
    for name in REQUIRED_DOCS:
        assert (CLI_ROOT / name).is_file(), f"missing {name}"


def test_required_package_modules_exist():
    for name in REQUIRED_MODULES:
        assert (SRC / name).is_file(), f"missing module {name}"
    assert (SRC / "tools" / "shell.py").is_file()
    assert (SRC / "ui" / "plain.py").is_file()


def test_console_entry_point_declared():
    data = tomllib.loads((CLI_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = data["project"].get("scripts") or {}
    assert scripts.get("xsimon") == "xsimon.cli:main"


def test_six_tools_registered_and_shell_schema():
    from xsimon.tools import shell as shell_mod
    from xsimon.tools.registry import default_registry

    names = list(default_registry().names())
    assert names == sorted(SIX_TOOLS)
    props = shell_mod.SCHEMA.get("properties", {})
    assert "argv" in props and "cwd" in props and "timeout_seconds" in props
    assert set(props.keys()) <= {"argv", "cwd", "timeout_seconds", "command"}
    assert shell_mod.SCHEMA.get("additionalProperties") is False


def test_eval_modules_present():
    evals = CLI_ROOT / "evals"
    for name in (
        "runner.py",
        "deterministic.py",
        "live.py",
        "terminal.py",
        "sandbox.py",
        "scoring.py",
        "schema.py",
    ):
        assert (evals / name).is_file(), f"missing evals/{name}"


def test_source_manifest_excludes_generated_paths():
    files = _iter_source_files()
    assert files, "no source files found"
    joined = "\n".join(str(p) for p in files)
    for frag in FORBIDDEN_SOURCE_NAME_FRAGMENTS:
        assert frag not in joined, f"forbidden fragment {frag!r} in source walk"


# Known package-manager lockfiles: intentional UTF-8 text provenance for
# reproducible installs. Name-scoped (not a blanket ".lock" exemption).
ALLOWED_TEXT_LOCKFILE_NAMES = frozenset(
    {
        "uv.lock",
        "poetry.lock",
        "Pipfile.lock",
    }
)

_ALLOWED_SOURCE_SUFFIXES = frozenset(
    {
        ".py",
        ".md",
        ".toml",
        ".txt",
        "",  # .gitignore
    }
)


def _is_allowed_text_lockfile(path: Path) -> bool:
    """True when *path* is a known lockfile name and decodes as UTF-8 text."""
    if path.name not in ALLOWED_TEXT_LOCKFILE_NAMES:
        return False
    try:
        raw = path.read_bytes()
    except OSError:
        return False
    if b"\x00" in raw[:8192]:
        return False
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def test_no_unexpected_binaries_in_source_walk():
    for path in _iter_source_files():
        # All intended release files are text (Python, TOML, Markdown, gitignore)
        # plus known package-manager lockfiles that are UTF-8 text.
        allowed = (
            path.suffix in _ALLOWED_SOURCE_SUFFIXES
            or path.name == ".gitignore"
            or _is_allowed_text_lockfile(path)
        )
        assert allowed, f"unexpected file type: {path}"
        size = path.stat().st_size
        assert size < 500_000, f"oversized source file {path} ({size} bytes)"


def test_text_lockfile_allowlist_is_name_scoped_not_blanket_lock_suffix(
    tmp_path: Path, monkeypatch
):
    """Regression: only known lockfile *names* that are UTF-8 text are allowed.

    A random ``*.lock`` binary (or non-allowlisted name) must still fail.
    """
    # Point the walk at a synthetic tree with a bad lock-like file.
    fake_root = tmp_path / "cli_tree"
    fake_root.mkdir()
    (fake_root / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (fake_root / "evil.lock").write_bytes(b"\x00\x01\x02binary-not-a-lockfile")
    # Valid uv.lock text must be accepted by the helper
    good = tmp_path / "uv.lock"
    good.write_text("version = 1\n", encoding="utf-8")
    assert _is_allowed_text_lockfile(good)
    bad_name = tmp_path / "evil.lock"
    bad_name.write_text("version = 1\n", encoding="utf-8")
    assert not _is_allowed_text_lockfile(bad_name)
    # Binary content under an allowed name is rejected
    bin_named = tmp_path / "lockbin" / "uv.lock"
    bin_named.parent.mkdir()
    bin_named.write_bytes(b"\x00\xff\xfe not text")
    assert not _is_allowed_text_lockfile(bin_named)


def test_no_absolute_dev_paths_in_pyproject():
    text = (CLI_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "/home/" not in text
    assert "file://" not in text


def test_changelog_mentions_current_version():
    text = (CLI_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert xsimon.__version__ in text or re.search(
        rf"##\s+{re.escape(xsimon.__version__)}", text
    )


def test_gitignore_covers_generated_categories():
    gi = (CLI_ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in (
        ".venv/",
        "dist/",
        ".artifacts/",
        "__pycache__/",
        ".pytest_cache/",
        ".ruff_cache/",
        "*.egg-info/",
        "build/",
    ):
        assert pattern in gi, f"gitignore missing {pattern!r}"
