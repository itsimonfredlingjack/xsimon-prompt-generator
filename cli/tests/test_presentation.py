"""Phase 2 semantic presentation model and renderer dispatch tests."""

from __future__ import annotations

from xsimon.ui.cell_renderers import RENDERER_REGISTRY, resolve_renderer
from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.file_content import FileReadObservation
from xsimon.ui.presentation import (
    PRESENTATION_SCHEMA_VERSION,
    CellPresentation,
    ContentSource,
    PresentationKind,
    build_presentation,
    cell_from_plain_dict,
    infer_presentation_kind,
    read_cell_presentation,
    stamp_cell_presentation,
)
from xsimon.ui.renderables import format_cell, format_cell_fragments, fragments_to_text
from xsimon.ui.state import (
    UIState,
    append_assistant_fragment,
    append_user_task,
    finalize_assistant,
    reduce_event,
)


def test_presentation_round_trip_serialization():
    pres = CellPresentation(
        kind=PresentationKind.DIFF,
        title="a.py",
        path="src/a.py",
        source=ContentSource.TOOL,
        status="success",
        language="python",
        line_start=1,
        line_end=40,
        command="pytest -q",
        exit_code=0,
        duration_ms=120.5,
        provenance="edit_file",
    )
    raw = pres.to_dict()
    assert raw["kind"] == "diff"
    assert raw["schema_version"] == PRESENTATION_SCHEMA_VERSION
    restored = CellPresentation.from_dict(raw)
    assert restored is not None
    assert restored.kind is PresentationKind.DIFF
    assert restored.path == "src/a.py"
    assert restored.exit_code == 0
    assert restored.duration_ms == 120.5
    assert restored.source is ContentSource.TOOL


def test_presentation_dict_rejects_unknown_kind():
    assert CellPresentation.from_dict({"kind": "not_a_real_kind"}) is None


def test_infer_presentation_kinds_from_structural_cells():
    cases = [
        (CellKind.USER_TASK, {}, PresentationKind.USER_TASK),
        (CellKind.ASSISTANT_RESPONSE, {}, PresentationKind.ASSISTANT_TEXT),
        (CellKind.ASSISTANT_RESPONSE, {"language": "python"}, PresentationKind.CODE),
        (CellKind.ERROR, {}, PresentationKind.ERROR),
        (CellKind.VALIDATION_RESULT, {}, PresentationKind.VERIFICATION),
        (CellKind.SYSTEM_NOTICE, {}, PresentationKind.WARNING),
        (CellKind.COMMAND_PREVIEW, {}, PresentationKind.COMMAND),
    ]
    for kind, meta, expected in cases:
        cell = make_cell(kind, meta=meta, status=CellStatus.SUCCESS)
        assert infer_presentation_kind(cell) is expected


def test_infer_tool_group_specializations():
    fl_meta = {
        "entries": ["a.py"],
        "displayed_count": 1,
        "total_count": 1,
        "scope": ".",
    }
    list_cell = make_cell(
        CellKind.TOOL_GROUP,
        status=CellStatus.SUCCESS,
        meta={"file_list": fl_meta},
    )
    list_cell.steps = [{"tool": "list_files", "label": "list", "status": "success"}]
    assert infer_presentation_kind(list_cell) is PresentationKind.FILE_LIST

    read_cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    read_cell.steps = [{"tool": "read_file", "label": "read a.py", "status": "success"}]
    read_cell.meta["file_content"] = FileReadObservation(
        path="a.py", start_line=1, end_line=10, total_lines=10, content="x\n"
    ).to_meta()
    assert infer_presentation_kind(read_cell) is PresentationKind.FILE_CONTENT

    grep_cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    grep_cell.steps = [{"tool": "grep", "label": "grep x", "status": "success"}]
    assert infer_presentation_kind(grep_cell) is PresentationKind.TOOL_STEP


def test_infer_tool_group_list_files_without_meta_falls_back():
    """A solo list_files step without file_list meta becomes TOOL_STEP, not FILE_LIST."""
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    cell.steps = [
        {"tool": "list_files", "label": "list", "status": "success", "summary": "data unavailable"},
    ]
    assert infer_presentation_kind(cell) is not PresentationKind.FILE_LIST
    assert infer_presentation_kind(cell) is PresentationKind.TOOL_STEP


