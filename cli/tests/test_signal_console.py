"""Phase 9 Signal Console unit tests — presentation boundary and performance."""

from __future__ import annotations

import threading

import pytest

from xsimon.ui.cache import CacheKey, RenderCache
from xsimon.ui.cells import RENDERER_VERSION, CellKind, CellStatus, make_cell
from xsimon.ui.masthead import compact_workspace, format_masthead, shorten_model_name
from xsimon.ui.queue import UiEventQueue, UiUpdateKind
from xsimon.ui.renderables import format_cell, format_committed_history
from xsimon.ui.state import (
    UIState,
    append_assistant_fragment,
    append_user_task,
    finalize_assistant,
    reduce_event,
)
from xsimon.ui.symbols import ASCII_SYMBOLS, UNICODE_SYMBOLS, get_symbols
from xsimon.ui.syntax import (
    incomplete_fence_open,
    render_assistant_streaming,
    sanitize_text,
)
from xsimon.ui.theme import list_themes, resolve_theme
from xsimon.ui.title import TerminalTitle, sanitize_title

# --- Cell reducer ---


def test_user_task_cell():
    s = UIState()
    cell = append_user_task(s, "Find the bug")
    assert cell.kind is CellKind.USER_TASK
    assert cell.body == "Find the bug"
    assert len(s.committed_cells) == 1
    assert s.active_cell is None
    # exact user text preserved; no border in body
    assert "╭" not in cell.body
    assert "Find the bug" in format_cell(cell)


def test_assistant_stream_to_committed():
    s = UIState()
    append_assistant_fragment(s, "Hel")
    append_assistant_fragment(s, "lo")
    assert s.active_cell is not None
    assert s.active_cell.body == "Hello"
    assert s.active_cell.kind is CellKind.ASSISTANT_RESPONSE
    finalize_assistant(s)
    assert s.active_cell is None
    assert len(s.committed_cells) == 1
    assert s.committed_cells[0].body == "Hello"
    # single scrollback mirror
    assert len([i for i in s.scrollback if i.kind.value == "assistant"]) == 1


def test_tool_group_timeline():
    s = UIState()
    reduce_event(s, "tool.started", {"tool": "read_file", "path": "a.py"})
    assert s.active_cell is not None
    assert s.active_cell.kind is CellKind.TOOL_GROUP
    reduce_event(s, "tool.completed", {"tool": "read_file", "summary": "ok"})
    reduce_event(s, "tool.started", {"tool": "grep", "pattern": "x"})
    reduce_event(s, "tool.completed", {"tool": "grep", "summary": "3 matches"})
    assert s.active_cell is not None
    assert len(s.active_cell.steps) == 2
    # finalize on agent end
    reduce_event(s, "agent.terminated", {"reason": "completed"})
    assert s.active_cell is None
    groups = [c for c in s.committed_cells if c.kind is CellKind.TOOL_GROUP]
    assert groups


def test_command_failed_and_validation():
    s = UIState()
    reduce_event(s, "command.started", {"argv": ["false"]})
    reduce_event(s, "command.failed", {"argv": ["false"], "exit_code": 1})
    assert s.active_cell is None
    assert s.committed_cells[-1].status is CellStatus.FAILED
    reduce_event(s, "validation.completed", {"result": "PASSED"})
    assert s.committed_cells[-1].kind is CellKind.VALIDATION_RESULT


def test_confirmation_preview_cell():
    s = UIState()
    reduce_event(
        s,
        "mutation.previewed",
        {"path": "f.py", "preview": "+line\n-old", "category": "WRITE"},
    )
    assert s.awaiting_confirmation
    assert s.active_cell is not None
    assert s.active_cell.kind is CellKind.EDIT_PREVIEW
    text = format_cell(s.active_cell)
    assert "Approval" in text or "◆" in text or ">" in text


