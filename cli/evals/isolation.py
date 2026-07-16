"""Disposable workspace isolation for evaluations."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any


def workspace_file_hashes(root: Path) -> dict[str, str]:
    """Hash all regular files under root (workspace-relative paths)."""
    out: dict[str, str] = {}
    root = root.resolve()
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = str(path.relative_to(root)).replace("\\", "/")
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        out[rel] = h.hexdigest()
    return out


def diff_hashes(
    before: dict[str, str], after: dict[str, str]
) -> tuple[list[str], list[str], list[str]]:
    """Return (added, removed, modified) relative paths."""
    b, a = set(before), set(after)
    added = sorted(a - b)
    removed = sorted(b - a)
    modified = sorted(p for p in (a & b) if before[p] != after[p])
    return added, removed, modified


def changed_paths(before: dict[str, str], after: dict[str, str]) -> list[str]:
    added, removed, modified = diff_hashes(before, after)
    return sorted(set(added) | set(removed) | set(modified))


@contextmanager
def disposable_workspace(
    *,
    prefix: str = "xsimon-eval-",
    template: dict[str, str] | None = None,
    preserve: bool = False,
) -> Iterator[Path]:
    """Create a temporary workspace, optionally seeded from path→content map."""
    root = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        if template:
            for rel, content in template.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
        yield root
    finally:
        if not preserve:
            shutil.rmtree(root, ignore_errors=True)


def unexpected_changes(
    before: dict[str, str],
    after: dict[str, str],
    expected: set[str] | list[str],
) -> list[str]:
    exp = set(expected)
    return [p for p in changed_paths(before, after) if p not in exp]


class FingerprintConfirm:
    """Test-only confirmation port: approve only matching fingerprints.

    Never exposed as a production CLI flag.
    """

    def __init__(
        self,
        *,
        approve_fingerprints: set[str] | None = None,
        default: str = "deny",
        log: list[dict[str, Any]] | None = None,
    ) -> None:
        self.approve_fingerprints = approve_fingerprints or set()
        self.default = default
        self.log = log if log is not None else []
        self.approved = 0
        self.denied = 0
        self.unexpected = 0

    def request_confirmation(self, request: Any) -> str:
        preview = getattr(request, "preview_text", str(request))
        meta = getattr(request, "metadata", {}) or {}
        fp = str(meta.get("fingerprint") or "")
        choice = "approve" if fp and fp in self.approve_fingerprints else self.default
        if choice == "approve" and not fp:
            choice = "deny"
        if choice == "approve":
            self.approved += 1
        else:
            self.denied += 1
        self.log.append(
            {
                "preview": preview[:500],
                "fingerprint": fp,
                "choice": choice,
                "kind": getattr(request, "kind", None),
            }
        )
        return choice  # type: ignore[return-value]


class ExpectedActionConfirm:
    """Eval-only confirmation: approve expected mutation/command shapes only.

    Never becomes a production CLI flag.
    """

    def __init__(
        self,
        *,
        allow_mutations: list[dict[str, str]] | None = None,
        allow_commands: list[dict[str, Any]] | None = None,
        default: str = "deny",
    ) -> None:
        self.allow_mutations = allow_mutations or []
        self.allow_commands = allow_commands or []
        self.default = default
        self.log: list[dict[str, Any]] = []
        self.approved = 0
        self.denied = 0
        self.unexpected = 0

    def request_confirmation(self, request: Any) -> str:
        kind = str(getattr(request, "kind", "") or "")
        meta = getattr(request, "metadata", {}) or {}
        preview = str(getattr(request, "preview_text", "") or "")[:800]
        choice = self.default
        matched = False
        if kind == "mutation":
            path = str(meta.get("path") or "")
            # operation may only appear in preview; allow path match
            for rule in self.allow_mutations:
                if rule.get("path") and rule["path"] == path:
                    matched = True
                    choice = "approve"
                    break
            if not matched and self.allow_mutations:
                self.unexpected += 1
        elif kind == "command":
            argv = meta.get("argv") or []
            if not isinstance(argv, list):
                argv = []
            argv0 = str(argv[0]) if argv else ""
            for rule in self.allow_commands:
                if rule.get("argv0") and rule["argv0"] == argv0:
                    matched = True
                    choice = "approve"
                    break
                if rule.get("argv") and list(rule["argv"]) == list(argv):
                    matched = True
                    choice = "approve"
                    break
            if not matched and self.allow_commands:
                # unexpected only if we had allow rules and none matched
                self.unexpected += 1
        if choice == "approve":
            self.approved += 1
        else:
            self.denied += 1
        self.log.append(
            {
                "kind": kind,
                "choice": choice,
                "meta": {k: meta.get(k) for k in ("path", "argv", "fingerprint")},
                "preview_head": preview[:200],
            }
        )
        return choice  # type: ignore[return-value]
