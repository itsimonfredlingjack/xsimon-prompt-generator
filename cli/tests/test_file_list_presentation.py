"""Phase 3A: list_files FILE_LIST presentation, rendering, and duplicate suppression."""

from __future__ import annotations

import json

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.file_list import (
    FileListObservation,
    cell_from_file_list_observation,
    enrich_list_files_event,
    is_concise_interpretation,
    is_duplicate_file_list_prose,
    reconstruct_file_list_cell_from_transcript,
)
from xsimon.ui.presentation import (
    PresentationKind,
    cell_from_plain_dict,
    read_cell_presentation,
)
from xsimon.ui.renderables import format_cell, format_cell_fragments, fragments_to_text
from xsimon.ui.state import (
    UIState,
    append_assistant_fragment,
    finalize_assistant,
    reduce_event,
)


def _last_work_cell(state: UIState):
    for c in reversed(state.committed_cells):
        if c.kind is not CellKind.COMPLETION:
            return c
    return None



def _obs(
  entries: list[str],
  *,
  total: int | None = None,
  truncated: bool = False,
  scope: str = ".",
) -> FileListObservation:
    shown = len(entries)
    return FileListObservation(
        scope=scope,
        entries=entries,
        displayed_count=shown,
        total_count=total if total is not None else shown,
        truncated=truncated,
    )


def test_small_file_list_renders_tree():
    obs = _obs([".bashrc", ".profile", "README.md"])
    cell = cell_from_file_list_observation(obs)
    text = format_cell(cell, unicode=True)
    assert "list_files · 3 files" in text
    assert "files · ~" in text
    assert "├── .bashrc" in text
    assert "└── README.md" in text
    assert "`" not in text


def test_empty_file_list():
    obs = FileListObservation(scope=".", displayed_count=0, total_count=0)
    cell = cell_from_file_list_observation(obs)
    text = format_cell(cell)
    assert "no files found" in text
    assert "├──" not in text


def test_one_item_file_list():
    obs = _obs(["only.txt"])
    cell = cell_from_file_list_observation(obs)
    text = format_cell(cell, unicode=True)
    assert "1 file" in text
    assert "└── only.txt" in text


def test_large_truncated_collapsed():
    entries = [f"f{i:04d}.txt" for i in range(49)]
    obs = _obs(entries, total=44242, truncated=True)
    cell = cell_from_file_list_observation(obs)
    cell.expanded = False
    text = format_cell(cell)
    assert "49 of 44,242 files shown" in text
    assert "collapsed · Ctrl+X E to expand" in text
    assert "f0000.txt" not in text


def test_large_truncated_expanded():
    entries = [f"f{i:04d}.txt" for i in range(49)]
    obs = _obs(entries, total=44242, truncated=True)
    cell = cell_from_file_list_observation(obs)
    cell.expanded = True
    text = format_cell(cell)
    assert "f0000.txt" in text
    assert "collapsed" not in text


def test_ascii_tree_rendering():
    obs = _obs(["a.txt", "b.txt"])
    cell = cell_from_file_list_observation(obs)
    text = format_cell(cell, unicode=False)
    assert "|-- a.txt" in text
    assert "`-- b.txt" in text
    assert "├──" not in text


def test_compact_density_still_renders_header():
    obs = _obs(["x.txt"])
    cell = cell_from_file_list_observation(obs)
    text = format_cell(cell, density="compact")
    assert "list_files" in text
    assert "x.txt" in text


def test_failed_list_files_not_success_cell():
    obs = FileListObservation(scope=".", failed=True, error="outside workspace")
    cell = cell_from_file_list_observation(obs)
    text = format_cell(cell, unicode=True)
    assert "list_files · failed" in text
    assert "outside workspace" in text
    assert "files · ~" not in text
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.FILE_LIST
    assert pres.source.value == "tool"


def test_tool_provenance_in_presentation():
    obs = _obs(["a.py"])
    cell = cell_from_file_list_observation(obs)
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.FILE_LIST
    assert pres.provenance == "list_files"
    assert pres.source.value == "tool"


def test_legacy_cell_without_explicit_presentation_meta():
    cell = make_cell(CellKind.TOOL_GROUP, title="Inspecting", status=CellStatus.SUCCESS)
    cell.steps = [{"tool": "list_files", "label": "list", "status": "success"}]
    cell.meta["file_list"] = _obs(["legacy.txt"]).to_meta()
    cell.title = "inspect workspace"
    text = format_cell(cell)
    assert "list_files" in text
    assert "legacy.txt" in text


def test_session_cell_round_trip():
    obs = _obs(["persisted.txt", "other.txt"])
    cell = cell_from_file_list_observation(obs)
    restored = cell_from_plain_dict(cell.to_plain_dict())
    assert restored.meta.get("file_list", {}).get("entries") == ["persisted.txt", "other.txt"]
    assert "persisted.txt" in format_cell(restored)


