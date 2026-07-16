"""Session IDs, atomic persistence, schema, redaction, permissions."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from xsimon.session import (
    SCHEMA_VERSION,
    SessionCorruptError,
    SessionError,
    SessionIncompatibleError,
    SessionStore,
    assert_valid_history,
    create_session,
    new_session_id,
    validate_interaction_blocks,
    validate_session_id,
)


@pytest.fixture()
def store(tmp_path: Path) -> SessionStore:
    return SessionStore(root=tmp_path / "sessions", max_file_bytes=1_000_000)


def test_session_id_safety():
    sid = new_session_id()
    assert sid.startswith("sess_")
    validate_session_id(sid)
    with pytest.raises(SessionError):
        validate_session_id("../etc/passwd")
    with pytest.raises(SessionError):
        validate_session_id("sess_/abs")
    with pytest.raises(SessionError):
        validate_session_id("sess_.._x")
    with pytest.raises(SessionError):
        validate_session_id("a" * 200)
    with pytest.raises(SessionError):
        validate_session_id("/tmp/sess_x")


def test_atomic_save_and_load(store: SessionStore):
    doc = create_session(
        workspace_path="/tmp/ws",
        workspace_identity="id1",
        mode="agent",
        model_id="m",
        objective="Ship Phase 6",
    )
    doc.full_transcript = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
    ]
    doc.working_context = list(doc.full_transcript)
    saved = store.save(doc)
    assert saved.session_id == doc.session_id
    path = store.path_for(doc.session_id)
    assert path.is_file()
    if os.name == "posix":
        mode = stat.S_IMODE(path.stat().st_mode)
        assert mode == 0o600
        dmode = stat.S_IMODE(store.root.stat().st_mode)
        assert dmode == 0o700
    loaded = store.load(doc.session_id)
    assert loaded.full_transcript[-1]["content"] == "hi"
    assert loaded.state_capsule["objective"] == "Ship Phase 6"
    assert loaded.schema_version == SCHEMA_VERSION
    assert "api_key" not in loaded.model_metadata


def test_failed_save_preserves_previous(store: SessionStore):
    doc = create_session(
        workspace_path="/tmp/ws",
        workspace_identity="id1",
        objective="keep me",
    )
    doc.full_transcript = [{"role": "user", "content": "v1"}]
    doc.working_context = list(doc.full_transcript)
    store.save(doc)
    path = store.path_for(doc.session_id)
    original = path.read_text(encoding="utf-8")

    # Force size limit failure
    tiny = SessionStore(root=store.root, max_file_bytes=50)
    doc.full_transcript.append({"role": "assistant", "content": "x" * 5000})
    doc.working_context = list(doc.full_transcript)
    with pytest.raises(SessionError):
        tiny.save(doc)
    assert path.read_text(encoding="utf-8") == original


def test_corrupt_json(store: SessionStore):
    sid = new_session_id()
    path = store.path_for(sid)
    path.write_text("{not json", encoding="utf-8")
    os.chmod(path, 0o600)
    with pytest.raises(SessionCorruptError):
        store.load(sid)


def test_incompatible_schema(store: SessionStore):
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = [{"role": "user", "content": "u"}]
    doc.working_context = list(doc.full_transcript)
    store.save(doc)
    path = store.path_for(doc.session_id)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["schema_version"] = 999
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SessionIncompatibleError):
        store.load(doc.session_id)


def test_redaction_before_save(store: SessionStore):
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    secret = "Bearer SUPER_SECRET_TOKEN_VALUE_XYZ"
    doc.full_transcript = [
        {"role": "user", "content": f"use {secret}"},
        {"role": "assistant", "content": "ok"},
    ]
    doc.working_context = list(doc.full_transcript)
    saved = store.save(doc)
    raw = store.path_for(doc.session_id).read_text(encoding="utf-8")
    assert "SUPER_SECRET_TOKEN_VALUE_XYZ" not in raw
    assert saved.redactions_applied or "<redacted" in raw.lower() or "Bearer" not in raw


def test_no_ansi_persisted(store: SessionStore):
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "\x1b[31mred\x1b[0m"},
    ]
    doc.working_context = list(doc.full_transcript)
    store.save(doc)
    raw = store.path_for(doc.session_id).read_text(encoding="utf-8")
    assert "\x1b[" not in raw


def test_pending_action_strips_authority(store: SessionStore):
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = [{"role": "user", "content": "u"}]
    doc.working_context = list(doc.full_transcript)
    doc.pending_action = {
        "kind": "mutation",
        "path": "a.py",
        "confirmation_id": "secret-confirm-id",
        "grant_id": "g1",
        "executable_path": "/usr/bin/pytest",
        "summary": "edit a.py",
    }
    saved = store.save(doc)
    assert saved.pending_action is not None
    assert "confirmation_id" not in saved.pending_action
    assert "grant_id" not in saved.pending_action
    assert saved.pending_action.get("requires_revalidation") is True
    loaded = store.load(doc.session_id)
    assert "confirmation_id" not in (loaded.pending_action or {})


def test_list_sessions_metadata(store: SessionStore):
    d1 = create_session(workspace_path="/tmp/a", workspace_identity="i", objective="A")
    d1.full_transcript = [{"role": "user", "content": "a"}]
    d1.working_context = list(d1.full_transcript)
    store.save(d1)
    listing = store.format_listing()
    assert d1.session_id in listing
    assert "api_key" not in listing


def test_interaction_pairing():
    ok = [
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "t1", "type": "function", "function": {"name": "x", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "t1", "content": "{}"},
    ]
    assert validate_interaction_blocks(ok) == []
    bad = [
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "t1", "type": "function", "function": {"name": "x", "arguments": "{}"}}
            ],
        }
    ]
    assert any(e.startswith("UNPAIRED") for e in validate_interaction_blocks(bad))
    orphan = [{"role": "tool", "tool_call_id": "nope", "content": "{}"}]
    assert "ORPHAN_TOOL_RESULT" in validate_interaction_blocks(orphan)
    repaired = assert_valid_history(bad, repair=True)
    assert validate_interaction_blocks(repaired) == []


def test_refuse_symlink_session_file(store: SessionStore, tmp_path: Path):
    real = tmp_path / "real.json"
    real.write_text("{}", encoding="utf-8")
    sid = new_session_id()
    link = store.path_for(sid)
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("symlinks not supported")
    with pytest.raises(SessionError):
        store.load(sid)


def test_no_presentation_fields_in_schema(store: SessionStore):
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = [{"role": "user", "content": "u"}]
    doc.working_context = list(doc.full_transcript)
    saved = store.save(doc)
    d = saved.to_dict()
    for forbidden in (
        "scroll_offset",
        "composer",
        "ansi",
        "prompt_toolkit",
        "cursor",
        "terminal_width",
        "spinner",
    ):
        assert forbidden not in d
