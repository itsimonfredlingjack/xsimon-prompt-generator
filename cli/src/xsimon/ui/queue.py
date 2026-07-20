"""Thread-safe presentation UI event queue with coalescing (Phase 9).

Presentation-only. Does not replace the semantic event ledger.
Worker threads enqueue lightweight updates; the UI thread drains, reduces,
and issues a single invalidate.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class UiUpdateKind(StrEnum):
    ASSISTANT_FRAGMENT = "assistant_fragment"
    COMMAND_STDOUT = "command_stdout"
    COMMAND_STDERR = "command_stderr"
    ACTIVITY_TEXT = "activity_text"
    ELAPSED = "elapsed"
    SPINNER = "spinner"
    # Priority — flush coalescing window
    EVENT = "event"
    STATUS = "status"
    FINALIZE = "finalize"
    ERROR = "error"
    INFO = "info"
    USER_MESSAGE = "user_message"
    TOOL_SUMMARY = "tool_summary"
    PREVIEW = "preview"
    CANCELLED = "cancelled"
    CONFIRMATION = "confirmation"
    MODE_CHANGE = "mode_change"
    THEME_CHANGE = "theme_change"
    DENSITY_CHANGE = "density_change"
    SHUTDOWN = "shutdown"


# Updates that may coalesce within a window (same kind)
_COALESCABLE = frozenset(
    {
        UiUpdateKind.ASSISTANT_FRAGMENT,
        UiUpdateKind.COMMAND_STDOUT,
        UiUpdateKind.COMMAND_STDERR,
        UiUpdateKind.ACTIVITY_TEXT,
        UiUpdateKind.ELAPSED,
        UiUpdateKind.SPINNER,
    }
)

_PRIORITY = frozenset(
    {
        UiUpdateKind.EVENT,
        UiUpdateKind.STATUS,
        UiUpdateKind.FINALIZE,
        UiUpdateKind.ERROR,
        UiUpdateKind.USER_MESSAGE,
        UiUpdateKind.PREVIEW,
        UiUpdateKind.CANCELLED,
        UiUpdateKind.CONFIRMATION,
        UiUpdateKind.MODE_CHANGE,
        UiUpdateKind.THEME_CHANGE,
        UiUpdateKind.DENSITY_CHANGE,
        UiUpdateKind.SHUTDOWN,
        UiUpdateKind.INFO,
        UiUpdateKind.TOOL_SUMMARY,
    }
)


@dataclass(slots=True)
class UiUpdate:
    kind: UiUpdateKind
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    event_kind: str = ""
    priority: bool = False
    enqueued_at: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        if self.kind in _PRIORITY:
            self.priority = True


@dataclass
class QueueMetrics:
    enqueued: int = 0
    dequeued: int = 0
    coalesced: int = 0
    max_depth: int = 0
    priority_flushes: int = 0


class UiEventQueue:
    """Bounded, thread-safe presentation queue."""

    def __init__(
        self,
        *,
        coalesce_ms: float = 50.0,
        max_depth: int = 10_000,
    ) -> None:
        self.coalesce_ms = max(0.0, float(coalesce_ms))
        self.max_depth = max(16, int(max_depth))
        self._q: deque[UiUpdate] = deque()
        self._lock = threading.RLock()
        self._not_empty = threading.Condition(self._lock)
        self._closed = False
        self.metrics = QueueMetrics()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._not_empty.notify_all()

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def depth(self) -> int:
        with self._lock:
            return len(self._q)

    def enqueue(self, update: UiUpdate) -> bool:
        """Enqueue a presentation update. Returns False if closed/dropped."""
        with self._lock:
            if self._closed:
                return False
            # Bound: drop oldest coalescable fragments if over capacity
            while len(self._q) >= self.max_depth:
                dropped = False
                for i, u in enumerate(self._q):
                    if u.kind in _COALESCABLE and not u.priority:
                        del self._q[i]
                        dropped = True
                        break
                if not dropped:
                    # Drop oldest non-priority if still full
                    if self._q and not self._q[0].priority:
                        self._q.popleft()
                    else:
                        break
            self._q.append(update)
            self.metrics.enqueued += 1
            depth = len(self._q)
            if depth > self.metrics.max_depth:
                self.metrics.max_depth = depth
            self._not_empty.notify()
            return True

    def enqueue_fragment(self, text: str) -> bool:
        return self.enqueue(UiUpdate(kind=UiUpdateKind.ASSISTANT_FRAGMENT, text=text))

    def enqueue_stdout(self, text: str) -> bool:
        return self.enqueue(UiUpdate(kind=UiUpdateKind.COMMAND_STDOUT, text=text))

    def enqueue_stderr(self, text: str) -> bool:
        return self.enqueue(UiUpdate(kind=UiUpdateKind.COMMAND_STDERR, text=text))

    def enqueue_event(self, kind: str, data: dict[str, Any] | None = None) -> bool:
        return self.enqueue(
            UiUpdate(
                kind=UiUpdateKind.EVENT,
                event_kind=kind,
                data=dict(data or {}),
                priority=True,
            )
        )

    def drain(
        self,
        *,
        force: bool = False,
        now: float | None = None,
    ) -> list[UiUpdate]:
        """Drain ready updates with coalescing of high-frequency fragments.

        When *force* is True (priority path / shutdown), drain everything and
        coalesce adjacent coalescable fragments of the same kind.
        """
        t = now if now is not None else time.monotonic()
        with self._lock:
            if not self._q:
                return []

            has_priority = any(u.priority for u in self._q)
            if not force and not has_priority and self.coalesce_ms > 0:
                oldest = self._q[0].enqueued_at
                if (t - oldest) * 1000.0 < self.coalesce_ms:
                    # Only coalescable items and window not elapsed
                    if all(u.kind in _COALESCABLE for u in self._q):
                        return []

            raw = list(self._q)
            self._q.clear()
            if has_priority or force:
                self.metrics.priority_flushes += 1

        coalesced = _coalesce(raw)
        self.metrics.dequeued += len(coalesced)
        self.metrics.coalesced += max(0, len(raw) - len(coalesced))
        return coalesced

    def drain_all(self) -> list[UiUpdate]:
        return self.drain(force=True)


def _coalesce(updates: list[UiUpdate]) -> list[UiUpdate]:
    """Merge adjacent coalescable updates of the same kind; preserve order."""
    if not updates:
        return []
    out: list[UiUpdate] = []
    for u in updates:
        if (
            out
            and u.kind in _COALESCABLE
            and out[-1].kind is u.kind
            and not u.priority
            and not out[-1].priority
        ):
            prev = out[-1]
            out[-1] = UiUpdate(
                kind=prev.kind,
                text=prev.text + u.text,
                data={**prev.data, **u.data},
                event_kind=prev.event_kind,
                priority=False,
                enqueued_at=prev.enqueued_at,
            )
        else:
            out.append(u)
    return out