def test_resume_from_transcript_tool_message():
    payload = {
        "ok": True,
        "paths": ["a.txt", "b.txt"],
        "count": 2,
        "total": 2,
        "truncated": False,
    }
    tool_msg = {"role": "tool", "content": json.dumps(payload)}
    cell = reconstruct_file_list_cell_from_transcript(tool_msg, assistant_args={"path": "."})
    assert cell is not None
    text = format_cell(cell)
    assert "a.txt" in text and "b.txt" in text


def test_enrich_list_files_event_from_model_content():
    payload = json.dumps(
        {"ok": True, "paths": ["x"], "count": 1, "total": 1, "truncated": False}
    )
    data = enrich_list_files_event(payload, scope="src", duration=0.5)
    assert data["paths"] == ["x"]
    assert data["scope"] == "src"
    assert data["count"] == 1


def test_reduce_event_list_files_attaches_semantics():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "list_files", "path": "."})
    reduce_event(
        s,
        "tool.completed",
        {
            "tool": "list_files",
            "summary": "Listed 2 of 2 files",
            "paths": ["a.txt", "b.txt"],
            "count": 2,
            "total": 2,
            "truncated": False,
            "scope": ".",
        },
    )
    assert s.active_cell is not None
    assert s.active_cell.meta.get("file_list", {}).get("entries") == ["a.txt", "b.txt"]


def test_duplicate_assistant_suppressed():
    s = UIState()
    reduce_event(
        s,
        "tool.completed",
        {
            "tool": "list_files",
            "paths": [".bashrc", ".profile"],
            "count": 2,
            "total": 2,
            "scope": ".",
        },
    )
    s.active_cell.finalize(status=CellStatus.SUCCESS)
    s.commit_cell(s.active_cell)
    s.active_cell = None
    append_assistant_fragment(s, "- `.bashrc`\n- `.profile`")
    finalize_assistant(s)
    assert s.active_cell is None
    assert not any(
        c.kind is CellKind.ASSISTANT_RESPONSE and ".bashrc" in (c.body or "")
        for c in s.committed_cells
    )


def test_concise_assistant_interpretation_kept():
    s = UIState()
    reduce_event(
        s,
        "tool.completed",
        {
            "tool": "list_files",
            "paths": ["a.txt", "b.txt"],
            "count": 2,
            "total": 2,
            "scope": ".",
        },
    )
    s.active_cell.finalize(status=CellStatus.SUCCESS)
    s.commit_cell(s.active_cell)
    s.active_cell = None
    body = "Found 2 files in the current directory."
    append_assistant_fragment(s, body)
    finalize_assistant(s)
    assert any(
        c.kind is CellKind.ASSISTANT_RESPONSE and body in (c.body or "")
        for c in s.committed_cells
    )


def test_duplicate_detection_helpers():
    obs = _obs([".bashrc", ".profile", ".gitconfig"])
    prose = "- `.bashrc`\n- `.profile`\n- `.gitconfig`"
    assert is_duplicate_file_list_prose(prose, obs)
    assert is_concise_interpretation("Found 3 files in ~.", obs)


def test_committed_cell_immutable_during_stream():
    s = UIState()
    reduce_event(
        s,
        "tool.completed",
        {"tool": "list_files", "paths": ["a.txt"], "count": 1, "total": 1, "scope": "."},
    )
    committed = s.committed_cells  # not committed yet - still active
    s.active_cell.finalize(status=CellStatus.SUCCESS)
    s.commit_cell(s.active_cell)
    s.active_cell = None
    committed = s.committed_cells[0]
    rev = committed.revision
    entries = list(committed.meta["file_list"]["entries"])
    append_assistant_fragment(s, "extra")
    assert committed.revision == rev
    assert committed.meta["file_list"]["entries"] == entries


def test_fragment_plain_parity_file_list():
    obs = _obs(["z.txt", "y.txt"])
    cell = cell_from_file_list_observation(obs)
    plain = format_cell(cell)
    frags = format_cell_fragments(cell)
    assert fragments_to_text(frags) == plain


# --- Root defect: single-tool specialization vs multi-tool timeline boundary ---


def test_solo_successful_list_files_specializes_to_file_list():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "list_files", "path": "."})
    reduce_event(
        s,
        "tool.completed",
        {
            "tool": "list_files",
            "paths": [f"f{i}.txt" for i in range(8)],
            "count": 8,
            "total": 8,
            "scope": ".",
        },
    )
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    groups = [c for c in s.committed_cells if c.kind is CellKind.TOOL_GROUP]
    assert len(groups) == 1
    pres = read_cell_presentation(groups[0])
    assert pres.kind is PresentationKind.FILE_LIST


def test_solo_failed_list_files_stays_failed_file_list_presentation():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "list_files", "path": "restricted"})
    reduce_event(
        s,
        "tool.failed",
        {"tool": "list_files", "scope": "restricted", "summary": "outside workspace"},
    )
    assert s.active_cell is None
    cell = _last_work_cell(s)
    assert cell.status is CellStatus.FAILED
    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.FILE_LIST
    text = format_cell(cell)
    assert "list_files · failed" in text
    assert "outside workspace" in text


