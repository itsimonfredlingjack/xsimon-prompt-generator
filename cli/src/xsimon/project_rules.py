"""Discover and load project rules (AGENTS.md) for system-prompt injection.

Text-only — never executed. Missing files are silent no-ops.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Soft cap so 8K models keep room for tools + history (~2.5k chars ≈ few hundred tokens)
DEFAULT_MAX_CHARS = 8000

# Workspace-relative discovery order (first existing file wins)
WORKSPACE_CANDIDATES: tuple[str, ...] = (
    "AGENTS.md",
    ".xsimon/AGENTS.md",
    ".xsimon/rules.md",
    "CLAUDE.md",  # common alt; still text-only injection
)

USER_RULES_PATH = Path.home() / ".config" / "xsimon" / "AGENTS.md"


@dataclass(frozen=True, slots=True)
class ProjectRules:
    """Loaded project rules for prompt injection."""

    body: str
    source_path: str
    truncated: bool
    char_count: int

    def prompt_block(self) -> str:
        header = f"## Project rules (from {self.source_path})"
        if self.truncated:
            header += " [truncated]"
        return f"{header}\n{self.body.rstrip()}\n"


def discover_rules_path(workspace: Path | str | None) -> Path | None:
    """Return first existing rules file for this workspace (or user global)."""
    if workspace is not None:
        root = Path(workspace).expanduser()
        try:
            root = root.resolve()
        except OSError:
            root = Path(workspace).expanduser()
        for rel in WORKSPACE_CANDIDATES:
            p = root / rel
            if p.is_file():
                return p
    if USER_RULES_PATH.is_file():
        return USER_RULES_PATH
    return None


def load_project_rules(
    workspace: Path | str | None,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    include_user_global: bool = True,
) -> ProjectRules | None:
    """Load and optionally truncate project rules text.

    Prefers workspace AGENTS.md (etc.). If none found and include_user_global,
    falls back to ~/.config/xsimon/AGENTS.md.
    """
    path: Path | None = None
    if workspace is not None:
        root = Path(workspace).expanduser()
        try:
            root = root.resolve()
        except OSError:
            pass
        for rel in WORKSPACE_CANDIDATES:
            candidate = root / rel
            if candidate.is_file():
                path = candidate
                break
    if path is None and include_user_global and USER_RULES_PATH.is_file():
        path = USER_RULES_PATH
    if path is None:
        return None

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    text = text.strip()
    if not text:
        return None

    truncated = False
    if max_chars > 0 and len(text) > max_chars:
        text = text[: max_chars - 20].rstrip() + "\n…[truncated]…"
        truncated = True

    # Prefer path relative to workspace when possible
    source = str(path)
    if workspace is not None:
        try:
            source = path.relative_to(Path(workspace).resolve()).as_posix()
        except (ValueError, OSError):
            source = str(path)

    return ProjectRules(
        body=text,
        source_path=source,
        truncated=truncated,
        char_count=len(text),
    )