def test_infer_diff_and_command_output():
    edit = make_cell(CellKind.EDIT_PREVIEW, title="a.py", status=CellStatus.ACTIVE)
    edit.details = "+ added\n- removed"
    assert infer_presentation_kind(edit) is PresentationKind.DIFF

    cmd = make_cell(CellKind.COMMAND_RUN, title="pytest -q", status=CellStatus.SUCCESS)
    cmd.stdout = "ok\n"
    assert infer_presentation_kind(cmd) is PresentationKind.COMMAND_OUTPUT


def test_renderer_dispatch_is_deterministic():
    for kind in PresentationKind:
        r1 = resolve_renderer(kind)
        r2 = resolve_renderer(kind)
        assert r1 is r2
    assert resolve_renderer(PresentationKind.ERROR) is RENDERER_REGISTRY[PresentationKind.ERROR]


def test_dispatch_renders_without_presentation_markup_in_cell():
    cell = make_cell(
        CellKind.EDIT_PREVIEW,
        title="a.py",
        status=CellStatus.ACTIVE,
    )
    cell.details = "+ line\n- old"
    text = format_cell(cell)
    assert "class:" not in cell.body
    assert "proposed edit" in text
    assert "[+]" in text


def test_explicit_presentation_metadata_overrides_inference():
    cell = make_cell(CellKind.ASSISTANT_RESPONSE, body="plain", status=CellStatus.SUCCESS)
    cell.meta["presentation"] = {
        "kind": "code",
        "language": "rust",
        "title": "snippet",
        "source": "model",
        "schema_version": PRESENTATION_SCHEMA_VERSION,
    }
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.CODE
    text = format_cell(cell)
    assert "code · rust" in text


def test_old_session_cell_without_metadata_still_renders():
    legacy = make_cell(
        CellKind.TOOL_GROUP,
        title="grep",
        summary="3 matches",
        status=CellStatus.SUCCESS,
    )
    legacy.steps = [
        {"tool": "grep", "label": 'grep "auth"', "status": "success", "summary": "3 matches"}
    ]
    assert "presentation" not in legacy.meta
    text = format_cell(legacy)
    assert "1 tool · grep" in text
    assert "tool timeline" not in text
    assert "grep" in text


def test_cell_from_plain_dict_stamps_presentation():
    raw = {
        "cell_id": "abc123",
        "kind": "error",
        "status": "failed",
        "body": "boom",
        "meta": {},
    }
    cell = cell_from_plain_dict(raw)
    assert cell.kind is CellKind.ERROR
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.ERROR
    assert cell.meta["presentation"]["kind"] == "error"


def test_commit_stamps_presentation_metadata():
    s = UIState()
    append_user_task(s, "hello")
    cell = s.committed_cells[0]
    assert cell.meta.get("presentation", {}).get("kind") == "user_task"


def test_active_streaming_does_not_mutate_committed_cells():
    s = UIState()
    append_user_task(s, "task one")
    committed = s.committed_cells[0]
    committed_rev = committed.revision
    committed_body = committed.body
    append_assistant_fragment(s, "Hel")
    append_assistant_fragment(s, "lo")
    assert s.committed_cells[0] is committed
    assert committed.revision == committed_rev
    assert committed.body == committed_body
    assert s.active_cell is not None
    assert s.active_cell.body == "Hello"
    finalize_assistant(s)
    assert s.active_cell is None
    assert len(s.committed_cells) == 2


def test_expand_state_is_presentation_not_in_presentation_metadata():
    cell = make_cell(CellKind.COMMAND_RUN, title="ls", status=CellStatus.SUCCESS, expandable=True)
    cell.stdout = "a\nb\n"
    cell.expanded = True
    stamp_cell_presentation(cell)
    read_cell_presentation(cell)
    assert "expanded" not in cell.meta["presentation"]
    text = format_cell(cell)
    assert "a" in text and "b" in text


def test_fragment_plain_parity_after_dispatch():
    cell = make_cell(
        CellKind.ASSISTANT_RESPONSE,
        body="Hello\nworld",
        status=CellStatus.SUCCESS,
    )
    plain = format_cell(cell)
    frags = format_cell_fragments(cell)
    assert fragments_to_text(frags) == plain


def test_reduce_event_tool_path_infers_file_content_on_active_cell():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "a.py"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    assert s.active_cell is not None
    pres = read_cell_presentation(s.active_cell)
    assert pres.kind is PresentationKind.FILE_CONTENT
    assert pres.provenance == "read_file"