def test_multi_tool_group_containing_list_files_remains_tool_timeline():
    """Root-defect regression: list_files inside a multi-step group must
    never hijack the whole cell into a FILE_LIST specialization — every
    step stays visible, ordered, and the presentation kind stays TOOL_STEP.
    """
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "list_files", "path": "."})
    reduce_event(
        s,
        "tool.completed",
        {
            "tool": "list_files",
            "summary": "8 files",
            "paths": [f"f{i}.txt" for i in range(8)],
            "count": 8,
            "total": 8,
            "scope": ".",
        },
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "TODO"})
    reduce_event(s, "tool.completed", {"tool": "grep", "summary": "3 matches"})
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "src/config.py"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    reduce_event(s, "agent.terminated", {"reason": "completed"})

    groups = [c for c in s.committed_cells if c.kind is CellKind.TOOL_GROUP]
    assert len(groups) == 1  # no duplicate committed cells
    cell = groups[0]
    assert [st["tool"] for st in cell.steps] == ["list_files", "grep", "read_file"]

    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP

    # list_files keeps its own structured count label at the step level...
    assert "8 files" in str(cell.steps[0].get("label") or "")
    # ...but no FILE_LIST cell-level semantics leak onto the shared group.
    assert "file_list" not in cell.meta

    text = format_cell(cell)
    assert "list_files" in text
    assert "grep" in text
    assert "read_file" in text


def test_multi_tool_group_containing_failed_list_files_remains_tool_timeline():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "a.py"})
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    reduce_event(s, "tool.started", {"tool": "list_files", "path": "restricted"})
    reduce_event(
        s,
        "tool.failed",
        {"tool": "list_files", "scope": "restricted", "summary": "outside workspace"},
    )

    assert s.active_cell is None
    groups = [c for c in s.committed_cells if c.kind is CellKind.TOOL_GROUP]
    assert len(groups) == 1  # not converted into a standalone error cell
    cell = groups[0]
    assert [st["tool"] for st in cell.steps] == ["read_file", "list_files"]
    assert cell.steps[0]["status"] == "success"  # earlier step untouched
    assert cell.steps[1]["status"] == "failed"

    pres = read_cell_presentation(cell)
    assert pres.kind is PresentationKind.TOOL_STEP
    text = format_cell(cell)
    assert "read_file" in text
    assert "list_files" in text


def test_active_multi_tool_group_stays_tool_step_while_streaming():
    """Presentation must be re-derived live, not frozen at the moment
    list_files completes — adding a later step must flip a still-active
    (uncommitted) cell from FILE_LIST back to a generic TOOL_STEP timeline.
    """
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "list_files", "path": "."})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "list_files", "paths": ["a.txt"], "count": 1, "total": 1, "scope": "."},
    )
    # Solo (so far): specializes to FILE_LIST while still active.
    assert read_cell_presentation(s.active_cell).kind is PresentationKind.FILE_LIST

    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "x"})
    assert s.active_cell is not None
    assert len(s.active_cell.steps) == 2
    # Re-inferred live: now a generic multi-tool timeline.
    assert read_cell_presentation(s.active_cell).kind is PresentationKind.TOOL_STEP


def test_multi_tool_group_session_round_trip_stays_tool_step():
    """A multi-tool group's TOOL_STEP presentation (and per-step file_list
    label) must survive a plain-dict session round trip without ever being
    reconstructed as a specialized FILE_LIST cell.
    """
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "list_files", "path": "."})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "list_files", "paths": ["a.txt", "b.txt"], "count": 2, "total": 2, "scope": "."},
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "x"})
    reduce_event(s, "tool.completed", {"tool": "grep", "summary": "1 match"})
    reduce_event(s, "agent.terminated", {"reason": "completed"})

    cell = _last_work_cell(s)
    assert "file_list" not in cell.meta
    restored = cell_from_plain_dict(cell.to_plain_dict())
    assert [st["tool"] for st in restored.steps] == ["list_files", "grep"]
    pres = read_cell_presentation(restored)
    assert pres.kind is PresentationKind.TOOL_STEP


def test_committed_multi_tool_cell_immutable_after_commit():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "list_files", "path": "."})
    reduce_event(
        s,
        "tool.completed",
        {"tool": "list_files", "paths": ["a.txt", "b.txt"], "count": 2, "total": 2, "scope": "."},
    )
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "x"})
    reduce_event(s, "tool.completed", {"tool": "grep", "summary": "1 match"})
    reduce_event(s, "agent.terminated", {"reason": "completed"})

    cell = _last_work_cell(s)
    rev = cell.revision
    steps_snapshot = [dict(st) for st in cell.steps]
    append_assistant_fragment(s, "more text")
    assert cell.revision == rev
    assert cell.steps == steps_snapshot