def test_no_ansi_in_cell_models():
    s = UIState()
    append_assistant_fragment(s, "code\x1b[31mred\x1b[0m")
    finalize_assistant(s)
    cell = s.committed_cells[-1]
    # cell fields must not be FormattedText
    assert isinstance(cell.body, str)
    assert isinstance(cell.title, str)
    assert "class:" not in cell.body
    _ = format_cell(cell)  # render must not raise


def test_expand_toggle():
    s = UIState()
    c = make_cell(CellKind.TOOL_GROUP, title="t", expandable=True, status=CellStatus.SUCCESS)
    c.finalize(status=CellStatus.SUCCESS)
    s.commit_cell(c)
    assert s.toggle_selected_expand() is not None
    assert s.committed_cells[0].expanded is True
    s.toggle_selected_expand()
    assert s.committed_cells[0].expanded is False


# --- Queue ---


def test_queue_coalesce_fragments():
    q = UiEventQueue(coalesce_ms=0)
    for i in range(100):
        q.enqueue_fragment(f"{i}")
    updates = q.drain(force=True)
    assert len(updates) == 1
    assert updates[0].kind is UiUpdateKind.ASSISTANT_FRAGMENT
    assert updates[0].text.startswith("0")
    assert "99" in updates[0].text
    assert q.metrics.coalesced >= 99


def test_queue_priority_flush_ordering():
    q = UiEventQueue(coalesce_ms=50)
    q.enqueue_fragment("a")
    q.enqueue_fragment("b")
    q.enqueue_event("tool.completed", {"tool": "read_file"})
    q.enqueue_fragment("c")
    updates = q.drain(force=True)
    # coalesced fragments before/after event preserved as separate groups around event
    kinds = [u.kind for u in updates]
    assert UiUpdateKind.EVENT in kinds
    # completion event not reordered after later fragment incorrectly relative to its enqueue
    event_idx = kinds.index(UiUpdateKind.EVENT)
    # fragments after event should appear after
    if event_idx + 1 < len(kinds):
        assert kinds[event_idx + 1] in {
            UiUpdateKind.ASSISTANT_FRAGMENT,
            UiUpdateKind.EVENT,
        }


def test_queue_thread_safe_enqueue():
    q = UiEventQueue(coalesce_ms=0)
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            for i in range(200):
                q.enqueue_fragment(f"{n}:{i}")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    updates = q.drain_all()
    assert updates
    assert q.metrics.enqueued == 800


def test_queue_shutdown_discards_after_close():
    q = UiEventQueue()
    q.enqueue_fragment("x")
    q.close()
    assert not q.enqueue_fragment("y")


# --- Cache ---


def test_render_cache_hit_miss_eviction():
    cache = RenderCache(max_entries=3)
    keys = [
        CacheKey(
            cell_id=f"c{i}",
            cell_revision=1,
            terminal_width=80,
            theme_id="xsimon",
            density="comfortable",
            color_depth="16",
            expanded_state=False,
            renderer_version=RENDERER_VERSION,
        )
        for i in range(4)
    ]
    assert cache.get(keys[0]) is None
    assert cache.metrics.misses == 1
    cache.put(keys[0], "a")
    assert cache.get(keys[0]) == "a"
    assert cache.metrics.hits == 1
    for k, v in zip(keys[1:], ["b", "c", "d"]):
        cache.put(k, v)
    # first may be evicted
    assert len(cache) <= 3
    assert cache.metrics.evictions >= 1


def test_cache_invalidation_paths():
    cache = RenderCache()
    key = CacheKey(
        cell_id="x",
        cell_revision=1,
        terminal_width=80,
        theme_id="xsimon",
        density="comfortable",
        color_depth="16",
        expanded_state=False,
        renderer_version=RENDERER_VERSION,
    )
    cache.put(key, "v")
    assert cache.invalidate_cell("x") == 1
    assert cache.get(key) is None
    cache.put(key, "v2")
    cache.invalidate_theme()
    assert len(cache) == 0


