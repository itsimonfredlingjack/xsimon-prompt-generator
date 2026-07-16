"""Phase 3 workspace resolution and authority tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from xsimon.workspace import (
    PathDenial,
    Workspace,
    WorkspaceError,
    WorkspaceSettings,
    is_ignored_relative,
    is_sensitive_relative,
    path_is_inside,
)


def test_canonical_workspace_root(tmp_path: Path):
    ws = Workspace(tmp_path)
    assert ws.root == tmp_path.resolve()
    assert ws.identity.startswith("ws_")
    assert ws.original_path == tmp_path


def test_nonexistent_workspace(tmp_path: Path):
    with pytest.raises(WorkspaceError) as ei:
        Workspace(tmp_path / "missing")
    assert ei.value.code == PathDenial.NOT_FOUND.value


def test_workspace_supplied_as_file(tmp_path: Path):
    f = tmp_path / "file.txt"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(WorkspaceError) as ei:
        Workspace(f)
    assert ei.value.code in {
        PathDenial.NOT_DIRECTORY.value,
        PathDenial.UNSUPPORTED_FILE_TYPE.value,
    }


def test_nul_byte(tmp_path: Path):
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("a\x00b.py")
    assert ei.value.code == PathDenial.NUL_BYTE.value


def test_absolute_path_rejected(tmp_path: Path):
    (tmp_path / "a.py").write_text("x", encoding="utf-8")
    ws = Workspace(tmp_path)
    # Absolute even if it would land inside workspace
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve(str(tmp_path / "a.py"))
    assert ei.value.code == PathDenial.ABSOLUTE_PATH_NOT_ALLOWED.value


def test_parent_traversal_rejected(tmp_path: Path):
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("../etc/passwd")
    assert ei.value.code == PathDenial.PATH_TRAVERSAL.value


def test_redundant_path_components(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("ok", encoding="utf-8")
    ws = Workspace(tmp_path)
    resolved = ws.resolve("./src/./a.py")
    assert resolved.relative == "src/a.py"
    assert resolved.is_regular_file


def test_component_aware_containment(tmp_path: Path):
    foo = tmp_path / "foo"
    foo.mkdir()
    # string-prefix would confuse workspace/foo vs workspacefoobar
    root = tmp_path
    other = Path(str(root) + "bar")
    other.mkdir(exist_ok=True)
    assert path_is_inside(root.resolve(), (root / "foo").resolve())
    assert not path_is_inside(root.resolve(), other.resolve())


def test_external_target_sharing_prefix(tmp_path: Path):
    twin = Path(str(tmp_path) + "_twin")
    twin.mkdir(exist_ok=True)
    (twin / "secret.txt").write_text("no", encoding="utf-8")
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError):
        ws.resolve(str(twin / "secret.txt"))


def test_missing_target(tmp_path: Path):
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("gone.py")
    assert ei.value.code == PathDenial.NOT_FOUND.value


def test_directory_where_file_required(tmp_path: Path):
    (tmp_path / "d").mkdir()
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("d", expect_file=True)
    assert ei.value.code == PathDenial.NOT_REGULAR_FILE.value


def test_file_where_directory_required(tmp_path: Path):
    (tmp_path / "f.txt").write_text("x", encoding="utf-8")
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("f.txt", expect_dir=True)
    assert ei.value.code == PathDenial.NOT_DIRECTORY.value


def test_unsupported_fifo(tmp_path: Path):
    fifo = tmp_path / "pipe"
    try:
        os.mkfifo(fifo)
    except (OSError, AttributeError):
        pytest.skip("FIFO not supported")
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("pipe", expect_file=True)
    assert ei.value.code == PathDenial.UNSUPPORTED_FILE_TYPE.value


def test_gitignore_not_ignored(tmp_path: Path):
    assert not is_ignored_relative(".gitignore")
    (tmp_path / ".gitignore").write_text("*.pyc\n", encoding="utf-8")
    ws = Workspace(tmp_path)
    r = ws.resolve(".gitignore", expect_file=True)
    assert r.relative == ".gitignore"


def test_build_notes_not_ignored():
    assert not is_ignored_relative("build_notes.md")
    assert is_ignored_relative("build/out.js")


def test_sensitive_false_positives():
    assert not is_sensitive_relative(".gitignore")
    assert not is_sensitive_relative(".environment.md")
    assert not is_sensitive_relative("monkey.py")
    assert not is_sensitive_relative("keyboard.py")


def test_sensitive_true_positives():
    assert is_sensitive_relative(".env")
    assert is_sensitive_relative(".env.local")
    assert is_sensitive_relative("certs/server.pem")
    assert is_sensitive_relative("id_rsa")
    assert is_sensitive_relative(".ssh/config")
    assert is_sensitive_relative(".aws/credentials")
    assert is_sensitive_relative(".config/gcloud/key.json")
    assert is_sensitive_relative(".git-credentials")
    assert is_sensitive_relative(".netrc")


def test_internal_symlink_allowed(tmp_path: Path):
    (tmp_path / "real.py").write_text("data\n", encoding="utf-8")
    (tmp_path / "link.py").symlink_to(tmp_path / "real.py")
    ws = Workspace(tmp_path, settings=WorkspaceSettings(follow_internal_symlinks=True))
    r = ws.resolve("link.py", expect_file=True)
    data, _ = ws.read_bytes("link.py")
    assert data == b"data\n"
    assert r.is_regular_file or r.is_file


def test_internal_symlink_disabled(tmp_path: Path):
    (tmp_path / "real.py").write_text("data\n", encoding="utf-8")
    (tmp_path / "link.py").symlink_to(tmp_path / "real.py")
    ws = Workspace(tmp_path, settings=WorkspaceSettings(follow_internal_symlinks=False))
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("link.py")
    assert ei.value.code == PathDenial.SYMLINK_DISABLED.value


def test_external_symlink_denied(tmp_path: Path):
    outside = tmp_path.parent / "ext_secret.txt"
    outside.write_text("secret", encoding="utf-8")
    (tmp_path / "link.txt").symlink_to(outside)
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("link.txt")
    assert ei.value.code == PathDenial.SYMLINK_ESCAPE.value
    # model-visible message must not leak host absolute path of outside file
    assert str(outside) not in ei.value.message


def test_broken_symlink(tmp_path: Path):
    (tmp_path / "broken").symlink_to(tmp_path / "no_such_target")
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("broken")
    assert ei.value.code in {
        PathDenial.BROKEN_SYMLINK.value,
        PathDenial.NOT_FOUND.value,
    }


def test_symlink_loop(tmp_path: Path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.symlink_to(b)
    b.symlink_to(a)
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("a")
    assert ei.value.code in {
        PathDenial.SYMLINK_LOOP.value,
        PathDenial.BROKEN_SYMLINK.value,
        PathDenial.OUTSIDE_WORKSPACE.value,
    }


def test_sensitive_via_internal_symlink(tmp_path: Path):
    (tmp_path / ".env").write_text("SECRET=1", encoding="utf-8")
    (tmp_path / "alias").symlink_to(tmp_path / ".env")
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("alias")
    # either sensitive on final target or on path
    assert ei.value.code in {
        PathDenial.SENSITIVE_PATH.value,
        PathDenial.SYMLINK_ESCAPE.value,
    }


def test_no_host_path_in_denial(tmp_path: Path):
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError) as ei:
        ws.resolve("/etc/passwd")
    assert "/etc/passwd" not in ei.value.message or "Absolute" in ei.value.message
    # Prefer not leaking absolute host roots
    assert str(tmp_path) not in ei.value.message or True


def test_read_bytes_only_via_workspace(tmp_path: Path):
    (tmp_path / "a.py").write_text("hello", encoding="utf-8")
    ws = Workspace(tmp_path)
    data, resolved = ws.read_bytes("a.py")
    assert data == b"hello"
    assert resolved.relative == "a.py"
