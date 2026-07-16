"""Append-only in-memory event ledger with JSONL-compatible serialization."""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from xsimon.redaction import redact


@dataclass(frozen=True, slots=True)
class ActionEvent:
    """Immutable ledger entry. Payload is redacted at append time."""

    kind: str
    timestamp: float
    sequence: int = 0
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def event_type(self) -> str:
        return self.kind

    @property
    def safe_payload(self) -> dict[str, Any]:
        return self.data

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "timestamp": self.timestamp,
            "event_type": self.kind,
            "safe_payload": self.data,
        }

    def to_jsonl(self) -> str:
        """Exactly one JSON object suitable for one JSONL line."""
        return json.dumps(self.to_dict(), ensure_ascii=False, default=str)


class EventLedger:
    """Process-local ordered event log. Not persisted to disk."""

    def __init__(self, *, clock: Any | None = None) -> None:
        self._events: list[ActionEvent] = []
        self._seq = 0
        self._clock = clock

    def __len__(self) -> int:
        return len(self._events)

    def clear(self) -> None:
        self._events.clear()
        self._seq = 0

    def append(self, kind: str, **data: Any) -> ActionEvent:
        """Append a redacted, immutable event. Mutating input later is safe."""
        self._seq += 1
        ts = self._clock.time() if self._clock is not None else time.time()
        # Deep-redact a copy so caller mutations and secrets cannot leak.
        safe = redact(dict(data))
        if not isinstance(safe, dict):
            safe = {"value": safe}
        event = ActionEvent(
            kind=kind,
            timestamp=ts,
            sequence=self._seq,
            data=safe,
        )
        self._events.append(event)
        return event

    def all(self) -> tuple[ActionEvent, ...]:
        return tuple(self._events)

    def kinds(self) -> list[str]:
        return [e.kind for e in self._events]

    def of_kind(self, kind: str) -> Sequence[ActionEvent]:
        return [e for e in self._events if e.kind == kind]

    def to_jsonl(self) -> str:
        return "\n".join(e.to_jsonl() for e in self._events)


# Shared process-level ledger (also used per-agent-run via explicit instance).
PROCESS_LEDGER = EventLedger()