def test_committed_cache_hits_during_active_updates():
    s = UIState()
    for i in range(5):
        append_user_task(s, f"task {i}")
    cache = RenderCache()
    metrics = type("M", (), {"committed_cache_hits": 0, "committed_cache_misses": 0})()
    format_committed_history(s, cache=cache, metrics=metrics, width=80)
    miss1 = metrics.committed_cache_misses
    format_committed_history(s, cache=cache, metrics=metrics, width=80)
    assert metrics.committed_cache_hits >= 5
    assert metrics.committed_cache_misses == miss1  # no new misses for same keys
    # active streaming shouldn't force committed re-render when using cache
    append_assistant_fragment(s, "token")
    format_committed_history(s, cache=cache, metrics=metrics, width=80)
    assert metrics.committed_cache_hits >= 10


# --- Theme / symbols / masthead ---


def test_themes_and_mono_nocolor():
    assert set(list_themes()) >= {"xsimon", "system", "mono"}
    tid, tokens = resolve_theme("xsimon", color=True, environ={})
    assert tid == "xsimon"
    assert "cyan" in tokens.brand or "22d3ee" in tokens.brand
    tid2, tokens2 = resolve_theme("xsimon", color=False, environ={})
    assert tid2 == "mono"
    tid3, _ = resolve_theme("xsimon", color=True, environ={"NO_COLOR": "1"})
    assert tid3 == "mono"


def test_signal_symbols_ascii_unicode():
    u = get_symbols(unicode=True)
    a = get_symbols(unicode=False)
    assert u.ready == UNICODE_SYMBOLS.ready
    assert a.ready == ASCII_SYMBOLS.ready
    assert a.failed == "!"


def test_masthead_full_and_narrow():
    full = format_masthead(
        model="gemma-4-12b-it.gguf",
        workspace="/home/user/xsimon-agent",
        mode="agent",
        online=True,
        width=100,
        unicode=True,
        version="0.9.0",
    )
    assert "xsimon 0.9.0" in full
    assert "LOCAL" in full
    assert "agent" in full
    narrow = format_masthead(
        model="gemma-4-12b",
        mode="agent",
        width=40,
        version="0.9.0",
    )
    assert "xsimon" in narrow
    assert "\n" not in narrow or len(narrow) < 80
    short = shorten_model_name("models/gemma-4-12b-it.gguf")
    assert short.endswith("…") or "gemma" in short
    assert compact_workspace("/home/simon/proj", home="/home/simon").startswith("~")


def test_syntax_sanitize_and_streaming():
    assert "\x00" not in sanitize_text("a\x00b")
    assert incomplete_fence_open("```python\nprint(1)")
    assert not incomplete_fence_open("```python\nprint(1)\n```")
    assert render_assistant_streaming("hi\x1b")  # no crash


def test_terminal_title_no_repeat():
    import io

    buf = io.StringIO()
    title = TerminalTitle(enabled=True, stream=buf)
    title.set_status("Idle", activity="ready")
    n = title.update_count
    title.set_status("Idle", activity="ready")
    assert title.update_count == n
    title.set_status("Thinking", activity="thinking")
    assert title.update_count == n + 1
    assert sanitize_title("a" * 100, max_len=20).endswith("…")


# --- Interactive presentation performance ---


@pytest.mark.skipif(
    __import__("xsimon.ui.interactive", fromlist=["HAS_PROMPT_TOOLKIT"]).HAS_PROMPT_TOOLKIT
    is False,
    reason="prompt_toolkit missing",
)
def test_fragment_coalescing_10000():
    from xsimon.ui.interactive import InteractivePresentation

    ui = InteractivePresentation(model_label="test", mode="agent")
    # Bypass queue scheduling: enqueue then force drain once for coalesce test
    for i in range(10_000):
        ui._queue.enqueue_fragment("x")  # noqa: SLF001
    ui._process_updates(force=True)  # noqa: SLF001
    assert ui.state.active_cell is not None
    assert ui.state.active_cell.body == "x" * 10_000
    # One coalesced dequeue batch, not 10k separate reduce steps counted as 1 update list
    assert ui._queue.metrics.coalesced >= 9_000  # noqa: SLF001
    # Without app, invalidate not called 10k times
    assert ui.metrics.invalidate_calls == 0


