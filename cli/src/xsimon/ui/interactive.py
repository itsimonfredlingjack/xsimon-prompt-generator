"""Interactive terminal workspace using prompt_toolkit."""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from typing import Any, TextIO

from xsimon.confirm_ui import parse_confirmation_choice
from xsimon.ui.contracts import ConfirmationChoice, ConfirmationRequest
from xsimon.ui.keybindings import shortcut_help_text
from xsimon.ui.renderables import (
    format_live,
    format_scroll_item,
    shortcuts_help,
    status_line,
    use_color,
    use_unicode,
)
from xsimon.ui.state import (
    ItemKind,
    ScrollItem,
    StatusState,
    UIState,
    append_assistant_fragment,
    append_command_stream,
    finalize_assistant,
    reduce_event,
)

try:
    from prompt_toolkit import Application
    from prompt_toolkit.buffer import Buffer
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
    from prompt_toolkit.styles import Style

    HAS_PROMPT_TOOLKIT = True
except ImportError:  # pragma: no cover
    HAS_PROMPT_TOOLKIT = False


class InteractivePresentation:
    """Full workspace: scrollback, live activity, composer, status line.

    Agent work runs on a worker thread; the prompt_toolkit app owns the TTY.
    """

    def __init__(
        self,
        *,
        unicode: bool = True,
        color: bool = True,
        model_label: str = "",
        mode: str = "agent",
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
        self.unicode = use_unicode(enabled=unicode)
        self.color = use_color() and color
        self.state = UIState(mode=mode if mode in {"agent", "chat"} else "agent")
        if model_label:
            self.state.model_label = model_label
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
        self._invalidate_scheduled = False

    # --- PresentationSink ---

    def publish_event(self, kind: str, **data: Any) -> None:
        with self._lock:
            reduce_event(self.state, kind, data)
        self._invalidate()

    def assistant_fragment(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            append_assistant_fragment(self.state, text)
            self.state.set_status(StatusState.THINKING)
        self._invalidate()

    def command_stdout(self, text: str) -> None:
        with self._lock:
            append_command_stream(self.state, stream="stdout", text=text)
        self._invalidate()

    def command_stderr(self, text: str) -> None:
        with self._lock:
            append_command_stream(self.state, stream="stderr", text=text)
        self._invalidate()

    def set_status(self, state: str, **meta: Any) -> None:
        with self._lock:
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
        self._invalidate()

    def clear_status(self) -> None:
        with self._lock:
            self.state.set_status(StatusState.IDLE)
            self.state.busy = False
        self._invalidate()

    def finalize_activity(self, *, cancelled: bool = False) -> None:
        with self._lock:
            finalize_assistant(self.state, cancelled=cancelled)
            if self.state.live is not None and self.state.live.kind != "assistant":
                # Convert remaining live to scrollback if meaningful
                live = self.state.live
                self.state.append_item(
                    ScrollItem(
                        kind=ItemKind.INFO,
                        title=live.title,
                        body=(live.body or live.stdout or "")[:2000],
                        status="cancelled" if cancelled else "",
                    )
                )
                self.state.clear_live()
        self._invalidate()

    def show_error(self, message: str) -> None:
        with self._lock:
            self.state.append_item(
                ScrollItem(kind=ItemKind.ERROR, title="error", body=message)
            )
        self._invalidate()

    def show_info(self, message: str) -> None:
        with self._lock:
            self.state.append_item(
                ScrollItem(kind=ItemKind.INFO, title="info", body=message)
            )
        self._invalidate()

    def show_user_message(self, text: str) -> None:
        with self._lock:
            self.state.append_item(
                ScrollItem(kind=ItemKind.USER, title="User", body=text)
            )
        self._invalidate()

    def show_tool_summary(self, name: str, summary: str) -> None:
        with self._lock:
            self.state.append_item(
                ScrollItem(
                    kind=ItemKind.TOOL, title=name, body=summary, status="success"
                )
            )
        self._invalidate()

    def show_preview(self, text: str) -> None:
        from xsimon.ui.state import LiveActivity

        with self._lock:
            self.state.append_item(
                ScrollItem(kind=ItemKind.INFO, title="Preview", body=text)
            )
            self.state.live = LiveActivity(
                kind="confirm", title="Awaiting approval", body=text
            )
            self.state.set_status(StatusState.AWAITING_APPROVAL)
            self.state.awaiting_confirmation = True
        self._invalidate()

    def notify_cancelled(self) -> None:
        with self._lock:
            self.state.set_status(StatusState.CANCELLING)
        self._invalidate()

    # --- ConfirmationPort ---

    def request_confirmation(self, request: ConfirmationRequest) -> ConfirmationChoice:
        self.show_preview(request.preview_text)
        self._confirm_request = request
        self._confirm_result = "deny"
        self._confirm_event.clear()
        with self._lock:
            self.state.awaiting_confirmation = True
            grant = "  [g]rant" if request.allow_grant else ""
            self.state.confirmation_choices = (
                f"[a]pprove  [d]eny  [c]ancel{grant}"
            )
        self._invalidate()
        # Wait for composer decision on UI thread
        while not self._confirm_event.wait(timeout=0.1):
            if not self._running:
                return "cancel"
        with self._lock:
            self.state.awaiting_confirmation = False
            self.state.confirmation_choices = ""
        return self._confirm_result

    # --- Line input for slash commands / messages ---

    def read_line(self, prompt: str = "› ") -> str:
        """Block until the user submits a line (or EOF/quit)."""
        self._pending_line = None
        self._line_event.clear()
        with self._lock:
            self.state.busy = False
        self._invalidate()
        while not self._line_event.wait(timeout=0.1):
            if not self._running:
                raise EOFError
        if self._pending_line is None:
            raise EOFError
        return self._pending_line

    def run(self, session_fn: Callable[[InteractivePresentation], int]) -> int:
        """Run prompt_toolkit app; session_fn drives the agent loop on a thread."""
        kb = self._build_keybindings()
        layout = self._build_layout()
        style = Style.from_dict(
            {
                "status": "reverse",
                "composer": "bold",
                "frame": "#888888",
            }
        )
        self._app = Application(
            layout=layout,
            key_bindings=kb,
            style=style,
            full_screen=True,
            mouse_support=False,
            erase_when_done=True,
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
            t.join(timeout=2.0)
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
        # prompt_toolkit Application restores on exit; belt-and-suspenders
        try:
            sys.stdout.write("\x1b[?25h")  # show cursor
            sys.stdout.flush()
        except Exception:
            pass

    def _invalidate(self) -> None:
        app = self._app
        if app is None:
            return

        def _do() -> None:
            try:
                app.invalidate()
            except Exception:
                pass

        try:
            app.call_from_executor(_do)
        except Exception:
            try:
                _do()
            except Exception:
                pass

    def _history_text(self) -> str:
        with self._lock:
            lines: list[str] = []
            for item in self.state.scrollback:
                lines.append(format_scroll_item(item, unicode=self.unicode))
                lines.append("")
            live = format_live(self.state, unicode=self.unicode)
            if live:
                lines.append(live)
            if self.state.new_activity_while_scrolled:
                lines.append("↓ new activity below")
            text = "\n".join(lines).rstrip()
            if self._scroll_offset > 0 and text:
                # Simple line-based scroll: hide last N lines when scrolled up
                all_lines = text.splitlines()
                cut = min(self._scroll_offset, max(0, len(all_lines) - 1))
                if cut:
                    text = "\n".join(all_lines[:-cut] if cut else all_lines)
            return text or "xsimon — interactive workspace"

    def _status_text(self) -> str:
        with self._lock:
            base = status_line(self.state, unicode=self.unicode)
            hints = "Ctrl+C cancel · Ctrl+X shortcuts"
            if self.state.awaiting_confirmation and self.state.confirmation_choices:
                return f"{self.state.confirmation_choices}    {base}"
            return f"{hints}    {base}"

    def _composer_prompt(self) -> str:
        with self._lock:
            if self.state.awaiting_confirmation:
                return "confirm> "
            if self.state.busy:
                return "(busy) › "
            return "› "

    def _build_layout(self) -> Layout:
        history_control = FormattedTextControl(
            lambda: self._history_text(),
            focusable=False,
            show_cursor=False,
        )
        history_window = Window(
            content=history_control,
            wrap_lines=True,
            always_hide_cursor=True,
        )

        def composer_prompt_text() -> str:
            return self._composer_prompt()

        prompt_window = Window(
            content=FormattedTextControl(composer_prompt_text),
            width=Dimension.exact(10),
            align=WindowAlign.LEFT,
        )
        input_window = Window(
            content=BufferControl(buffer=self._input_buffer),
            height=Dimension(min=1, max=6),
            wrap_lines=True,
        )
        composer = VSplit([prompt_window, input_window])

        status_window = Window(
            content=FormattedTextControl(self._status_text),
            height=1,
            style="class:status",
        )

        root = HSplit(
            [
                history_window,
                Window(height=1, char="─", style="class:frame"),
                composer,
                status_window,
            ]
        )
        return Layout(root, focused_element=input_window)

    def _build_keybindings(self) -> KeyBindings:
        kb = KeyBindings()

        @kb.add("enter")
        def _submit(event: Any) -> None:
            with self._lock:
                awaiting = self.state.awaiting_confirmation
                busy = self.state.busy and not awaiting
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
                # Do not start a second turn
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
            # Idle: clear non-empty input, else double Ctrl-C to quit
            if self._input_buffer.text:
                self._input_buffer.reset()
                return
            now = time.monotonic()
            if now - self._last_ctrl_c < 1.5:
                self.stop(0)
            else:
                self._last_ctrl_c = now
                self.show_info("Press Ctrl+C again to quit, or Ctrl+X Q")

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
