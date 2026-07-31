"""Interactive Signal Console using prompt_toolkit (Phase 9).

Core rendering model:
  committed_cells → active_cell → composer → footer

Worker threads enqueue presentation updates; the UI thread coalesces,
reduces presentation state, and issues bounded invalidates.
"""

from __future__ import annotations

import shutil
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, TextIO

from xsimon.confirm_ui import parse_confirmation_choice
from xsimon.ui.cache import RenderCache
from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.contracts import ConfirmationChoice, ConfirmationRequest
from xsimon.ui.keybindings import shortcut_help_text
from xsimon.ui.mascot import (
    MascotRenderer,
    map_status_to_mascot_state,
)
from xsimon.ui.metrics import RedrawMetrics, UiPreferences
from xsimon.ui.queue import UiEventQueue, UiUpdate, UiUpdateKind
from xsimon.ui.renderables import (
    format_cell_fragments,
    format_committed_history_fragments,
    format_live_fragments,
    fragments_to_text,
    shortcuts_help,
    trim_fragments_lines,
    use_color,
    use_unicode,
)
from xsimon.ui.shell import (
    detect_git_branch,
    format_home_workspace,
    format_home_workspace_fragments,
    format_shell_footer,
    format_shell_footer_fragments,
    format_working_header,
    format_working_header_fragments,
    format_workspace_bar,
    format_workspace_bar_fragments,
    is_home_state,
)
from xsimon.ui.state import (
    ItemKind,
    ScrollItem,
    StatusState,
    UIState,
    append_assistant_fragment,
    append_command_stream,
    append_error_cell,
    append_notice_cell,
    append_user_task,
    finalize_assistant,
    reduce_event,
)
from xsimon.ui.theme import color_depth_label, resolve_theme, supports_truecolor
from xsimon.ui.title import TerminalTitle

try:
    from prompt_toolkit import Application
    from prompt_toolkit.buffer import Buffer
    from prompt_toolkit.filters import Condition
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import (
        FormattedTextControl,
        HSplit,
        Layout,
        VSplit,
        Window,
        WindowAlign,
    )
    from prompt_toolkit.layout.controls import BufferControl
    from prompt_toolkit.layout.dimension import Dimension
    from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor
    from prompt_toolkit.output.color_depth import ColorDepth
    from prompt_toolkit.styles import Style

    HAS_PROMPT_TOOLKIT = True
except ImportError:  # pragma: no cover
    HAS_PROMPT_TOOLKIT = False


# Pins the history viewport to the tail of the transcript.
#
# A FormattedTextControl renders from the top of its content and never scrolls
# on its own, so once the transcript outgrew the window everything new landed
# below the fold — the newest output was the one thing you could never see.
# prompt_toolkit scrolls a Window to keep the cursor visible, and a zero-width
# `[SetCursorPosition]` fragment is how a formatted-text control declares where
# that cursor is (`FormattedTextControl.create_content` scans for it). Appending
# it last therefore anchors the view to the final line.
#
# It is appended *after* `trim_fragments_lines`, so the scroll-up keys still
# work: they drop trailing lines and the anchor follows them up the buffer.
CURSOR_ANCHOR = "[SetCursorPosition]"

# Fallback when the terminal size cannot be measured (not a TTY, probe failed).
DEFAULT_TERMINAL_WIDTH = 80
# Below this, chrome costs more than it conveys; renderers stop wrapping.
MIN_TERMINAL_WIDTH = 20