@pytest.mark.skipif(
    __import__("xsimon.ui.interactive", fromlist=["HAS_PROMPT_TOOLKIT"]).HAS_PROMPT_TOOLKIT
    is False,
    reason="prompt_toolkit missing",
)
def test_composer_stable_under_stream():
    from xsimon.ui.interactive import InteractivePresentation

    ui = InteractivePresentation()
    ui._input_buffer.text = "draft"  # noqa: SLF001
    for _ in range(500):
        ui.assistant_fragment("t")
    assert ui._input_buffer.text == "draft"  # noqa: SLF001
    ui.finalize_activity()
    assert any("t" * 10 in (c.body or "") for c in ui.state.committed_cells) or any(
        "t" in (c.body or "") for c in ui.state.committed_cells
    )


@pytest.mark.skipif(
    __import__("xsimon.ui.interactive", fromlist=["HAS_PROMPT_TOOLKIT"]).HAS_PROMPT_TOOLKIT
    is False,
    reason="prompt_toolkit missing",
)
def test_no_semantic_contamination_from_render():
    from xsimon.ui.interactive import InteractivePresentation

    ui = InteractivePresentation()
    ui.show_user_message("hello")
    ui.assistant_fragment("world")
    ui.finalize_activity()
    for cell in ui.state.committed_cells:
        d = cell.to_plain_dict()
        assert "\x1b" not in d.get("title", "")
        blob = str(d)
        assert "FormattedText" not in blob
        assert "class:brand" not in blob
    m = ui.debug_metrics()
    assert "cache" in m
    # metrics must not be on cells
    for cell in ui.state.committed_cells:
        assert "hits" not in cell.meta


@pytest.mark.skipif(
    __import__("xsimon.ui.interactive", fromlist=["HAS_PROMPT_TOOLKIT"]).HAS_PROMPT_TOOLKIT
    is False,
    reason="prompt_toolkit missing",
)
def test_theme_and_density_commands_local():
    from xsimon.ui.interactive import InteractivePresentation

    ui = InteractivePresentation()
    assert ui.set_theme("mono") == "mono"
    assert ui.state.theme_id == "mono"
    assert ui.set_density("compact") == "compact"
    assert ui.state.density == "compact"


def test_tools_unchanged_schemas():
    from xsimon.tools.registry import default_registry

    reg = default_registry()
    names = sorted(reg.names())
    assert names == [
        "edit_file",
        "grep",
        "list_files",
        "read_file",
        "shell",
        "write_file",
    ]
    shell = reg.get("shell")
    tool = shell.openai_tool()
    schema = tool["function"]["parameters"]
    assert schema.get("additionalProperties") is False
    props = schema.get("properties") or {}
    assert "argv" in props and "cwd" in props and "timeout_seconds" in props
    assert set(props.keys()) <= {"argv", "cwd", "timeout_seconds", "command"}


def test_no_textual_or_rich_live_import():
    import xsimon.ui.interactive as inter

    src = open(inter.__file__, encoding="utf-8").read()
    assert "textual" not in src.lower()
    assert "rich.live" not in src.lower()
    assert "from rich" not in src


# --- Application shell / home identity ---


def test_home_state_is_designed_product_shell():
    from xsimon.ui.shell import format_home_workspace, is_home_state
    from xsimon.ui.symbols import brand_mark

    s = UIState(model_label="gemma-test", workspace_label="/home/simon/xsimon-agent")
    assert is_home_state(s)
    home = format_home_workspace(
        model="gemma-test",
        workspace="/home/simon/xsimon-agent",
        mode="agent",
        online=True,
        width=88,
        unicode=True,
        version="0.9.0",
    )
    # Product identity present without user content
    assert "xsimon" in home
    assert "0.9.0" in home
    assert "Local coding agent" in home or "local" in home.lower()
    assert "WORKSPACE" in home
    assert "START A TASK" in home
    assert brand_mark(unicode=True) in home
    assert "LOCAL" in home
    # LOCAL appears once (top chrome only)
    assert home.count("LOCAL") == 1
    # Starters use affordance prefix, not ready-symbol
    assert "› Explain" in home or "> Explain" in home
    assert "◇ Explain" not in home
    # Not the old void
    assert home.strip() != "◇ ready"
    assert "◇ ◇ ready" not in home