def test_read_file_solo_specializes_to_file_content():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "src/config.py"})
    reduce_event(
        s,
        "tool.completed",
        {
            "tool": "read_file",
            "path": "src/config.py",
            "summary": "Read src/config.py lines 1-42/42",
            "start_line": 1,
            "end_line": 42,
            "total_lines": 42,
            "content": "line1\nline2\nline3",
            "truncated": False,
        },
    )
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    groups = [c for c in s.committed_cells if c.kind is CellKind.TOOL_GROUP]
    assert len(groups) == 1
    cell = groups[0]
    assert cell.meta.get("file_content") is not None
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.FILE_CONTENT
    assert pres.provenance == "read_file"
    assert pres.path == "src/config.py"


def test_read_file_file_content_renders_text():
    from xsimon.ui.file_content import FileReadObservation, cell_from_file_read_observation
    from xsimon.ui.renderables import format_cell

    obs = FileReadObservation(
        path="src/config.py",
        start_line=1,
        end_line=5,
        total_lines=5,
        returned_lines=3,
        content="line one\nline two\nline three",
    )
    cell = cell_from_file_read_observation(obs)
    text = format_cell(cell, unicode=True)
    assert "read_file" in text
    assert "src/config.py" in text
    assert "│ line one" in text or "| line one" in text
    assert "line three" in text


def test_read_file_empty_file():
    from xsimon.ui.file_content import FileReadObservation, cell_from_file_read_observation
    from xsimon.ui.renderables import format_cell

    obs = FileReadObservation(path="empty.txt", total_lines=0, end_line=0)
    cell = cell_from_file_read_observation(obs)
    text = format_cell(cell)
    assert "empty file" in text
    assert "│" not in text


def test_read_file_failed():
    from xsimon.ui.file_content import FileReadObservation, cell_from_file_read_observation
    from xsimon.ui.renderables import format_cell

    obs = FileReadObservation(path="missing.py", failed=True, error="not found")
    cell = cell_from_file_read_observation(obs)
    text = format_cell(cell)
    assert "not found" in text or "failed" in text


def test_read_file_ascii_rendering():
    from xsimon.ui.file_content import FileReadObservation, cell_from_file_read_observation
    from xsimon.ui.renderables import format_cell

    obs = FileReadObservation(
        path="a.txt",
        start_line=1,
        end_line=2,
        total_lines=2,
        returned_lines=2,
        content="hello\nworld",
    )
    text = format_cell(cell_from_file_read_observation(obs), unicode=False)
    assert "| hello" in text
    assert "│" not in text


def test_read_file_tool_provenance():
    from xsimon.ui.file_content import FileReadObservation, cell_from_file_read_observation

    obs = FileReadObservation(path="a.py", start_line=1, end_line=10, total_lines=10, content="x\n")
    cell = cell_from_file_read_observation(obs)
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.FILE_CONTENT
    assert pres.provenance == "read_file"
    assert pres.source.value == "tool"


def test_read_file_without_file_content_meta_falls_to_tool_step():
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    cell.steps = [
        {"tool": "read_file", "label": "read", "status": "success", "summary": "data unavailable"},
    ]
    assert infer_presentation_kind(cell) is not PresentationKind.FILE_CONTENT
    assert infer_presentation_kind(cell) is PresentationKind.TOOL_STEP


def test_multi_tool_group_containing_read_file_remains_tool_timeline():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "a.py"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "TODO"})
    reduce_event(s, "tool.completed", {"tool": "grep", "summary": "3 matches"})
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    groups = [c for c in s.committed_cells if c.kind is CellKind.TOOL_GROUP]
    assert len(groups) == 1
    cell = groups[0]
    assert [st["tool"] for st in cell.steps] == ["read_file", "grep"]
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP
    text = format_cell_fragments(cell)
    combined = "".join(s for _, s in text)
    assert "read_file" in combined
    assert "grep" in combined


def test_model_vs_tool_source_in_presentation():
    asst = make_cell(CellKind.ASSISTANT_RESPONSE, body="hi", status=CellStatus.SUCCESS)
    pres_a = build_presentation(asst)
    assert pres_a.source is ContentSource.MODEL

    tool = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    tool.steps = [{"tool": "grep", "status": "success"}]
    pres_t = build_presentation(tool)
    assert pres_t.source is ContentSource.TOOL