class InteractivePresentation:
    """Signal Console workspace: cells, composer, footer, transcript overlay.

    Agent work runs on a worker thread; the prompt_toolkit app owns the TTY.
    """

    def __init__(
        self,
        *,
        unicode: bool = True,
        color: bool = True,
        model_label: str = "",
        mode: str = "agent",
        workspace_label: str = "",
        preferences: UiPreferences | None = None,
        on_cancel: Callable[[], None] | None = None,
        on_mode_toggle: Callable[[], str | None] | None = None,
        on_diff: Callable[[], str | None] | None = None,
        on_undo: Callable[[], str | None] | None = None,
        on_quit: Callable[[], None] | None = None,
        stdout: TextIO | None = None,
        stderr: TextIO | None = None,
    ) -> None:
        if not HAS_PROMPT_TOOLKIT:
            raise RuntimeError(
                "prompt_toolkit is required for interactive UI. "
                "Install it or use --ui plain."
            )
        self.prefs = preferences or UiPreferences(
            color=color,
            unicode=unicode,
        )
        self.unicode = use_unicode(enabled=self.prefs.unicode and unicode)
        self.color = use_color() and self.prefs.color and color
        self.state = UIState(mode=mode if mode in {"agent", "chat"} else "agent")
        if model_label:
            self.state.model_label = model_label
        if workspace_label:
            self.state.workspace_label = workspace_label
        else:
            # Home shell should always show a concrete workspace, not a void.
            try:
                from pathlib import Path

                self.state.workspace_label = str(Path.cwd())
            except Exception:
                self.state.workspace_label = ""
        self.state.theme_id = self.prefs.theme
        self.state.density = self.prefs.density
        self.state.animations = self.prefs.animations
        self.state.show_timestamps = self.prefs.show_timestamps
        self.state.max_live_history_lines = self.prefs.live_history_lines

        self._on_cancel = on_cancel
        self._on_mode_toggle = on_mode_toggle
        self._on_diff = on_diff
        self._on_undo = on_undo
        self._on_quit = on_quit
        self.stdout = stdout or sys.stdout
        self.stderr = stderr or sys.stderr

        self._lock = threading.RLock()
        self._app: Application[Any] | None = None
        self._input_buffer = Buffer(name="composer", multiline=True)
        self._confirm_buffer = Buffer(name="confirm")
        self._confirm_event = threading.Event()
        self._confirm_result: ConfirmationChoice = "deny"
        self._confirm_request: ConfirmationRequest | None = None
        self._line_event = threading.Event()
        self._pending_line: str | None = None
        self._scroll_offset = 0
        self._running = False
        self._exit_code = 0
        self._palette_armed = False
        self._last_ctrl_c = 0.0

        # Phase 9: queue, cache, metrics
        self._queue = UiEventQueue(coalesce_ms=float(self.prefs.redraw_interval_ms))
        self._cache = RenderCache(max_entries=256)
        self.metrics = RedrawMetrics()
        self._theme_id, self._theme = resolve_theme(
            self.prefs.theme, color=self.color
        )
        self._color_depth = color_depth_label(color=self.color)
        # Title sequences only when prefs allow and stdout is a real TTY.
        title_ok = bool(self.prefs.terminal_title)
        try:
            title_ok = title_ok and bool(self.stdout.isatty())
        except Exception:
            title_ok = False
        self._title = TerminalTitle(
            enabled=title_ok,
            unicode=self.unicode,
            stream=self.stdout,
        )
        self._last_title_status = ""
        self._spinner_on = False
        self._drain_pending = False
        self._use_alt_screen = self._resolve_alt_screen()
        self._terminal_width = DEFAULT_TERMINAL_WIDTH
        self._branch_label = detect_git_branch(
            workspace_label or self.state.workspace_label or None
        )
        self._context_label = ""
        self._shell_cache: str | None = None
        self._shell_cache_key: tuple[Any, ...] | None = None
        self._mascot = MascotRenderer(
            charset_mode=self.prefs.charset,
            unicode_enabled=self.unicode,
            plain=False,
        )

    def _refresh_terminal_width(self) -> int:
        """Resolve the live terminal width, invalidating width-keyed caches.

        Called at the top of each render pass: prompt_toolkit handles SIGWINCH
        and redraws, but nothing here was reading the new size, so every
        width-dependent renderer saw a constant 80 forever.
        """
        width = DEFAULT_TERMINAL_WIDTH
        app = self._app
        try:
            if app is not None:
                width = int(app.output.get_size().columns)
            else:
                width = int(shutil.get_terminal_size((DEFAULT_TERMINAL_WIDTH, 24)).columns)
        except Exception:  # noqa: BLE001 — never let measurement break a redraw
            width = DEFAULT_TERMINAL_WIDTH
        if width < MIN_TERMINAL_WIDTH:
            width = MIN_TERMINAL_WIDTH
        if width != self._terminal_width:
            self._terminal_width = width
            # Committed fragments are cached per width; drop them on resize.
            self._cache.invalidate_width()
            self._shell_cache = None
            self._shell_cache_key = None
        return width

    def _resolve_alt_screen(self) -> bool:
        mode = (self.prefs.alternate_screen or "auto").lower()
        if mode == "never":
            return False
        if mode == "always":
            return True
        # auto: use alt screen when interactive-capable (caller already checked TTY)
        return True

    # --- PresentationSink (worker-safe: enqueue only) ---

    def publish_event(self, kind: str, **data: Any) -> None:
        self._queue.enqueue_event(kind, data)
        self._schedule_drain(priority=True)

    def assistant_fragment(self, text: str) -> None:
        if not text:
            return
        self._queue.enqueue_fragment(text)
        self._schedule_drain(priority=False)

    def command_stdout(self, text: str) -> None:
        if not text:
            return
        self._queue.enqueue_stdout(text)
        self._schedule_drain(priority=False)

    def command_stderr(self, text: str) -> None:
        if not text:
            return
        self._queue.enqueue_stderr(text)
        self._schedule_drain(priority=False)

    def set_status(self, state: str, **meta: Any) -> None:
        self._queue.enqueue(
            UiUpdate(
                kind=UiUpdateKind.STATUS,
                text=state,
                data=dict(meta),
                priority=True,
            )
        )
        self._schedule_drain(priority=True)

    def clear_status(self) -> None:
        self.set_status("Idle")

    def finalize_activity(self, *, cancelled: bool = False) -> None:
        self._queue.enqueue(
            UiUpdate(
                kind=UiUpdateKind.FINALIZE,
                data={"cancelled": cancelled},
                priority=True,
            )
        )
        self._schedule_drain(priority=True)

    def show_error(self, message: str) -> None:
        self._queue.enqueue(
            UiUpdate(kind=UiUpdateKind.ERROR, text=message, priority=True)
        )
        self._schedule_drain(priority=True)

    def show_info(self, message: str) -> None:
        self._queue.enqueue(
            UiUpdate(kind=UiUpdateKind.INFO, text=message, priority=True)
        )
        self._schedule_drain(priority=True)

    def show_user_message(self, text: str) -> None:
        self._queue.enqueue(
            UiUpdate(kind=UiUpdateKind.USER_MESSAGE, text=text, priority=True)
        )
        self._schedule_drain(priority=True)

    def show_tool_summary(self, name: str, summary: str) -> None:
        self._queue.enqueue(
            UiUpdate(
                kind=UiUpdateKind.TOOL_SUMMARY,
                text=summary,
                data={"name": name},
                priority=True,
            )
        )
        self._schedule_drain(priority=True)

    def show_preview(self, text: str) -> None:
        self._queue.enqueue(
            UiUpdate(kind=UiUpdateKind.PREVIEW, text=text, priority=True)
        )
        self._schedule_drain(priority=True)

    def notify_cancelled(self) -> None:
        self._queue.enqueue(UiUpdate(kind=UiUpdateKind.CANCELLED, priority=True))
        self._schedule_drain(priority=True)

    # Direct apply helpers for tests that call sink methods without app.run
    def _apply_sync_for_tests(self) -> None:
        """Drain queue immediately on caller thread (unit tests without app)."""
        self._process_updates(force=True)

    def _ensure_applied(self) -> None:
        """If no app is running, apply updates synchronously (test path)."""
        if self._app is None:
            self._process_updates(force=True)

    # Override public methods to auto-apply in test mode
    def _wrap_test_apply(self) -> None:
        pass

    # Patch: after enqueue in test mode, drain immediately when no app
    def _schedule_drain(self, *, priority: bool) -> None:
        self.metrics.queued_updates = self._queue.metrics.enqueued
        depth = self._queue.depth()
        if depth > self.metrics.max_queue_depth:
            self.metrics.max_queue_depth = depth
        if self._app is None:
            # Unit-test / pre-run path: apply synchronously
            self._process_updates(force=True)
            return
        if priority:
            self._request_drain(force=True)
        else:
            self._request_drain(force=False)

    def _request_drain(self, *, force: bool) -> None:
        app = self._app
        if app is None:
            return

        def _do() -> None:
            self._process_updates(force=force)
            self._invalidate_ui()

        # Marshal onto the UI thread. `Application.loop` is assigned in
        # `run_async` and is None otherwise, so the branch is explicit rather
        # than exception-driven: wrapping it in `except Exception` would have
        # swallowed a genuine loss of thread safety exactly as silently as the
        # `call_from_executor` call this replaced, which has not existed since
        # prompt_toolkit 3.0 and so always fell through to the direct path.
        loop = getattr(app, "loop", None)
        if loop is not None:
            loop.call_soon_threadsafe(_do)
            return
        # App not running yet: nothing else owns the terminal, so a direct call
        # is safe. Failures here must not take down the caller's thread.
        try:
            _do()
        except Exception:  # noqa: BLE001 — a redraw must never kill a worker
            pass

    def _process_updates(self, *, force: bool = False) -> None:
        updates = self._queue.drain(force=force)
        if not updates:
            return
        self.metrics.coalesced_updates = self._queue.metrics.coalesced
        with self._lock:
            for u in updates:
                self._reduce_update(u)
            self._sync_title_locked()

    def _reduce_update(self, u: UiUpdate) -> None:
        if u.kind is UiUpdateKind.ASSISTANT_FRAGMENT:
            append_assistant_fragment(self.state, u.text)
            self.state.set_status(StatusState.THINKING)
        elif u.kind is UiUpdateKind.COMMAND_STDOUT:
            append_command_stream(self.state, stream="stdout", text=u.text)
        elif u.kind is UiUpdateKind.COMMAND_STDERR:
            append_command_stream(self.state, stream="stderr", text=u.text)
        elif u.kind is UiUpdateKind.EVENT:
            reduce_event(self.state, u.event_kind, u.data)
        elif u.kind is UiUpdateKind.STATUS:
            self._apply_status(u.text, **u.data)
        elif u.kind is UiUpdateKind.FINALIZE:
            finalize_assistant(self.state, cancelled=bool(u.data.get("cancelled")))
            if self.state.active_cell is not None and self.state.active_cell.kind not in {
                CellKind.ASSISTANT_RESPONSE,
            }:
                live = self.state.live
                if live is not None:
                    self.state.append_item(
                        ScrollItem(
                            kind=ItemKind.INFO,
                            title=live.title,
                            body=(live.body or live.stdout or "")[:2000],
                            status="cancelled" if u.data.get("cancelled") else "",
                        )
                    )
                if self.state.active_cell is not None:
                    st = (
                        CellStatus.CANCELLED
                        if u.data.get("cancelled")
                        else CellStatus.SUCCESS
                    )
                    self.state.active_cell.finalize(status=st)
                    self.state.commit_cell(self.state.active_cell)
                    self.state.active_cell = None
                self.state.clear_live()
        elif u.kind is UiUpdateKind.ERROR:
            append_error_cell(self.state, u.text)
        elif u.kind is UiUpdateKind.INFO:
            append_notice_cell(self.state, u.text)
        elif u.kind is UiUpdateKind.USER_MESSAGE:
            append_user_task(self.state, u.text)
        elif u.kind is UiUpdateKind.TOOL_SUMMARY:
            name = str(u.data.get("name") or "tool")
            reduce_event(
                self.state,
                "tool.completed",
                {"tool": name, "summary": u.text},
            )
        elif u.kind is UiUpdateKind.PREVIEW:
            self.state.append_item(
                ScrollItem(kind=ItemKind.INFO, title="Preview", body=u.text)
            )
            from xsimon.ui.state import LiveActivity

            self.state.live = LiveActivity(
                kind="confirm", title="Awaiting approval", body=u.text
            )
            self.state.set_status(StatusState.AWAITING_APPROVAL)
            self.state.awaiting_confirmation = True
            # `make_cell` has no `details` parameter — passing one raised
            # TypeError and took out the approval prompt. `render_approval`
            # reads `body or details`, so the body alone already carried it.
            self.state.active_cell = make_cell(
                CellKind.CONFIRMATION,
                title="Approval required",
                body=u.text,
                status=CellStatus.ACTIVE,
                expandable=True,
            )
        elif u.kind is UiUpdateKind.CANCELLED:
            self.state.set_status(StatusState.CANCELLING)
        elif u.kind is UiUpdateKind.THEME_CHANGE:
            name = u.text or "xsimon"
            tid, tokens = resolve_theme(name, color=self.color)
            self._theme_id = tid
            self._theme = tokens
            self.state.theme_id = tid
            self.prefs.theme = tid
            self._cache.invalidate_theme()
            self._apply_style()
        elif u.kind is UiUpdateKind.DENSITY_CHANGE:
            dens = u.text if u.text in {"compact", "comfortable"} else "comfortable"
            self.state.density = dens
            self.prefs.density = dens
            self._cache.invalidate_density()

    def _apply_status(self, state: str, **meta: Any) -> None:
        try:
            st = next(
                s
                for s in StatusState
                if s.value == state or s.name.lower() == state.lower()
            )
        except StopIteration:
            mapping = {
                "thinking": StatusState.THINKING,
                "idle": StatusState.IDLE,
                "running": StatusState.RUNNING,
                "cancelling": StatusState.CANCELLING,
                "awaiting approval": StatusState.AWAITING_APPROVAL,
                "awaiting": StatusState.AWAITING_APPROVAL,
                "offline": StatusState.OFFLINE,
                "failed": StatusState.FAILED,
                "reading": StatusState.READING,
                "searching": StatusState.SEARCHING,
            }
            st = mapping.get(state.lower(), StatusState.THINKING)
        self.state.set_status(st, **meta)
        if st is StatusState.IDLE:
            self.state.busy = False
        if st is StatusState.OFFLINE:
            self.state.online = False

    def _sync_title_locked(self) -> None:
        status_key = f"{self.state.status.value}:{self.state.awaiting_confirmation}"
        if status_key == self._last_title_status:
            return
        self._last_title_status = status_key
        activity = self.state.status.value
        if self.state.live and self.state.live.title:
            activity = self.state.live.title
        elif self.state.active_cell and self.state.active_cell.title:
            activity = self.state.active_cell.title
        self._title.set_status(
            self.state.status.value,
            activity=activity,
            workspace=self.state.workspace_label,
        )

    # --- ConfirmationPort ---

    def request_confirmation(self, request: ConfirmationRequest) -> ConfirmationChoice:
        self.show_preview(request.preview_text)
        self._confirm_request = request
        self._confirm_result = "deny"
        self._confirm_event.clear()
        with self._lock:
            self.state.awaiting_confirmation = True
            grant = "  [g]rant" if request.allow_grant else ""
            self.state.confirmation_choices = f"[a]pprove  [d]eny  [c]ancel{grant}"
        self._schedule_drain(priority=True)
        while not self._confirm_event.wait(timeout=0.1):
            if not self._running:
                return "cancel"
        with self._lock:
            self.state.awaiting_confirmation = False
            self.state.confirmation_choices = ""
        return self._confirm_result

    # --- Line input ---

    def read_line(self, prompt: str = "› ") -> str:
        self._pending_line = None
        self._line_event.clear()
        with self._lock:
            self.state.busy = False
        self._schedule_drain(priority=True)
        while not self._line_event.wait(timeout=0.1):
            if not self._running:
                raise EOFError
        if self._pending_line is None:
            raise EOFError
        return self._pending_line

    def set_theme(self, name: str) -> str:
        tid, _ = resolve_theme(name, color=self.color)
        self._queue.enqueue(
            UiUpdate(kind=UiUpdateKind.THEME_CHANGE, text=tid, priority=True)
        )
        self._schedule_drain(priority=True)
        return tid

    def set_density(self, density: str) -> str:
        d = density if density in {"compact", "comfortable"} else "comfortable"
        self._queue.enqueue(
            UiUpdate(kind=UiUpdateKind.DENSITY_CHANGE, text=d, priority=True)
        )
        self._schedule_drain(priority=True)
        return d

    def run(self, session_fn: Callable[[InteractivePresentation], int]) -> int:
        kb = self._build_keybindings()
        layout = self._build_layout()
        style = Style.from_dict(self._theme.to_style_dict())
        min_redraw = max(0.02, self.prefs.redraw_interval_ms / 1000.0)
        self._app = Application(
            layout=layout,
            key_bindings=kb,
            style=style,
            full_screen=self._use_alt_screen,
            mouse_support=False,
            erase_when_done=True,
            min_redraw_interval=min_redraw,
            # Left as None unless the terminal is known to render 24-bit exactly.
            # prompt_toolkit's vt100 default is DEPTH_8_BIT, which quantizes the
            # theme to the 256-colour cube and compresses the emphasis
            # hierarchy; None keeps that conservative default everywhere else.
            color_depth=(
                ColorDepth.DEPTH_24_BIT
                if self.color and supports_truecolor()
                else None
            ),
        )
        self._running = True
        result_holder: list[int] = [0]

        def worker() -> None:
            try:
                result_holder[0] = session_fn(self)
            except Exception as exc:  # noqa: BLE001
                self.show_error(str(exc))
                result_holder[0] = 1
            finally:
                self._running = False
                if self._app is not None:
                    try:
                        self._app.exit(result=result_holder[0])
                    except Exception:
                        pass

        t = threading.Thread(target=worker, name="xsimon-session", daemon=True)
        t.start()
        try:
            self._app.run()
        finally:
            self._running = False
            self._confirm_event.set()
            self._line_event.set()
            self._queue.close()
            t.join(timeout=2.0)
            self._title.restore()
            self._restore_terminal()
        return result_holder[0]

    def stop(self, code: int = 0) -> None:
        self._exit_code = code
        self._running = False
        self._line_event.set()
        self._confirm_event.set()
        if self._app is not None:
            try:
                self._app.exit(result=code)
            except Exception:
                pass

    def _restore_terminal(self) -> None:
        try:
            sys.stdout.write("\x1b[?25h")
            sys.stdout.flush()
        except Exception:
            pass

    def _invalidate_ui(self) -> None:
        app = self._app
        if app is None:
            return
        self.metrics.invalidate_calls += 1
        try:
            app.invalidate()
        except Exception:
            pass

    def _apply_style(self) -> None:
        if self._app is None:
            return
        try:
            self._app.style = Style.from_dict(self._theme.to_style_dict())
        except Exception:
            pass

    def refresh_shell_context(self) -> None:
        """Refresh presentation-only workspace/branch labels for the shell."""
        with self._lock:
            ws = self.state.workspace_label or None
            self._branch_label = detect_git_branch(ws)
            self._shell_cache = None
            self._shell_cache_key = None
        self._schedule_drain(priority=True)

    def set_context_label(self, label: str) -> None:
        with self._lock:
            self._context_label = label or ""
            self._shell_cache = None

    def _home_kwargs(self) -> dict[str, Any]:
        mstate = map_status_to_mascot_state(
            status=self.state.status.value,
            busy=self.state.busy,
            awaiting_confirmation=self.state.awaiting_confirmation,
        )
        return {
            "model": self.state.model_label,
            "workspace": self.state.workspace_label or None,
            "branch": self._branch_label,
            "mode": self.state.mode,
            "online": self.state.online,
            "width": self._terminal_width,
            "unicode": self._mascot.variant.value == "unicode",
            "density": self.state.density,
            "context_label": self._context_label,
            "mascot_state": mstate,
            "mascot_variant": self._mascot.variant,
        }

    def _home_text(self) -> str:
        with self._lock:
            key = (
                "home",
                self.state.model_label,
                self.state.workspace_label,
                self._branch_label,
                self.state.mode,
                self.state.online,
                self._terminal_width,
                self._theme_id,
                self.unicode,
                self.state.density,
                self._context_label,
                self.state.status.value,
                self.state.busy,
                self.state.awaiting_confirmation,
                self._mascot.variant.value,
            )
            if self._shell_cache_key == key and isinstance(self._shell_cache, str):
                return self._shell_cache
            text = format_home_workspace(**self._home_kwargs())
            self._shell_cache_key = key
            self._shell_cache = text
            return text

    def _home_fragments(self) -> Any:
        with self._lock:
            key = (
                "home_frags",
                self.state.model_label,
                self.state.workspace_label,
                self._branch_label,
                self.state.mode,
                self.state.online,
                self._terminal_width,
                self._theme_id,
                self.unicode,
                self.state.density,
                self._context_label,
                self.state.status.value,
                self.state.busy,
                self.state.awaiting_confirmation,
                self._mascot.variant.value,
                self.color,
            )
            if self._shell_cache_key == key and isinstance(self._shell_cache, list):
                return self._shell_cache
            frags = format_home_workspace_fragments(**self._home_kwargs())
            self._shell_cache_key = key
            self._shell_cache = frags
            return frags

    def _working_header_kwargs(self) -> dict[str, Any]:
        meta = self.state.status_meta or {}
        ctx = str(meta.get("ctx") or self._context_label or "")
        approval = str(meta.get("approval") or "ask")
        session_state = ""
        st = self.state.status.value if self.state.status else ""
        if self.state.awaiting_confirmation:
            session_state = "awaiting approval"
        elif self.state.busy and st:
            session_state = st.lower()
        return {
            "model": self.state.model_label,
            "workspace": self.state.workspace_label or None,
            "branch": self._branch_label,
            "online": self.state.online,
            "mode": self.state.mode,
            "width": self._terminal_width,
            "unicode": self.unicode,
            "context_label": ctx,
            "approval": approval,
            "session_state": session_state,
            "profile": getattr(self.state, "profile", "coding") or "coding",
        }

    def _working_header_text(self) -> str:
        with self._lock:
            return format_working_header(**self._working_header_kwargs())

    def _history_fragments(self) -> Any:
        """Main surface as prompt_toolkit FormattedText fragments (semantic color)."""
        t0 = time.perf_counter()
        with self._lock:
            # Inside the lock: this can drop the width-keyed caches.
            self._refresh_terminal_width()
            self.metrics.render_passes += 1
            home = is_home_state(self.state)

            if self.state.transcript_open:
                cells = self.state.all_cells_for_transcript()
                frags: list[Any] = [
                    ("class:text.muted", "── transcript ──"),
                ]
                if not cells:
                    frags.append(("", "\n"))
                    frags.append(("class:text.muted", "── transcript (empty) ──"))
                else:
                    for c in cells:
                        frags.append(("", "\n\n"))
                        frags.extend(
                            format_cell_fragments(
                                c,
                                unicode=self.unicode,
                                density=self.state.density,
                                selected=c.cell_id == self.state.selected_cell_id,
                                show_timestamps=self.state.show_timestamps,
                                width=self._terminal_width,
                            )
                        )
            elif home:
                frags = list(self._home_fragments())
            else:
                frags = list(
                    format_working_header_fragments(**self._working_header_kwargs())
                )
                frags.append(("", "\n\n"))
                committed = format_committed_history_fragments(
                    self.state,
                    unicode=self.unicode,
                    width=self._terminal_width,
                    cache=self._cache,
                    theme_id=self._theme_id,
                    color_depth=self._color_depth,
                    metrics=self.metrics,
                )
                if committed:
                    frags.extend(committed)
                live = format_live_fragments(
                    self.state, unicode=self.unicode, width=self._terminal_width
                )
                if self.state.active_cell is not None:
                    self.metrics.active_cell_renders += 1
                if live:
                    if committed:
                        frags.append(("", "\n\n"))
                    frags.extend(live)
                if self.state.new_activity_while_scrolled:
                    frags.append(("", "\n"))
                    frags.append(("class:accent", "↓ new activity below"))

            if self._scroll_offset > 0 and frags and not home:
                frags = trim_fragments_lines(
                    frags, drop_trailing_lines=self._scroll_offset
                )
            if not frags:
                frags = list(self._home_fragments())
            elif not home:
                frags.append((CURSOR_ANCHOR, ""))
            self.metrics.record_render_ms((time.perf_counter() - t0) * 1000.0)
            return frags

    def _history_text(self) -> str:
        """Plain-text history (tests / diagnostics). Interactive uses fragments."""
        return fragments_to_text(self._history_fragments())

    def _workspace_bar_text(self) -> Any:
        with self._lock:
            kwargs = {
                "workspace": self.state.workspace_label or None,
                "branch": self._branch_label,
                "mode": self.state.mode,
                "width": self._terminal_width,
                "unicode": self.unicode,
            }
            if self.color:
                return format_workspace_bar_fragments(**kwargs)
            return format_workspace_bar(**kwargs)

    def _status_text(self) -> Any:
        with self._lock:
            if self.color:
                return format_shell_footer_fragments(
                    self.state,
                    unicode=self.unicode,
                    home=is_home_state(self.state),
                )
            return format_shell_footer(
                self.state,
                unicode=self.unicode,
                home=is_home_state(self.state),
            )

    def _composer_prompt_glyph(self) -> str:
        with self._lock:
            if self.state.awaiting_confirmation:
                return "confirm> "
            if self.state.busy:
                return "(busy) › "
            return "› " if self.unicode else "> "

    def _composer_placeholder_text(self) -> str:
        from xsimon.ui.shell import format_composer_placeholder

        with self._lock:
            home = is_home_state(self.state)
            awaiting = self.state.awaiting_confirmation
            busy = self.state.busy
        return format_composer_placeholder(home=home, awaiting=awaiting, busy=busy)

    def _composer_prompt_fragments(self) -> Any:
        """Prompt glyph only — placeholder is a buffer overlay (AfterInput)."""
        return [("class:composer", self._composer_prompt_glyph())]

    def _build_layout(self) -> Layout:
        history_control = FormattedTextControl(
            lambda: self._history_fragments(),
            focusable=False,
            show_cursor=False,
        )
        history_window = Window(
            content=history_control,
            wrap_lines=True,
            always_hide_cursor=True,
        )

        # Fixed prompt width — placeholder overlays the input via AfterInput.
        def prompt_width() -> int:
            return len(self._composer_prompt_glyph())

        @Condition
        def show_composer_placeholder() -> bool:
            return not self._input_buffer.text

        placeholder_processor = ConditionalProcessor(
            AfterInput(
                lambda: self._composer_placeholder_text(),
                style="class:text.muted",
            ),
            filter=show_composer_placeholder,
        )

        prompt_window = Window(
            content=FormattedTextControl(self._composer_prompt_fragments),
            width=prompt_width,
            align=WindowAlign.LEFT,
            style="class:composer",
        )
        input_window = Window(
            content=BufferControl(
                buffer=self._input_buffer,
                input_processors=[placeholder_processor],
            ),
            height=Dimension(min=1, max=6),
            wrap_lines=True,
        )
        composer = VSplit([prompt_window, input_window])

        workspace_bar = Window(
            content=FormattedTextControl(self._workspace_bar_text),
            height=1,
            style="class:text.secondary",
        )

        status_window = Window(
            content=FormattedTextControl(self._status_text),
            height=1,
            style="class:footer",
        )

        # Shell: main surface · single rule · workspace bar · composer · footer
        # (no second full-width rule — footer reverse is enough)
        root = HSplit(
            [
                history_window,
                Window(height=1, char="─", style="class:frame"),
                workspace_bar,
                composer,
                status_window,
            ]
        )
        return Layout(root, focused_element=input_window)

    def _toggle_transcript(self) -> None:
        with self._lock:
            self.state.transcript_open = not self.state.transcript_open
            if self.state.transcript_open:
                # Seed transcript from committed if empty
                if not self.state.transcript_cells:
                    self.state.transcript_cells = list(self.state.committed_cells)
            self._scroll_offset = 0
            self.state.scroll_to_bottom()
        self._invalidate_ui()

    def _build_keybindings(self) -> KeyBindings:
        kb = KeyBindings()

        @kb.add("enter")
        def _submit(event: Any) -> None:
            with self._lock:
                awaiting = self.state.awaiting_confirmation
                busy = self.state.busy and not awaiting
                transcript = self.state.transcript_open
            if transcript:
                with self._lock:
                    self.state.transcript_open = False
                self._invalidate_ui()
                return
            text = self._input_buffer.text
            if awaiting:
                req = self._confirm_request
                allow = bool(req and req.allow_grant)
                choice = parse_confirmation_choice(text, allow_grant=allow)
                self._confirm_result = choice
                self._input_buffer.reset()
                self._confirm_event.set()
                return
            if busy:
                return
            self._input_buffer.reset()
            self._pending_line = text
            self._line_event.set()

        @kb.add("escape", "enter")
        def _newline(event: Any) -> None:
            self._input_buffer.insert_text("\n")

        @kb.add("c-c")
        def _cancel(event: Any) -> None:
            with self._lock:
                busy = self.state.busy or self.state.awaiting_confirmation
            if busy:
                if self._on_cancel:
                    self._on_cancel()
                self.notify_cancelled()
                if self.state.awaiting_confirmation:
                    self._confirm_result = "cancel"
                    self._confirm_event.set()
                return
            if self._input_buffer.text:
                self._input_buffer.reset()
                return
            now = time.monotonic()
            if now - self._last_ctrl_c < 1.5:
                self.stop(0)
            else:
                self._last_ctrl_c = now
                self.show_info("Press Ctrl+C again to quit, or Ctrl+X Q")

        @kb.add("c-t")
        def _transcript(event: Any) -> None:
            self._toggle_transcript()

        @kb.add("c-x")
        def _palette(event: Any) -> None:
            self._palette_armed = True
            self.show_info(shortcut_help_text())

        @kb.add("c-x", "h")
        def _help(event: Any) -> None:
            self._palette_armed = False
            self.show_info(shortcuts_help(unicode=self.unicode))

        @kb.add("c-x", "m")
        def _mode(event: Any) -> None:
            self._palette_armed = False
            with self._lock:
                if self.state.busy or self.state.awaiting_confirmation:
                    self.show_info("Mode switch only while idle.")
                    return
            if self._on_mode_toggle:
                new_mode = self._on_mode_toggle()
                if new_mode:
                    with self._lock:
                        self.state.mode = new_mode  # type: ignore[assignment]
                    self.show_info(f"Mode: {new_mode}")

        @kb.add("c-x", "d")
        def _diff(event: Any) -> None:
            self._palette_armed = False
            if self._on_diff:
                text = self._on_diff()
                self.show_info(text or "No pending or recorded mutation diff.")

        @kb.add("c-x", "u")
        def _undo(event: Any) -> None:
            self._palette_armed = False
            if self._on_undo:
                text = self._on_undo()
                self.show_info(text or "Nothing to undo.")

        @kb.add("c-x", "e")
        def _expand(event: Any) -> None:
            self._palette_armed = False
            with self._lock:
                cell = self.state.toggle_selected_expand()
                if cell is None:
                    msg = "No expandable cell."
                else:
                    self._cache.invalidate_cell(cell.cell_id)
                    label = cell.title or cell.kind.value
                    state = "Expanded" if cell.expanded else "Collapsed"
                    msg = f"{state} · {label}"
            self.show_info(msg)

        @kb.add("c-x", "j")
        def _next_cell(event: Any) -> None:
            self._palette_armed = False
            with self._lock:
                cell = self.state.select_next_expandable()
                msg = (
                    f"Selected · {cell.title or cell.kind.value}"
                    if cell
                    else "No expandable cell."
                )
            self.show_info(msg)

        @kb.add("c-x", "k")
        def _prev_cell(event: Any) -> None:
            self._palette_armed = False
            with self._lock:
                cell = self.state.select_prev_expandable()
                msg = (
                    f"Selected · {cell.title or cell.kind.value}"
                    if cell
                    else "No expandable cell."
                )
            self.show_info(msg)

        @kb.add("c-x", "t")
        def _transcript_cx(event: Any) -> None:
            self._palette_armed = False
            self._toggle_transcript()

        @kb.add("c-x", "q")
        def _quit(event: Any) -> None:
            self._palette_armed = False
            with self._lock:
                if self.state.busy or self.state.awaiting_confirmation:
                    self.show_info("Cancel active work before quitting.")
                    return
            if self._on_quit:
                self._on_quit()
            self.stop(0)

        @kb.add("pageup")
        def _page_up(event: Any) -> None:
            with self._lock:
                self.state.scroll_away()
                self._scroll_offset += 10

        @kb.add("pagedown")
        def _page_down(event: Any) -> None:
            with self._lock:
                self._scroll_offset = max(0, self._scroll_offset - 10)
                if self._scroll_offset == 0:
                    self.state.scroll_to_bottom()

        @kb.add("c-end")
        def _end(event: Any) -> None:
            with self._lock:
                self._scroll_offset = 0
                self.state.scroll_to_bottom()

        return kb

    def debug_metrics(self) -> dict[str, Any]:
        """Presentation metrics for tests — never model/session input."""
        snap = self.metrics.snapshot()
        snap["cache"] = self._cache.metrics.snapshot()
        snap["queue"] = {
            "enqueued": self._queue.metrics.enqueued,
            "dequeued": self._queue.metrics.dequeued,
            "coalesced": self._queue.metrics.coalesced,
            "max_depth": self._queue.metrics.max_depth,
            "priority_flushes": self._queue.metrics.priority_flushes,
        }
        return snap
