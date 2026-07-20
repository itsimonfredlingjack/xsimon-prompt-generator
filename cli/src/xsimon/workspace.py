"""Canonical workspace — sole authority for repository-content access.

Phase 3 application-level controls (not a kernel sandbox). Checks are
re-run immediately before access, but a concurrent local process could
still race the filesystem between check and use.
"""

from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any

IGNORED_DIR_NAMES = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "dist",
        "build",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
    }
)

SENSITIVE_DIR_NAMES = frozenset(
    {
        ".ssh",
        ".aws",
        ".azure",
        ".gcloud",
        ".kube",
        "credentials",
    }
)

# Nested path segments that mark a sensitive tree (component-aware).
SENSITIVE_NESTED_PREFIXES: tuple[tuple[str, ...], ...] = (
    (".config", "gcloud"),
)

SENSITIVE_FILE_NAMES = frozenset(
    {
        ".env",
        "id_rsa",
        "id_ed25519",
        "id_dsa",
        "id_ecdsa",
        "credentials",
        "credentials.json",
        "service-account.json",
        ".netrc",
        ".git-credentials",
        "secrets.toml",
        "secrets.yaml",
        "secrets.yml",
        "token",
        "tokens",
        "token.json",
        "access_token",
        "private_key",
        "private-key",
        "private-key.pem",
    }
)

SENSITIVE_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx"})


class PathDenial(StrEnum):
    """Stable structured path-denial codes (Phase 3)."""

    ABSOLUTE_PATH_NOT_ALLOWED = "ABSOLUTE_PATH_NOT_ALLOWED"
    PATH_TRAVERSAL = "PATH_TRAVERSAL"
    NUL_BYTE = "NUL_BYTE"
    OUTSIDE_WORKSPACE = "OUTSIDE_WORKSPACE"
    IGNORED_PATH = "IGNORED_PATH"
    SENSITIVE_PATH = "SENSITIVE_PATH"
    SYMLINK_ESCAPE = "SYMLINK_ESCAPE"
    SYMLINK_DISABLED = "SYMLINK_DISABLED"
    BROKEN_SYMLINK = "BROKEN_SYMLINK"
    NOT_REGULAR_FILE = "NOT_REGULAR_FILE"
    NOT_DIRECTORY = "NOT_DIRECTORY"
    UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
    PERMISSION_BLOCKED = "PERMISSION_BLOCKED"
    NOT_FOUND = "NOT_FOUND"
    EMPTY_PATH = "EMPTY_PATH"
    SYMLINK_LOOP = "SYMLINK_LOOP"


# Backward-compatible aliases used by older call sites / messages
_LEGACY_CODE_MAP = {
    "nul_byte": PathDenial.NUL_BYTE,
    "outside_workspace": PathDenial.OUTSIDE_WORKSPACE,
    "ignored": PathDenial.IGNORED_PATH,
    "sensitive": PathDenial.SENSITIVE_PATH,
    "not_found": PathDenial.NOT_FOUND,
    "not_a_file": PathDenial.NOT_REGULAR_FILE,
    "not_a_directory": PathDenial.NOT_DIRECTORY,
    "symlink_escape": PathDenial.SYMLINK_ESCAPE,
}


@dataclass(frozen=True, slots=True)
class WorkspaceSettings:
    follow_internal_symlinks: bool = True
    # Phase 3: always effectively false — cannot be enabled.
    allow_external_reads: bool = False


@dataclass(frozen=True, slots=True)
class ResolvedPath:
    """A path verified to stay inside the workspace."""

    relative: str  # workspace-relative POSIX path (logical request path)
    absolute: Path  # resolved absolute path on disk (local only)
    is_dir: bool
    is_file: bool
    is_symlink: bool
    is_regular_file: bool


class WorkspaceError(Exception):
    def __init__(self, message: str, *, code: PathDenial | str) -> None:
        super().__init__(message)
        if isinstance(code, PathDenial):
            self.code = code.value
        else:
            mapped = _LEGACY_CODE_MAP.get(code)
            self.code = mapped.value if mapped is not None else str(code)
        # Model-visible message must not leak host absolute paths.
        self.message = message


