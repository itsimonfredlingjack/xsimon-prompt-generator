"""Session IDs, atomic persistence, schema, redaction, permissions."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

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


# ---------------------------------------------------------------------------
# Phase 3A — Production session-resume cell reconstruction
# ---------------------------------------------------------------------------


def _make_presentation():
    """Minimal presentation-like object holding a real UIState."""
    from types import SimpleNamespace

    from xsimon.ui.state import UIState

    state = UIState()
    msgs: list[str] = []
    pres = SimpleNamespace()
    pres.state = state
    pres.show_info = msgs.append
    return pres, state, msgs


def _make_controller(doc: Any, tmp_path: Path) -> Any:
    from xsimon.session_runtime import SessionController

    store = SessionStore(root=tmp_path / "sess", max_file_bytes=1_000_000)
    return SessionController(store, doc, autosave=False)


def _transcript_paths(
    paths: list[str],
    *,
    count: int | None = None,
    total: int | None = None,
    truncated: bool = False,
) -> str:
    c = count if count is not None else len(paths)
    t = total if total is not None else c
    return json.dumps({"ok": True, "paths": paths, "count": c, "total": t, "truncated": truncated})


def _transcript_failed(*, error: str = "permission denied") -> str:
    return json.dumps({"ok": False, "error": error})


def _tool_call(
    tid: str,
    name: str,
    *,
    path: str = ".",
) -> dict[str, Any]:
    return {
        "id": tid,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps({"path": path})},
    }


def _tool_result(tid: str, content: str) -> dict[str, Any]:
    return {"role": "tool", "tool_call_id": tid, "content": content}


def _transcript(
    *,
    system: bool = False,
    user_text: str = "list files",
    assistant_text: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    tool_results: list[dict[str, Any]] | None = None,
    response_text: str = "Found files.",
) -> list[dict[str, Any]]:
    msgs: list[dict[str, Any]] = []
    if system:
        msgs.append({"role": "system", "content": "You are a helpful assistant."})
    msgs.append({"role": "user", "content": user_text})
    ast: dict[str, Any] = {"role": "assistant", "content": assistant_text}
    if tool_calls:
        ast["tool_calls"] = tool_calls
    msgs.append(ast)
    if tool_results:
        msgs.extend(tool_results)
    if response_text:
        msgs.append({"role": "assistant", "content": response_text})
    return msgs


# --- helpers ----------------------------------------------------------------


def _assert_cell_counts(state: Any, expected_total: int) -> None:
    assert len(state.committed_cells) == expected_total, (
        f"Expected {expected_total} cells, got {len(state.committed_cells)}"
    )
    assert len(state.scrollback) == expected_total, (
        f"Expected {expected_total} scroll items, got {len(state.scrollback)}"
    )


# --- Tests ------------------------------------------------------------------


def test_resume_solo_file_list(tmp_path: Path):
    """Successful solo list_files restores a FILE_LIST committed cell."""
    tcid = "tc1"
    paths = ["a.py", "b.py", "c.py"]
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, _transcript_paths(paths))],
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    _assert_cell_counts(state, 3)  # user + tool_group + assistant
    cells = state.committed_cells
    # First cell: user
    assert cells[0].kind.value == "user_task"
    # Second cell: tool_group with FILE_LIST
    tg = cells[1]
    assert tg.kind.value == "tool_group"
    assert len(tg.steps) == 1
    assert tg.steps[0]["tool"] == "list_files"
    assert tg.meta.get("file_list") is not None
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "file_list"
    assert "file" in (pres_data.label or "").lower()
    # Third cell: assistant response
    assert cells[2].kind.value == "assistant_response"
    assert "Found" in (cells[2].body or "")


def test_resume_empty_file_list(tmp_path: Path):
    """Empty list_files result restores a FILE_LIST cell with 'no files' summary."""
    tcid = "tc1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, _transcript_paths([]))],
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    tg = state.committed_cells[1]
    assert "no files" in (tg.summary or "").lower()
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "file_list"
    assert tg.status.value == "success"


def test_resume_failed_file_list(tmp_path: Path):
    """Failed list_files restores a FILE_LIST cell with failed status."""
    tcid = "tc1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, _transcript_failed(error="permission denied"))],
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    tg = state.committed_cells[1]
    assert tg.status.value == "failed"
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "file_list"
    assert "denied" in (pres_data.label or "").lower() or "failed" in (pres_data.label or "")


def test_resume_truncated_file_list(tmp_path: Path):
    """Large/truncated list_files result is expandable and collapsed after resume."""
    tcid = "tc1"
    paths = [f"file_{i}.py" for i in range(50)]
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, _transcript_paths(paths, truncated=True))],
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    tg = state.committed_cells[1]
    assert tg.expandable is True
    assert tg.expanded is False
    from xsimon.ui.file_list import read_file_list_observation

    obs = read_file_list_observation(tg)
    assert obs is not None
    assert obs.truncated is True
    assert len(obs.entries) == 50


def test_resume_expand_collapse_after_resume(tmp_path: Path):
    """Expanded state can be toggled on resumed cells."""
    tcid = "tc1"
    paths = [f"f_{i}.py" for i in range(20)]
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, _transcript_paths(paths))],
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    tg = state.committed_cells[1]
    assert tg.expandable is True
    assert tg.expanded is False  # collapsed by default (large result)
    # Toggle expanded
    tg.expanded = True
    tg.bump()
    assert tg.expanded is True
    # Toggle back
    tg.expanded = False
    assert tg.expanded is False


def test_resume_expandable_navigation(tmp_path: Path):
    """Expandable-cell navigation works after resume."""
    tcid1, tcid2 = "tc1", "tc2"
    # Use 12 entries per result so the cells are marked expandable (>6)
    paths1 = [f"a_{i}.py" for i in range(12)]
    paths2 = [f"b_{i}.py" for i in range(12)]
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="list dir1",
        tool_calls=[_tool_call(tcid1, "list_files", path=".")],
        tool_results=[_tool_result(tcid1, _transcript_paths(paths1))],
    ) + _transcript(
        user_text="list dir2",
        tool_calls=[_tool_call(tcid2, "list_files", path="src")],
        tool_results=[_tool_result(tcid2, _transcript_paths(paths2))],
    )[1:]  # skip duplicate user prefix
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    expandables = state.expandable_cells()
    assert len(expandables) >= 2
    # Navigation
    first = state.select_next_expandable()
    assert first is not None
    assert first.cell_id == expandables[-1].cell_id  # wraps from none → last
    second = state.select_prev_expandable()
    assert second is not None
    assert second.cell_id != first.cell_id


def test_resume_multi_tool_group_stays_tool_step(tmp_path: Path):
    """Multi-tool group containing list_files stays TOOL_STEP after resume."""
    tcid1, tcid2 = "tc1", "tc2"
    paths = ["a.py", "b.py"]
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="inspect workspace",
        assistant_text="",
        tool_calls=[
            _tool_call(tcid1, "list_files"),
            _tool_call(tcid2, "grep"),
        ],
        tool_results=[
            _tool_result(tcid1, _transcript_paths(paths)),
            _tool_result(tcid2, json.dumps({"ok": True, "summary": "3 matches"})),
        ],
        response_text="done",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    _assert_cell_counts(state, 3)  # user + tool_group + assistant
    tg = state.committed_cells[1]
    assert tg.kind.value == "tool_group"
    assert len(tg.steps) == 2
    # Presentation must be TOOL_STEP, NOT FILE_LIST
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "tool_step", (
        f"Expected TOOL_STEP, got {pres_data.kind.value}"
    )
    assert tg.meta.get("file_list") is None, (
        "Multi-tool group should not carry file_list metadata"
    )


def test_resume_multi_tool_steps_ordered(tmp_path: Path):
    """All steps present and in original order after resume."""
    tcid1, tcid2 = "tc1", "tc2"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="inspect",
        assistant_text="",
        tool_calls=[
            _tool_call(tcid1, "list_files"),
            _tool_call(tcid2, "read_file"),
        ],
        tool_results=[
            _tool_result(tcid1, _transcript_paths(["a.py"])),
            _tool_result(tcid2, json.dumps({"ok": True, "summary": "42 lines"})),
        ],
        response_text="ok",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    tg = state.committed_cells[1]
    assert len(tg.steps) == 2
    assert tg.steps[0]["tool"] == "list_files"
    assert tg.steps[1]["tool"] == "read_file"
    assert tg.steps[0]["status"] == "success"
    assert tg.steps[1]["status"] == "success"


def test_resume_no_duplicate_cells(tmp_path: Path):
    """No duplicate cells or scroll items after resume."""
    tcid = "tc1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, _transcript_paths(["a.py"]))],
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    cell_ids = [c.cell_id for c in state.committed_cells]
    assert len(cell_ids) == len(set(cell_ids)), "Duplicate cell IDs"
    assert len(state.scrollback) == len(state.committed_cells)


def test_resume_legacy_no_presentation_metadata(tmp_path: Path):
    """Legacy sessions (plain user/assistant messages) load safely."""
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi there"},
    ]
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    _assert_cell_counts(state, 2)  # user + assistant
    assert state.committed_cells[0].kind.value == "user_task"
    assert state.committed_cells[1].kind.value == "assistant_response"


def test_resume_legacy_reconstructable_list_files(tmp_path: Path):
    """Legacy list_files data that can be reconstructed produces FILE_LIST cell."""
    tcid = "tc1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, _transcript_paths(["a.py", "b.py"]))],
        response_text="Two files.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    from xsimon.ui.presentation import read_cell_presentation

    tg = state.committed_cells[1]
    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "file_list"
    from xsimon.ui.file_list import read_file_list_observation

    obs = read_file_list_observation(tg)
    assert obs is not None
    assert len(obs.entries) == 2


def test_resume_file_list_unparseable_legacy_text(tmp_path: Path):
    """Unparseable legacy list_files text falls back to TOOL_STEP, not FILE_LIST."""
    tcid = "tc1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, "not valid json at all")],
        response_text="Failed.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    from xsimon.ui.presentation import read_cell_presentation

    tg = state.committed_cells[1]
    assert tg.meta.get("file_list") is None
    pres_data = read_cell_presentation(tg)
    # Without parseable observation the cell falls back to TOOL_STEP, not FILE_LIST
    assert pres_data.kind.value == "tool_step", (
        f"Expected tool_step, got {pres_data.kind.value}"
    )
    assert tg.steps[0].get("summary") == "data unavailable"
    assert tg.status.value == "success"


def test_resume_file_list_unparseable_legacy_json(tmp_path: Path):
    """Unparseable JSON (valid json but no paths) falls back to TOOL_STEP."""
    tcid = "tc1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, '{"ok": true}')],
        response_text="Failed.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    from xsimon.ui.presentation import read_cell_presentation

    tg = state.committed_cells[1]
    assert tg.meta.get("file_list") is None
    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "tool_step"
    assert tg.status.value == "success"


def test_resume_save_round_trip_idempotent(tmp_path: Path):
    """Save → resume → cells have presentation metadata (idempotent)."""
    from xsimon.session_runtime import SessionController

    tcid = "tc1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, _transcript_paths(["x.py"]))],
    )
    doc.working_context = list(doc.full_transcript)
    store = SessionStore(root=tmp_path / "sess", max_file_bytes=1_000_000)
    saved = store.save(doc)
    loaded = store.load(saved.session_id)
    controller2 = SessionController(store, loaded, autosave=False)
    pres, state, _msgs = _make_presentation()
    controller2.apply_to_ui(pres)

    _assert_cell_counts(state, 3)
    tg = state.committed_cells[1]
    assert tg.meta.get("presentation") is not None, "Missing stamped presentation"
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "file_list"


def test_resume_committed_immutability(tmp_path: Path):
    """Prove resumed committed cells are not mutated by later operations."""
    from copy import deepcopy

    from xsimon.ui.state import (
        append_assistant_fragment,
        finalize_assistant,
        reduce_event,
    )

    tcid = "tc1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, _transcript_paths(["a.py"]))],
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    # Baseline: all committed cells have terminal status
    for cell in state.committed_cells:
        assert cell.status.value not in ("active", "pending"), (
            f"Cell {cell.cell_id} has active status {cell.status.value}"
        )

    snapshot = deepcopy(state.committed_cells)

    # 1. Later active-cell streaming must not mutate committed cells
    append_assistant_fragment(state, "new streaming content")
    finalize_assistant(state)
    for i, original in enumerate(snapshot):
        restored = state.committed_cells[i]
        assert original.body == restored.body
        assert original.steps == restored.steps
        assert original.meta == restored.meta
        assert original.status == restored.status

    # 2. Unrelated reducer events must not mutate committed cells
    reduce_event(state, "model.requested", {"round": 1})
    reduce_event(state, "tool.started", {"tool": "read_file", "path": "x.py"})
    for i, original in enumerate(snapshot):
        restored = state.committed_cells[i]
        assert original.body == restored.body
        assert original.steps == restored.steps

    # 3. Source SessionDocument mutation after reconstruction must not
    #    affect already-reconstructed cells.
    original_content = doc.full_transcript[1].get("content", "")
    doc.full_transcript[1]["content"] = "MUTATED"
    for i, original in enumerate(snapshot):
        restored = state.committed_cells[i]
        assert original.body == restored.body
    doc.full_transcript[1]["content"] = original_content  # restore

    # 4. expanded is intentionally local mutable presentation state
    for i in range(len(snapshot)):
        state.committed_cells[i].expanded = True
        assert state.committed_cells[i].expanded is True
        # Each committed cell's status/body/steps/meta remain unchanged
        assert state.committed_cells[i].body == snapshot[i].body
    # Reset for next checks
    for c in state.committed_cells:
        c.expanded = False

    # 5. No unintended aliasing between cells (steps, meta are independent)
    for i in range(len(state.committed_cells)):
        for j in range(i + 1, len(state.committed_cells)):
            assert state.committed_cells[i].steps is not state.committed_cells[j].steps
            assert state.committed_cells[i].meta is not state.committed_cells[j].meta
            # Deep contents should also not be shared
            cell_i_steps = state.committed_cells[i].steps
            cell_j_steps = state.committed_cells[j].steps
            for si in cell_i_steps:
                for sj in cell_j_steps:
                    assert si is not sj


def test_resume_plain_mode_fallback(tmp_path: Path):
    """apply_to_ui with state=None uses legacy show_info."""
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
    ]
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)

    msgs: list[str] = []
    pres = type("MinPres", (), {"show_info": msgs.append, "state": None})()
    controller.apply_to_ui(pres)
    assert len(msgs) >= 1
    assert any("hello" in m for m in msgs) or any("hi" in m for m in msgs)


def test_resume_file_list_with_mutation_receipt(tmp_path: Path):
    """Resumed session with both transcript cells and mutation receipt cells."""
    tcid = "tc1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[_tool_result(tcid, _transcript_paths(["a.py"]))],
    )
    doc.working_context = list(doc.full_transcript)
    doc.mutation_receipts = [
        {"status": "applied", "operation": "edit", "path": "a.py", "lines_added": 1}
    ]
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    # 3 transcript cells + 1 mutation receipt cell
    assert len(state.committed_cells) >= 4
    edit_cell = state.committed_cells[3]
    assert edit_cell.kind.value == "edit_result"
    assert "Mutation" in (edit_cell.title or "")


def test_resume_reconstructs_completion_cell(tmp_path: Path):
    """Successful resumed session reconstructs COMPLETION with VERIFICATION presentation.

    Visible copy is the operator-facing label ``complete`` (not internal
    ``completion receipt`` terminology).
    """
    from xsimon.ui.cells import CellKind
    from xsimon.ui.presentation import PresentationKind, read_cell_presentation
    from xsimon.ui.renderables import format_cell

    tcid = "tc1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="list files",
        tool_calls=[_tool_call(tcid, "list_files")],
        tool_results=[
            _tool_result(
                tcid,
                json.dumps({"ok": True, "paths": ["a.py"], "count": 1, "total": 1}),
            )
        ],
        response_text="Found one file.",
    )
    doc.working_context = list(doc.full_transcript)
    doc.semantic_events = [
        {
            "sequence": 1,
            "timestamp": 1.0,
            "event_type": "agent.terminated",
            "safe_payload": {"reason": "COMPLETED"},
        }
    ]
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    completions = [c for c in state.committed_cells if c.kind is CellKind.COMPLETION]
    assert len(completions) == 1
    assert completions[0].kind is CellKind.COMPLETION
    assert read_cell_presentation(completions[0]).kind is PresentationKind.VERIFICATION
    text = format_cell(completions[0]).lower()
    assert "complete" in text
    assert "completion receipt" not in text

    # Cancelled terminate must not reconstruct COMPLETION
    doc2 = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc2.full_transcript = list(doc.full_transcript)
    doc2.working_context = list(doc.full_transcript)
    doc2.semantic_events = [
        {
            "event_type": "agent.terminated",
            "safe_payload": {"reason": "CANCELLED"},
        }
    ]
    controller2 = _make_controller(doc2, tmp_path)
    pres2, state2, _ = _make_presentation()
    controller2.apply_to_ui(pres2)
    assert not any(c.kind is CellKind.COMPLETION for c in state2.committed_cells)


def test_resume_tool_calls_without_results_not_empty_success(tmp_path: Path):
    """Assistant tool_calls with zero tool results must not become green empty timeline."""
    from xsimon.ui.cells import CellStatus
    from xsimon.ui.renderables import format_cell
    from xsimon.ui.symbols import get_symbols

    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = [
        {"role": "user", "content": "list"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "tc1",
                    "type": "function",
                    "function": {"name": "list_files", "arguments": "{}"},
                }
            ],
        },
        # No tool-role messages — interrupted / cancelled before results
    ]
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    groups = [c for c in state.committed_cells if c.kind.value == "tool_group"]
    assert len(groups) == 1
    cell = groups[0]
    assert cell.status is CellStatus.CANCELLED
    assert cell.steps
    assert all(s.get("status") == "cancelled" for s in cell.steps)
    head = format_cell(cell, unicode=True).splitlines()[0]
    sym = get_symbols(unicode=True)
    assert "cancelled" in head.lower()
    assert not head.startswith(sym.verified)


def test_resume_command_receipt(tmp_path: Path):
    """Command receipt creates a COMMAND_RUN cell after resume."""
    from xsimon.ui.renderables import format_cell

    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = [
        {"role": "user", "content": "run test"},
        {"role": "assistant", "content": "ok"},
    ]
    doc.working_context = list(doc.full_transcript)
    doc.command_receipts = [
        {"status": "completed", "argv": ["pytest", "test_x.py"], "exit_code": 0},
        {"status": "timed_out", "argv": ["sleep", "99"]},
        {"status": "denied", "argv": ["rm", "-rf", "/"]},
        {"status": "cancelled", "argv": ["sleep", "1"]},
    ]
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    cmd_cells = [c for c in state.committed_cells if c.kind.value == "command_run"]
    assert len(cmd_cells) == 4
    assert "pytest" in (cmd_cells[0].title or "")
    texts = [format_cell(c) for c in cmd_cells]
    heads = [t.splitlines()[0] for t in texts]
    # Success is carried by the ✓ mark and the exit code; see
    # test_command_outcomes_are_human_and_not_double_exit for why not the word.
    assert any("✓" in h and "exit 0" in h for h in heads)
    assert any("timed out" in h for h in heads)
    assert any("denied" in h for h in heads)
    assert any("cancelled" in h for h in heads)
    # No raw event-kind leakage or double exit labels
    for h in heads:
        assert "command." not in h
        assert h.count("exit") <= 1


def test_resume_validation_receipt(tmp_path: Path):
    """Validation receipt creates a VALIDATION_RESULT cell after resume."""
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = [
        {"role": "user", "content": "check"},
        {"role": "assistant", "content": "ok"},
    ]
    doc.working_context = list(doc.full_transcript)
    doc.validation_receipts = [{"result": "PASSED", "command": "pytest test_x.py"}]
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    val_cell = [c for c in state.committed_cells if c.kind.value == "validation_result"]
    assert len(val_cell) == 1
    assert val_cell[0].summary == "PASSED"


def test_resume_multi_tool_with_failed_list_files(tmp_path: Path):
    """Multi-tool group where list_files fails but other steps exist remains TOOL_STEP."""
    tcid1, tcid2 = "tc1", "tc2"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="inspect",
        assistant_text="",
        tool_calls=[
            _tool_call(tcid1, "list_files"),
            _tool_call(tcid2, "grep"),
        ],
        tool_results=[
            _tool_result(tcid1, _transcript_failed()),
            _tool_result(tcid2, json.dumps({"ok": True, "summary": "3 matches"})),
        ],
        response_text="partially done",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    from xsimon.ui.presentation import read_cell_presentation

    tg = state.committed_cells[1]
    pres_data = read_cell_presentation(tg)
    # Must remain TOOL_STEP (multi-tool group)
    assert pres_data.kind.value == "tool_step"
    assert len(tg.steps) == 2
    assert tg.steps[0]["status"] == "failed"


# ---------------------------------------------------------------------------
# Phase 3B-1 — Production resume of read_file FILE_CONTENT cells
# ---------------------------------------------------------------------------


def _transcript_read_success(
    content: str = "line1\nline2\nline3",
    *,
    path: str = "src/config.py",
    start_line: int = 1,
    end_line: int = 3,
    total_lines: int = 3,
    truncated: bool = False,
) -> str:
    return json.dumps({
        "ok": True,
        "path": path,
        "start_line": start_line,
        "end_line": end_line,
        "total_lines": total_lines,
        "content": content,
        "content_hash": "abc123",
        "truncated": truncated,
    })


def _transcript_read_failed(*, error: str = "not found", path: str = "missing.py") -> str:
    return json.dumps({"ok": False, "error": error, "path": path})


def _read_tool_call(tid: str, path: str) -> dict[str, Any]:
    return {
        "id": tid,
        "type": "function",
        "function": {"name": "read_file", "arguments": json.dumps({"path": path})},
    }


def test_resume_solo_read_file_restores_file_content(tmp_path: Path):
    """Solo successful read_file restores a FILE_CONTENT committed cell."""
    tcid = "tr1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="read file",
        tool_calls=[_read_tool_call(tcid, "src/config.py")],
        tool_results=[_tool_result(tcid, _transcript_read_success())],
        response_text="Done.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    _assert_cell_counts(state, 3)
    cells = state.committed_cells
    assert cells[0].kind.value == "user_task"
    tg = cells[1]
    assert tg.kind.value == "tool_group"
    assert len(tg.steps) == 1
    assert tg.steps[0]["tool"] == "read_file"
    assert tg.meta.get("file_content") is not None
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "file_content"
    assert "config.py" in (pres_data.path or pres_data.label or "")
    assert cells[2].kind.value == "assistant_response"


def test_resume_multi_tool_containing_read_file_stays_tool_step(tmp_path: Path):
    """Multi-tool group with read_file stays TOOL_STEP after resume."""
    tcid1, tcid2 = "tr1", "tr2"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="inspect",
        assistant_text="",
        tool_calls=[
            _read_tool_call(tcid1, "a.py"),
            _tool_call(tcid2, "grep"),
        ],
        tool_results=[
            _tool_result(tcid1, _transcript_read_success(path="a.py")),
            _tool_result(tcid2, json.dumps({"ok": True, "summary": "2 matches"})),
        ],
        response_text="ok",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    _assert_cell_counts(state, 3)
    tg = state.committed_cells[1]
    assert tg.kind.value == "tool_group"
    assert len(tg.steps) == 2
    assert tg.steps[0]["tool"] == "read_file"
    assert tg.steps[1]["tool"] == "grep"
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "tool_step"
    assert tg.meta.get("file_content") is None


def test_resume_unparseable_read_file_falls_to_tool_step(tmp_path: Path):
    """Unparseable legacy read_file falls back to TOOL_STEP, not FILE_CONTENT."""
    tcid = "tr1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="read file",
        tool_calls=[_read_tool_call(tcid, "x.py")],
        tool_results=[_tool_result(tcid, "not valid json at all")],
        response_text="Failed.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    from xsimon.ui.presentation import read_cell_presentation

    tg = state.committed_cells[1]
    assert tg.meta.get("file_content") is None
    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "tool_step"
    assert tg.steps[0].get("summary") == "data unavailable"


def test_resume_read_file_binary(tmp_path: Path):
    """Binary read_file result resumes as FILE_CONTENT with binary marker."""
    tcid = "tr1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="read bin",
        tool_calls=[_read_tool_call(tcid, "asset.bin")],
        tool_results=[_tool_result(
            tcid, _transcript_read_failed(error="Binary or non-text file: asset.bin")
        )],
        response_text="Cannot read.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    tg = state.committed_cells[1]
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "file_content"
    assert tg.status.value == "failed"


# ---------------------------------------------------------------------------
# Grep session helpers
# ---------------------------------------------------------------------------


def _transcript_grep_success(
    matches: list[dict],
    *,
    pattern: str = "TODO",
    search_mode: str = "content",
    count: int | None = None,
    omitted: int = 0,
    truncated: bool = False,
    skipped_files: int = 0,
) -> str:
    c = count if count is not None else len(matches)
    return json.dumps(
        {
            "ok": True,
            "matches": matches,
            "count": c,
            "omitted": omitted,
            "truncated": truncated,
            "pattern": pattern,
            "search_mode": search_mode,
            "skipped_files": skipped_files,
        }
    )


def _grep_tool_call(tid: str, *, pattern: str = "TODO", path: str = ".") -> dict[str, Any]:
    return {
        "id": tid,
        "type": "function",
        "function": {
            "name": "grep",
            "arguments": json.dumps({"pattern": pattern, "path": path}),
        },
    }


# ---------------------------------------------------------------------------
# Grep session reconstruction tests
# ---------------------------------------------------------------------------


def test_resume_solo_grep_restores_search_results(tmp_path: Path):
    """Successful solo grep restores a SEARCH_RESULTS committed cell."""
    tcid = "tr1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="search",
        tool_calls=[_grep_tool_call(tcid, pattern="def ")],
        tool_results=[
            _tool_result(
                tcid,
                _transcript_grep_success(
                    [{"path": "a.py", "line": 1, "text": "def foo():"}],
                    pattern="def ",
                ),
            )
        ],
        response_text="Done.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    _assert_cell_counts(state, 3)
    cells = state.committed_cells
    assert cells[0].kind.value == "user_task"
    tg = cells[1]
    assert tg.kind.value == "tool_group"
    assert len(tg.steps) == 1
    assert tg.steps[0]["tool"] == "grep"
    assert tg.meta.get("grep") is not None
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "search_results"
    assert pres_data.label == "1 match"
    assert cells[2].kind.value == "assistant_response"


def test_resume_solo_grep_no_match(tmp_path: Path):
    """Zero-match grep resumes as SEARCH_RESULTS with correct label."""
    tcid = "tr1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="search",
        tool_calls=[_grep_tool_call(tcid, pattern="ZZZ")],
        tool_results=[
            _tool_result(
                tcid,
                _transcript_grep_success([], pattern="ZZZ", count=0),
            )
        ],
        response_text="No matches.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    tg = state.committed_cells[1]
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "search_results"
    assert "no matches" in tg.summary


def test_resume_solo_grep_failed(tmp_path: Path):
    """Failed grep resumes as SEARCH_RESULTS with failed status."""
    tcid = "tr1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="search",
        tool_calls=[_grep_tool_call(tcid, pattern="[")],
        tool_results=[
            _tool_result(
                tcid,
                json.dumps(
                    {
                        "ok": False,
                        "error": "Invalid pattern",
                        "error_code": "invalid_pattern",
                        "tool": "grep",
                    }
                ),
            )
        ],
        response_text="Failed.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    tg = state.committed_cells[1]
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "search_results"
    assert tg.status.value == "failed"


def test_resume_solo_grep_truncated(tmp_path: Path):
    """Truncated grep resumes as SEARCH_RESULTS with truncation label."""
    tcid = "tr1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    matches = [{"path": f"f{i}.txt", "line": 1, "text": f"hit {i}"} for i in range(80)]
    doc.full_transcript = _transcript(
        user_text="search",
        tool_calls=[_grep_tool_call(tcid, pattern="hit")],
        tool_results=[
            _tool_result(
                tcid,
                _transcript_grep_success(
                    matches, pattern="hit", count=80, omitted=120, truncated=True
                ),
            )
        ],
        response_text="Done.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    tg = state.committed_cells[1]
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "search_results"
    assert "80 of 200" in pres_data.label


def test_resume_multi_tool_containing_grep_stays_tool_step(tmp_path: Path):
    """Multi-tool group with grep stays TOOL_STEP after resume."""
    tcid1, tcid2 = "tr1", "tr2"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="inspect",
        tool_calls=[
            _tool_call(tcid1, "list_files"),
            _grep_tool_call(tcid2, pattern="TODO"),
        ],
        tool_results=[
            _tool_result(tcid1, _transcript_paths(["a.py"])),
            _tool_result(
                tcid2,
                _transcript_grep_success(
                    [{"path": "a.py", "line": 1, "text": "TODO"}],
                    pattern="TODO",
                ),
            ),
        ],
        response_text="ok",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    _assert_cell_counts(state, 3)
    tg = state.committed_cells[1]
    assert tg.kind.value == "tool_group"
    assert len(tg.steps) == 2
    assert tg.steps[0]["tool"] == "list_files"
    assert tg.steps[1]["tool"] == "grep"
    from xsimon.ui.presentation import read_cell_presentation

    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "tool_step"
    assert tg.meta.get("grep") is None


def test_resume_unparseable_grep_falls_to_tool_step(tmp_path: Path):
    """Unparseable legacy grep falls back to TOOL_STEP, not SEARCH_RESULTS."""
    tcid = "tr1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="search",
        tool_calls=[_grep_tool_call(tcid, pattern="x")],
        tool_results=[_tool_result(tcid, "not valid json at all")],
        response_text="Failed.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    from xsimon.ui.presentation import read_cell_presentation

    tg = state.committed_cells[1]
    assert tg.meta.get("grep") is None
    pres_data = read_cell_presentation(tg)
    assert pres_data.kind.value == "tool_step"
    assert tg.steps[0].get("summary") == "data unavailable"


def test_resume_grep_preserves_match_details(tmp_path: Path):
    """Paths, lines, and text are preserved after resume."""
    tcid = "tr1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="search",
        tool_calls=[_grep_tool_call(tcid, pattern="import")],
        tool_results=[
            _tool_result(
                tcid,
                _transcript_grep_success(
                    [
                        {"path": "src/a.py", "line": 1, "text": "import os"},
                        {"path": "src/b.py", "line": 3, "text": "import sys"},
                    ],
                    pattern="import",
                    count=2,
                ),
            )
        ],
        response_text="Done.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    tg = state.committed_cells[1]
    gr_meta = tg.meta.get("grep")
    assert gr_meta is not None
    matches = gr_meta.get("matches", [])
    assert len(matches) == 2
    assert matches[0]["path"] == "src/a.py"
    assert matches[0]["line"] == 1
    assert matches[0]["text"] == "import os"
    assert matches[1]["path"] == "src/b.py"
    assert matches[1]["line"] == 3
    assert matches[1]["text"] == "import sys"


def test_resume_grep_source_mutation_does_not_affect_reconstructed(tmp_path: Path):
    """Mutating source doc after reconstruction must not change cells."""
    tcid = "tr1"
    doc = create_session(workspace_path="/tmp/ws", workspace_identity="i")
    doc.full_transcript = _transcript(
        user_text="search",
        tool_calls=[_grep_tool_call(tcid, pattern="TODO")],
        tool_results=[
            _tool_result(
                tcid,
                _transcript_grep_success(
                    [{"path": "a.py", "line": 1, "text": "TODO"}],
                    pattern="TODO",
                ),
            )
        ],
        response_text="Done.",
    )
    doc.working_context = list(doc.full_transcript)
    controller = _make_controller(doc, tmp_path)
    pres, state, _msgs = _make_presentation()
    controller.apply_to_ui(pres)

    tg = state.committed_cells[1]
    original_steps = [dict(s) for s in tg.steps]
    original_meta = dict(tg.meta.get("grep") or {})

    # Mutate source doc
    doc.full_transcript.append({"role": "user", "content": "new message"})

    # Reconstructed cells must not change
    assert tg.steps == original_steps
    assert dict(tg.meta.get("grep") or {}) == original_meta
