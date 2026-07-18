"""Dynamic terminal-title controller (presentation only)."""

from __future__ import annotations

import re
import sys
from typing import TextIO

from xsimon.ui.symbols import get_symbols

_SAFE_RE = re.compile(r"[\x00-\x1f\x7f]+")


def sanitize_title(text: str, *, max_len: int = 48) -> str:
    t = _SAFE_RE.sub(" ", text or "").strip()
    t = re.sub(r"\s+", " ", t)
    if len(t) > max_len:
        t = t[: max_len - 1] + "…"
    return t


class TerminalTitle:
    """OSC 0 title sequences — interactive capable terminals only."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        unicode: bool = True,
        stream: TextIO | None = None,
    ) -> None:
        self.enabled = enabled
        self.unicode = unicode
        self.stream = stream or sys.stdout
        self._last: str | None = None
        self._updates = 0

    def set_status(self, status: str, *, activity: str = "", workspace: str = "") -> None:
        if not self.enabled:
            return
        sym = get_symbols(unicode=self.unicode)
        st = (status or "").lower()
        if "approval" in st or "await" in st:
            mark = sym.decision
        elif "fail" in st or "offline" in st or "block" in st:
            mark = sym.failed
        elif "idle" in st or "ready" in st or st == "":
            mark = sym.ready
        elif "cancel" in st:
            mark = sym.failed
        elif any(x in st for x in ("think", "read", "search", "run", "prepar")):
            mark = sym.active
        else:
            mark = sym.active
        ws = sanitize_title(workspace, max_len=24) if workspace else ""
        act = sanitize_title(activity or status, max_len=32)
        parts = [f"{mark} xsimon"]
        if act:
            parts.append(act)
        elif ws:
            parts.append(ws)
        title = " · ".join(parts)
        self._emit(title)

    def set_raw(self, title: str) -> None:
        if not self.enabled:
            return
        self._emit(sanitize_title(title, max_len=64))

    def restore(self) -> None:
        if not self.enabled:
            return
        # Clear to empty / default
        try:
            self.stream.write("\x1b]0;\x07")
            self.stream.flush()
        except Exception:
            pass
        self._last = None

    def _emit(self, title: str) -> None:
        if title == self._last:
            return
        try:
            # OSC 0 ; title BEL
            self.stream.write(f"\x1b]0;{title}\x07")
            self.stream.flush()
            self._last = title
            self._updates += 1
        except Exception:
            pass

    @property
    def update_count(self) -> int:
        return self._updates