def is_ignored_component(name: str) -> bool:
    """Exact path-component match for ignored directories."""
    return name in IGNORED_DIR_NAMES


def is_ignored_relative(relative: str) -> bool:
    if relative in {".", "", "/"}:
        return False
    parts = PurePosixPath(relative).parts
    return any(is_ignored_component(p) for p in parts)


def is_sensitive_relative(relative: str) -> bool:
    """Component- and filename-aware sensitive classification (hard block)."""
    if relative in {".", "", "/"}:
        return False
    parts = PurePosixPath(relative).parts
    name = parts[-1] if parts else ""

    # Exact file names
    if name in SENSITIVE_FILE_NAMES:
        return True
    # .env and .env.* (but not .environment.md)
    if name == ".env" or name.startswith(".env."):
        return True
    # Private key suffixes on the filename only
    lower = name.lower()
    for suf in SENSITIVE_SUFFIXES:
        if lower.endswith(suf):
            return True

    # Sensitive directory components anywhere in the path
    for part in parts:
        if part in SENSITIVE_DIR_NAMES:
            return True

    # Nested sensitive prefixes (.config/gcloud/...)
    for prefix in SENSITIVE_NESTED_PREFIXES:
        if len(parts) >= len(prefix) and parts[: len(prefix)] == prefix:
            return True
        # also match if nested deeper: a/.config/gcloud/b
        for i in range(len(parts) - len(prefix) + 1):
            if parts[i : i + len(prefix)] == prefix:
                return True

    return False


def path_is_inside(root: Path, candidate: Path) -> bool:
    """Component-aware containment (not string-prefix)."""
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


