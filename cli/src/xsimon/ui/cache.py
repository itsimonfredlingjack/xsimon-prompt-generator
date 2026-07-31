"""Bounded render cache for committed Signal Console cells (Phase 9)."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class CacheKey:
    """Every input that can change a committed cell's rendered output.

    A field missing here is a stale-cell bug waiting for someone to add a
    toggle. ``unicode`` and ``show_timestamps`` were both absent even though
    the first selects the entire glyph vocabulary (``▎`` vs ``|``, ``✓`` vs
    ``+``) and the second adds or removes the timestamp — neither is toggled at
    runtime today, but ``density`` sits in this key precisely because it is, so
    the rule was already understood and these two were simply outside it.
    """

    cell_id: str
    cell_revision: int
    terminal_width: int
    theme_id: str
    density: str
    color_depth: str
    expanded_state: bool
    renderer_version: str
    unicode: bool = True
    show_timestamps: bool = True

    def as_tuple(self) -> tuple[Any, ...]:
        return (
            self.cell_id,
            self.cell_revision,
            self.terminal_width,
            self.theme_id,
            self.density,
            self.color_depth,
            self.expanded_state,
            self.renderer_version,
            self.unicode,
            self.show_timestamps,
        )


@dataclass
class CacheMetrics:
    hits: int = 0
    misses: int = 0
    evictions: int = 0
    rendered_cells: int = 0

    def snapshot(self) -> dict[str, int]:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "evictions": self.evictions,
            "rendered_cells": self.rendered_cells,
        }


class RenderCache:
    """LRU cache of rendered presentation fragments for committed cells.

    Values are presentation-only (plain text or formatted-text tuples).
    Never persisted to sessions or semantic ledgers.
    """

    def __init__(self, *, max_entries: int = 256) -> None:
        self.max_entries = max(1, int(max_entries))
        self._store: OrderedDict[tuple[Any, ...], Any] = OrderedDict()
        self.metrics = CacheMetrics()

    def __len__(self) -> int:
        return len(self._store)

    def get(self, key: CacheKey) -> Any | None:
        t = key.as_tuple()
        if t in self._store:
            self._store.move_to_end(t)
            self.metrics.hits += 1
            return self._store[t]
        self.metrics.misses += 1
        return None

    def put(self, key: CacheKey, value: Any) -> None:
        t = key.as_tuple()
        if t in self._store:
            self._store.move_to_end(t)
            self._store[t] = value
        else:
            self._store[t] = value
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)
                self.metrics.evictions += 1
        self.metrics.rendered_cells += 1

    def invalidate_width(self) -> int:
        """Drop all entries (width-dependent). Returns count removed."""
        n = len(self._store)
        self._store.clear()
        self.metrics.evictions += n
        return n

    def invalidate_theme(self) -> int:
        return self.invalidate_width()

    def invalidate_density(self) -> int:
        return self.invalidate_width()

    def invalidate_cell(self, cell_id: str) -> int:
        keys = [k for k in self._store if k[0] == cell_id]
        for k in keys:
            del self._store[k]
            self.metrics.evictions += 1
        return len(keys)

    def clear(self) -> None:
        n = len(self._store)
        self._store.clear()
        self.metrics.evictions += n