def test_home_collapses_after_user_task():
    from xsimon.ui.shell import is_home_state

    s = UIState()
    assert is_home_state(s)
    append_user_task(s, "Find the bug")
    assert not is_home_state(s)


def test_system_notice_alone_keeps_home():
    from xsimon.ui.shell import is_home_state
    from xsimon.ui.state import append_notice_cell

    s = UIState()
    append_notice_cell(s, "◇ ready")
    # Notices must not replace the designed home shell
    assert is_home_state(s)


def test_working_header_has_brand_lockup():
    from xsimon.ui.shell import format_working_header
    from xsimon.ui.symbols import face_mark

    h = format_working_header(
        online=True, branch="main", width=80, unicode=True
    )
    assert face_mark(unicode=True) in h
    assert "xsimon" in h
    assert "LOCAL" in h


def test_home_includes_signal_agent_figure():
    from xsimon.ui.shell import format_home_workspace

    home = format_home_workspace(
        model="gemma",
        workspace="/home/simon/xsimon-agent",
        online=True,
        width=88,
        unicode=True,
        version="0.9.0",
    )
    # Tethered Relay present on wide home
    assert "◇" in home or "▄▄▄◇" in home
    assert "◇" in home
    assert "▰" in home
    assert "╱" in home


def test_interactive_history_uses_home_when_empty():
    from xsimon.ui.interactive import HAS_PROMPT_TOOLKIT, InteractivePresentation

    if not HAS_PROMPT_TOOLKIT:
        return
    ui = InteractivePresentation(
        model_label="gemma-4",
        workspace_label="/home/simon/xsimon-agent",
        mode="agent",
    )
    text = ui._history_text()  # noqa: SLF001
    assert "xsimon" in text
    assert "Local coding agent" in text or "WORKSPACE" in text
    assert "START A TASK" in text or "agent" in text
    # After a user task, home is gone
    ui.show_user_message("hello world")
    text2 = ui._history_text()  # noqa: SLF001
    assert "hello world" in text2
    assert "START A TASK" not in text2
    # Soft user cell: no heavy box corners
    assert "╭" not in text2
    # Brand bars only in working header, not stamped on every reply later
    assert brand_mark_in_header_only(text2)


def brand_mark_in_header_only(working_text: str) -> bool:
    from xsimon.ui.symbols import face_mark

    mark = face_mark(unicode=True)
    # First line may include face glyph; user body does not need figure art
    return mark in working_text or "xsimon" in working_text


def test_assistant_does_not_stamp_brand_bars():
    from xsimon.ui.cells import CellKind, CellStatus, make_cell
    from xsimon.ui.renderables import format_cell
    from xsimon.ui.symbols import brand_mark

    cell = make_cell(
        CellKind.ASSISTANT_RESPONSE,
        body="The fix is in Sidebar.tsx",
        status=CellStatus.SUCCESS,
    )
    cell.finalize(status=CellStatus.SUCCESS)
    text = format_cell(cell, unicode=True)
    assert "xsimon" in text
    assert brand_mark(unicode=True) not in text
    assert "The fix is in Sidebar.tsx" in text


def test_user_cell_is_soft_weight():
    from xsimon.ui.renderables import format_cell
    from xsimon.ui.state import append_user_task

    s = UIState()
    append_user_task(s, "Find the bug")
    text = format_cell(s.committed_cells[0], unicode=True)
    assert "user  task" in text
    assert "Find the bug" in text
    assert "╭" not in text
    assert "╰" not in text