class Workspace:
    """Single boundary for all repository filesystem access."""

    def __init__(
        self,
        root: Path | str,
        *,
        original: Path | str | None = None,
        settings: WorkspaceSettings | None = None,
        identity: str | None = None,
    ) -> None:
        original_path = Path(original if original is not None else root).expanduser()
        self.original_path = original_path
        self.settings = settings or WorkspaceSettings()
        # Hard invariant: never allow external reads in Phase 3.
        if self.settings.allow_external_reads:
            self.settings = WorkspaceSettings(
                follow_internal_symlinks=self.settings.follow_internal_symlinks,
                allow_external_reads=False,
            )

        if not original_path.exists():
            raise WorkspaceError(
                f"Workspace does not exist: {original_path}",
                code=PathDenial.NOT_FOUND,
            )
        if original_path.is_symlink() and not original_path.exists():
            raise WorkspaceError(
                "Workspace is a broken symlink",
                code=PathDenial.BROKEN_SYMLINK,
            )

        try:
            resolved_root = original_path.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise WorkspaceError(
                "Workspace path is inaccessible or broken",
                code=PathDenial.NOT_FOUND,
            ) from exc

        if not resolved_root.exists():
            raise WorkspaceError(
                "Workspace does not exist after resolve",
                code=PathDenial.NOT_FOUND,
            )
        if resolved_root.is_file() and not resolved_root.is_dir():
            raise WorkspaceError(
                "Workspace must be a directory, not a file",
                code=PathDenial.NOT_DIRECTORY,
            )
        if not resolved_root.is_dir():
            mode = resolved_root.stat().st_mode
            if stat.S_ISDIR(mode):
                pass
            else:
                raise WorkspaceError(
                    "Workspace is not a supported directory",
                    code=PathDenial.UNSUPPORTED_FILE_TYPE,
                )

        self.root = resolved_root
        self.identity = identity or self._compute_identity(self.root)

    @staticmethod
    def _compute_identity(root: Path) -> str:
        digest = hashlib.sha256(str(root).encode("utf-8")).hexdigest()[:32]
        return f"ws_{digest}"

    # --- classification helpers (public so tools never reimplement) ---

    def is_ignored_relative(self, relative: str) -> bool:
        return is_ignored_relative(relative)

    def is_sensitive_relative(self, relative: str) -> bool:
        return is_sensitive_relative(relative)

    def contains(self, absolute: Path) -> bool:
        return path_is_inside(self.root, absolute.resolve())

    def relative_of(self, absolute: Path) -> str:
        return absolute.resolve().relative_to(self.root).as_posix()

    def _normalize_relative_request(self, requested: str) -> str:
        """Validate and normalize a model-supplied path request.

        Rejects absolute paths and parent-traversal components from the caller.
        """
        if "\x00" in requested:
            raise WorkspaceError("Path contains NUL byte", code=PathDenial.NUL_BYTE)

        raw = requested.strip().replace("\\", "/")
        if not raw:
            raise WorkspaceError("Path is empty", code=PathDenial.EMPTY_PATH)

        # Reject absolute paths (POSIX and Windows drive forms)
        if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
            raise WorkspaceError(
                "Absolute paths are not allowed; use a workspace-relative path",
                code=PathDenial.ABSOLUTE_PATH_NOT_ALLOWED,
            )
        if PurePosixPath(raw).is_absolute():
            raise WorkspaceError(
                "Absolute paths are not allowed; use a workspace-relative path",
                code=PathDenial.ABSOLUTE_PATH_NOT_ALLOWED,
            )

        parts = PurePosixPath(raw).parts
        cleaned: list[str] = []
        for part in parts:
            if part in {"", "."}:
                continue
            if part == "..":
                raise WorkspaceError(
                    "Parent-traversal components are not allowed",
                    code=PathDenial.PATH_TRAVERSAL,
                )
            cleaned.append(part)

        if not cleaned:
            return "."
        return "/".join(cleaned)

    def _classify_relative(self, relative: str) -> None:
        if relative not in {".", ""} and is_ignored_relative(relative):
            raise WorkspaceError(
                f"Path is ignored: {relative}",
                code=PathDenial.IGNORED_PATH,
            )
        if relative not in {".", ""} and is_sensitive_relative(relative):
            raise WorkspaceError(
                f"Path is sensitive: {relative}",
                code=PathDenial.SENSITIVE_PATH,
            )

    def _resolve_symlinks(self, start: Path, *, logical_relative: str) -> Path:
        """Resolve symlink chain with loop detection and policy."""
        seen: set[Path] = set()
        current = start
        hops = 0
        max_hops = 32

        while hops < max_hops:
            hops += 1
            try:
                if not current.is_symlink():
                    # Resolve remaining non-symlink parents carefully
                    try:
                        return current.resolve(strict=False)
                    except (OSError, RuntimeError) as exc:
                        raise WorkspaceError(
                            f"Cannot resolve path: {logical_relative}",
                            code=PathDenial.OUTSIDE_WORKSPACE,
                        ) from exc

                key = current
                try:
                    key = current.parent.resolve(strict=False) / current.name
                except (OSError, RuntimeError):
                    pass
                if key in seen:
                    raise WorkspaceError(
                        f"Symlink loop: {logical_relative}",
                        code=PathDenial.SYMLINK_LOOP,
                    )
                seen.add(key)

                if not self.settings.follow_internal_symlinks:
                    raise WorkspaceError(
                        f"Symlink following disabled: {logical_relative}",
                        code=PathDenial.SYMLINK_DISABLED,
                    )

                try:
                    target = Path(os.readlink(current))
                except OSError as exc:
                    raise WorkspaceError(
                        f"Broken symlink: {logical_relative}",
                        code=PathDenial.BROKEN_SYMLINK,
                    ) from exc

                if not target.is_absolute():
                    target = current.parent / target

                try:
                    # Resolve target without following further yet; check containment
                    # of the intermediate target parent chain.
                    if not target.exists() and not target.is_symlink():
                        # broken
                        raise WorkspaceError(
                            f"Broken symlink: {logical_relative}",
                            code=PathDenial.BROKEN_SYMLINK,
                        )
                except WorkspaceError:
                    raise
                except OSError as exc:
                    raise WorkspaceError(
                        f"Broken symlink: {logical_relative}",
                        code=PathDenial.BROKEN_SYMLINK,
                    ) from exc

                try:
                    resolved_target = target.resolve(strict=False)
                except (OSError, RuntimeError) as exc:
                    raise WorkspaceError(
                        f"Broken symlink: {logical_relative}",
                        code=PathDenial.BROKEN_SYMLINK,
                    ) from exc

                if not path_is_inside(self.root, resolved_target):
                    # External always blocked
                    raise WorkspaceError(
                        f"Symlink escapes workspace: {logical_relative}",
                        code=PathDenial.SYMLINK_ESCAPE,
                    )

                current = target
                # Continue loop if still a symlink
                continue

            except WorkspaceError:
                raise

        raise WorkspaceError(
            f"Symlink loop or too many hops: {logical_relative}",
            code=PathDenial.SYMLINK_LOOP,
        )

    def resolve(
        self,
        requested: str,
        *,
        must_exist: bool = True,
        expect_file: bool | None = None,
        expect_dir: bool | None = None,
        recheck: bool = True,
    ) -> ResolvedPath:
        """Resolve a workspace-relative path under full Phase 3 policy."""
        logical = self._normalize_relative_request(requested)
        self._classify_relative(logical)

        if logical == ".":
            candidate = self.root
        else:
            candidate = self.root.joinpath(*logical.split("/"))

        # Detect if any component is a symlink and resolve with policy
        is_symlink = False
        try:
            if candidate.is_symlink() or any(
                (self.root.joinpath(*logical.split("/")[: i + 1])).is_symlink()
                for i in range(len(logical.split("/")))
                if logical != "."
            ):
                is_symlink = candidate.is_symlink() or True
        except OSError:
            pass

        try:
            if logical != "." and (
                candidate.is_symlink()
                or self._path_has_symlink_component(logical)
            ):
                is_symlink = True
                resolved = self._resolve_symlinks(candidate, logical_relative=logical)
            else:
                resolved = candidate.resolve(strict=False)
        except WorkspaceError:
            raise
        except (OSError, RuntimeError) as exc:
            raise WorkspaceError(
                f"Cannot resolve path: {logical}",
                code=PathDenial.OUTSIDE_WORKSPACE,
            ) from exc

        if not path_is_inside(self.root, resolved):
            raise WorkspaceError(
                f"Path escapes workspace: {logical}",
                code=PathDenial.OUTSIDE_WORKSPACE,
            )

        # Map back to relative under root for policy recheck on final target
        try:
            final_rel = resolved.relative_to(self.root).as_posix()
        except ValueError as exc:
            raise WorkspaceError(
                f"Path escapes workspace: {logical}",
                code=PathDenial.OUTSIDE_WORKSPACE,
            ) from exc

        if recheck:
            self._classify_relative(final_rel if final_rel != "." else logical)

        exists = resolved.exists()
        if must_exist and not exists:
            # Distinguish broken symlink
            if candidate.is_symlink() or (
                logical != "." and self._path_has_symlink_component(logical)
            ):
                raise WorkspaceError(
                    f"Broken symlink: {logical}",
                    code=PathDenial.BROKEN_SYMLINK,
                )
            raise WorkspaceError(
                f"Path not found: {logical}",
                code=PathDenial.NOT_FOUND,
            )

        is_dir = False
        is_file = False
        is_regular = False
        if exists:
            try:
                st = resolved.lstat() if resolved.is_symlink() else resolved.stat()
                # Use stat of final target
                st = resolved.stat()
            except OSError as exc:
                raise WorkspaceError(
                    f"Cannot stat path: {logical}",
                    code=PathDenial.NOT_FOUND,
                ) from exc

            mode = st.st_mode
            if stat.S_ISDIR(mode):
                is_dir = True
            elif stat.S_ISREG(mode):
                is_file = True
                is_regular = True
            elif stat.S_ISLNK(mode):
                # Should have been resolved
                is_symlink = True
            else:
                # device, fifo, socket, etc.
                raise WorkspaceError(
                    f"Unsupported file type: {logical}",
                    code=PathDenial.UNSUPPORTED_FILE_TYPE,
                )

        if expect_file is True and exists and not is_regular:
            if is_dir:
                raise WorkspaceError(
                    f"Not a regular file: {logical}",
                    code=PathDenial.NOT_REGULAR_FILE,
                )
            raise WorkspaceError(
                f"Not a regular file: {logical}",
                code=PathDenial.NOT_REGULAR_FILE,
            )
        if expect_dir is True and exists and not is_dir:
            raise WorkspaceError(
                f"Not a directory: {logical}",
                code=PathDenial.NOT_DIRECTORY,
            )

        return ResolvedPath(
            relative=logical if logical != "." else (final_rel if final_rel else "."),
            absolute=resolved,
            is_dir=is_dir,
            is_file=is_file,
            is_symlink=bool(is_symlink),
            is_regular_file=is_regular,
        )

    def _path_has_symlink_component(self, logical: str) -> bool:
        if logical == ".":
            return False
        parts = logical.split("/")
        cur = self.root
        for part in parts:
            cur = cur / part
            try:
                if cur.is_symlink():
                    return True
            except OSError:
                return False
            if not cur.exists():
                return False
        return False

    def recheck_before_access(self, resolved: ResolvedPath) -> ResolvedPath:
        """Re-run critical policy and containment checks immediately before I/O."""
        if not path_is_inside(self.root, resolved.absolute):
            raise WorkspaceError(
                f"Path escapes workspace: {resolved.relative}",
                code=PathDenial.OUTSIDE_WORKSPACE,
            )
        # Re-resolve to detect TOCTOU symlink swaps (best-effort)
        return self.resolve(
            resolved.relative,
            must_exist=True,
            expect_file=resolved.is_regular_file or None,
            expect_dir=resolved.is_dir or None,
            recheck=True,
        )

    # --- sole I/O surface for tools ---

    def read_bytes(
        self, relative: str, *, max_bytes: int | None = None
    ) -> tuple[bytes, ResolvedPath]:
        """Read file bytes after full policy resolve + immediate recheck."""
        resolved = self.resolve(relative, expect_file=True)
        resolved = self.recheck_before_access(resolved)
        if not resolved.is_regular_file:
            raise WorkspaceError(
                f"Not a regular file: {resolved.relative}",
                code=PathDenial.NOT_REGULAR_FILE,
            )
        try:
            data = resolved.absolute.read_bytes()
        except OSError as exc:
            raise WorkspaceError(
                f"Cannot read file: {resolved.relative}",
                code=PathDenial.NOT_FOUND,
            ) from exc
        if max_bytes is not None and len(data) > max_bytes:
            # Caller handles oversized; still return for size check or raise
            pass
        return data, resolved

    def stat_size(self, relative: str) -> tuple[int, ResolvedPath]:
        resolved = self.resolve(relative, expect_file=True)
        resolved = self.recheck_before_access(resolved)
        try:
            size = resolved.absolute.stat().st_size
        except OSError as exc:
            raise WorkspaceError(
                f"Cannot stat file: {resolved.relative}",
                code=PathDenial.NOT_FOUND,
            ) from exc
        return size, resolved

    def iter_files(
        self,
        *,
        under: str = ".",
        max_paths: int = 200,
        max_depth: int | None = None,
        recursive: bool = True,
    ) -> tuple[list[str], int, bool, dict[str, int]]:
        """Return sorted workspace-relative file paths (bounded).

        max_depth: None = unlimited (subject to max_paths). 0 = only files in
        ``under`` (no subdirs). 1 = under + one level of children, etc.
        recursive=False is equivalent to max_depth=0.

        Returns (paths, total_count, truncated, skip_counts).
        """
        base_rel = self._normalize_relative_request(under) if under not in {".", ""} else "."
        if base_rel != ".":
            base = self.resolve(base_rel, expect_dir=True)
            start = base.absolute
        else:
            start = self.root

        if not recursive:
            max_depth = 0
        # depth_limit: number of directory levels below start we may enter
        depth_limit = max_depth  # None = unlimited

        collected: list[str] = []
        total = 0
        truncated = False
        skipped = {"ignored": 0, "sensitive": 0, "symlink_external": 0, "other": 0}

        for dirpath, dirnames, filenames in os.walk(start, followlinks=False):
            try:
                dir_resolved = Path(dirpath).resolve()
            except (OSError, RuntimeError):
                dirnames[:] = []
                continue
            if not path_is_inside(self.root, dir_resolved):
                dirnames[:] = []
                continue

            try:
                rel_from_start = dir_resolved.relative_to(start.resolve())
                current_depth = 0 if str(rel_from_start) == "." else len(rel_from_start.parts)
            except ValueError:
                current_depth = 0

            # Do not descend past max_depth (depth is directory levels below start)
            if depth_limit is not None and current_depth >= depth_limit:
                dirnames[:] = []

            kept: list[str] = []
            for d in sorted(dirnames):
                if is_ignored_component(d) or d in SENSITIVE_DIR_NAMES:
                    if is_ignored_component(d):
                        skipped["ignored"] += 1
                    else:
                        skipped["sensitive"] += 1
                    continue
                child = Path(dirpath) / d
                try:
                    if child.is_symlink():
                        if not self.settings.follow_internal_symlinks:
                            skipped["other"] += 1
                            continue
                        real = Path(os.path.realpath(child))
                        if not path_is_inside(self.root, real):
                            skipped["symlink_external"] += 1
                            continue
                        # check sensitive on real relative
                        try:
                            rel = real.relative_to(self.root).as_posix()
                            if is_sensitive_relative(rel) or is_ignored_relative(rel):
                                key = "sensitive" if is_sensitive_relative(rel) else "ignored"
                                skipped[key] += 1
                                continue
                        except ValueError:
                            skipped["symlink_external"] += 1
                            continue
                except OSError:
                    skipped["other"] += 1
                    continue
                kept.append(d)
            dirnames[:] = kept

            for name in sorted(filenames):
                full = Path(dirpath) / name
                try:
                    if full.is_symlink():
                        if not self.settings.follow_internal_symlinks:
                            skipped["other"] += 1
                            continue
                        real = Path(os.path.realpath(full))
                        if not path_is_inside(self.root, real):
                            skipped["symlink_external"] += 1
                            continue
                        target = real
                    else:
                        target = full.resolve()
                except (OSError, RuntimeError):
                    skipped["other"] += 1
                    continue

                if not path_is_inside(self.root, target):
                    skipped["symlink_external"] += 1
                    continue
                try:
                    rel = target.relative_to(self.root).as_posix()
                except ValueError:
                    skipped["other"] += 1
                    continue

                if is_ignored_relative(rel):
                    skipped["ignored"] += 1
                    continue
                if is_sensitive_relative(rel):
                    skipped["sensitive"] += 1
                    continue
                try:
                    st = target.stat()
                    if not stat.S_ISREG(st.st_mode):
                        skipped["other"] += 1
                        continue
                except OSError:
                    skipped["other"] += 1
                    continue

                total += 1
                if len(collected) < max_paths:
                    collected.append(rel)
                else:
                    truncated = True

        collected.sort()
        return collected, total, truncated, skipped

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "identity": self.identity,
            "original": str(self.original_path),
            # host path for local diagnostics only — not for model tool results
            "root": str(self.root),
            "follow_internal_symlinks": self.settings.follow_internal_symlinks,
            "allow_external_reads": False,
        }

    # --- Phase 4 mutation primitives (sole write surface) ---

    def resolve_for_mutation_edit(self, requested: str) -> ResolvedPath:
        """Resolve an existing file for edit: reject symlink paths entirely."""
        logical = self._normalize_relative_request(requested)
        self._classify_relative(logical)
        if logical == ".":
            raise WorkspaceError(
                "Cannot edit workspace root",
                code=PathDenial.NOT_REGULAR_FILE,
            )
        candidate = self.root.joinpath(*logical.split("/"))
        # Reject if the target path itself is a symlink (even internal).
        try:
            if candidate.is_symlink():
                raise WorkspaceError(
                    f"Cannot mutate through symlink path: {logical}",
                    code=PathDenial.SYMLINK_DISABLED,
                )
        except OSError as exc:
            raise WorkspaceError(
                f"Cannot access path: {logical}",
                code=PathDenial.NOT_FOUND,
            ) from exc
        if self._path_has_symlink_component(logical):
            raise WorkspaceError(
                f"Cannot mutate through symlink path: {logical}",
                code=PathDenial.SYMLINK_DISABLED,
            )
        if not candidate.exists():
            raise WorkspaceError(
                f"Path not found: {logical}",
                code=PathDenial.NOT_FOUND,
            )
        try:
            st = candidate.stat()
        except OSError as exc:
            raise WorkspaceError(
                f"Cannot stat path: {logical}",
                code=PathDenial.NOT_FOUND,
            ) from exc
        if not stat.S_ISREG(st.st_mode):
            if stat.S_ISDIR(st.st_mode):
                raise WorkspaceError(
                    f"Not a regular file: {logical}",
                    code=PathDenial.NOT_REGULAR_FILE,
                )
            raise WorkspaceError(
                f"Unsupported file type: {logical}",
                code=PathDenial.UNSUPPORTED_FILE_TYPE,
            )
        resolved = candidate.resolve(strict=True)
        if not path_is_inside(self.root, resolved):
            raise WorkspaceError(
                f"Path escapes workspace: {logical}",
                code=PathDenial.OUTSIDE_WORKSPACE,
            )
        # Recheck policy on resolved relative
        try:
            final_rel = resolved.relative_to(self.root).as_posix()
        except ValueError as exc:
            raise WorkspaceError(
                f"Path escapes workspace: {logical}",
                code=PathDenial.OUTSIDE_WORKSPACE,
            ) from exc
        self._classify_relative(final_rel)
        return ResolvedPath(
            relative=logical,
            absolute=resolved,
            is_dir=False,
            is_file=True,
            is_symlink=False,
            is_regular_file=True,
        )

    def resolve_for_mutation_create(self, requested: str) -> tuple[str, Path, Path]:
        """Validate path for new-file creation.

        Returns (logical_relative, parent_absolute, target_absolute).
        Target must not exist in any form.
        """
        logical = self._normalize_relative_request(requested)
        self._classify_relative(logical)
        if logical == ".":
            raise WorkspaceError(
                "Cannot create workspace root",
                code=PathDenial.NOT_DIRECTORY,
            )
        parts = logical.split("/")
        parent_logical = "/".join(parts[:-1]) if len(parts) > 1 else "."
        target = self.root.joinpath(*parts)

        # Parent must exist, be a real directory (no symlink components for safety)
        if parent_logical != ".":
            if self._path_has_symlink_component(parent_logical):
                raise WorkspaceError(
                    f"Parent path contains symlink: {parent_logical}",
                    code=PathDenial.SYMLINK_DISABLED,
                )
            parent_res = self.resolve(parent_logical, expect_dir=True)
            parent_abs = parent_res.absolute
        else:
            parent_abs = self.root

        if not parent_abs.is_dir() or parent_abs.is_symlink():
            # parent_abs after resolve shouldn't be symlink if we blocked components
            if not parent_abs.is_dir():
                raise WorkspaceError(
                    f"Parent is not a directory: {parent_logical}",
                    code=PathDenial.NOT_DIRECTORY,
                )

        # Target must not exist (including broken symlink)
        if target.exists() or target.is_symlink():
            raise WorkspaceError(
                f"Target already exists: {logical}",
                code="TARGET_EXISTS",
            )
        if not path_is_inside(self.root, target.parent.resolve()):
            raise WorkspaceError(
                f"Parent escapes workspace: {logical}",
                code=PathDenial.OUTSIDE_WORKSPACE,
            )
        return logical, parent_abs, target

    def atomic_replace_file(
        self,
        relative: str,
        new_bytes: bytes,
        *,
        expected_mode: int | None = None,
    ) -> Path:
        """Atomically replace an existing regular file (no symlink path)."""
        import tempfile

        resolved = self.resolve_for_mutation_edit(relative)
        # Re-check immediately before write
        if resolved.absolute.is_symlink():
            raise WorkspaceError(
                f"Symlink changed: {relative}",
                code="SYMLINK_CHANGED",
            )
        mode = expected_mode
        if mode is None:
            mode = resolved.absolute.stat().st_mode
        parent = resolved.absolute.parent
        fd, tmp_name = tempfile.mkstemp(prefix=".xsimon-", suffix=".tmp", dir=str(parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(new_bytes)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            os.chmod(tmp_path, stat.S_IMODE(mode))
            # Final recheck before replace
            if resolved.absolute.is_symlink():
                raise WorkspaceError(
                    f"Symlink changed: {relative}",
                    code="SYMLINK_CHANGED",
                )
            os.replace(tmp_path, resolved.absolute)
            try:
                dir_fd = os.open(str(parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
            return resolved.absolute
        except Exception:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise

    def atomic_create_file(self, relative: str, content: bytes) -> Path:
        """No-clobber atomic create of a new regular file (mode 0o644)."""
        import tempfile

        logical, parent_abs, target = self.resolve_for_mutation_create(relative)
        if target.exists() or target.is_symlink():
            raise WorkspaceError(
                f"Target already exists: {logical}",
                code="TARGET_EXISTS",
            )
        fd, tmp_name = tempfile.mkstemp(
            prefix=".xsimon-", suffix=".tmp", dir=str(parent_abs)
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(content)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            os.chmod(tmp_path, 0o644)
            # O_CREAT|O_EXCL style: link/rename only if target still missing
            if target.exists() or target.is_symlink():
                raise WorkspaceError(
                    f"Target already exists: {logical}",
                    code="TARGET_EXISTS",
                )
            # os.link + unlink for no-clobber where possible; fall back to
            # rename only after exclusive create check.
            try:
                os.link(tmp_path, target)
                tmp_path.unlink(missing_ok=True)
            except FileExistsError as exc:
                raise WorkspaceError(
                    f"Target already exists: {logical}",
                    code="TARGET_EXISTS",
                ) from exc
            except OSError:
                # Some FS don't support link; use rename after recheck
                if target.exists() or target.is_symlink():
                    raise WorkspaceError(
                        f"Target already exists: {logical}",
                        code="TARGET_EXISTS",
                    )
                os.rename(tmp_path, target)
            try:
                dir_fd = os.open(str(parent_abs), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
            return target
        except Exception:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise

    def atomic_remove_created_file(self, relative: str, *, expected_hash: str) -> None:
        """Remove a file created by Phase 4 only if hash still matches."""
        logical = self._normalize_relative_request(relative)
        self._classify_relative(logical)
        target = self.root.joinpath(*logical.split("/"))
        if target.is_symlink():
            raise WorkspaceError(
                f"Cannot undo: path is symlink: {logical}",
                code="SYMLINK_CHANGED",
            )
        if not target.is_file():
            raise WorkspaceError(
                f"Cannot undo: not a file: {logical}",
                code=PathDenial.NOT_FOUND,
            )
        data = target.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected_hash:
            raise WorkspaceError(
                f"Cannot undo: content changed: {logical}",
                code="UNDO_STALE",
            )
        target.unlink()
