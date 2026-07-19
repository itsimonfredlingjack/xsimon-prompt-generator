"""Presentation performance metrics (tests/debug only — never session/model)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def percentile(samples: list[float], p: float) -> float | None:
    """Nearest-rank percentile for p in [0, 100]. Empty → None."""
    if not samples:
        return None
    if p <= 0:
        return min(samples)
    if p >= 100:
        return max(samples)
    ordered = sorted(samples)
    # nearest-rank
    k = max(1, int(round(p / 100.0 * len(ordered))))
    return ordered[min(len(ordered), k) - 1]


@dataclass
class RedrawMetrics:
    queued_updates: int = 0
    coalesced_updates: int = 0
    invalidate_calls: int = 0
    render_passes: int = 0
    active_cell_renders: int = 0
    committed_cache_hits: int = 0
    committed_cache_misses: int = 0
    max_queue_depth: int = 0
    render_duration_ms_total: float = 0.0
    spinner_frames: int = 0
    # Latency samples (ms) — capped ring buffers for p50/p95
    render_samples_ms: list[float] = field(default_factory=list)
    event_to_visible_ms: list[float] = field(default_factory=list)
    input_latency_ms: list[float] = field(default_factory=list)
    resize_latency_ms: list[float] = field(default_factory=list)
    _max_samples: int = 512

    def _push(self, bucket: list[float], value: float) -> None:
        if value < 0:
            return
        bucket.append(value)
        if len(bucket) > self._max_samples:
            del bucket[: len(bucket) - self._max_samples]

    def record_render_ms(self, ms: float) -> None:
        self.render_duration_ms_total += ms
        self._push(self.render_samples_ms, ms)

    def record_event_to_visible_ms(self, ms: float) -> None:
        self._push(self.event_to_visible_ms, ms)

    def record_input_latency_ms(self, ms: float) -> None:
        self._push(self.input_latency_ms, ms)

    def record_resize_latency_ms(self, ms: float) -> None:
        self._push(self.resize_latency_ms, ms)

    def latency_summary(self) -> dict[str, Any]:
        def pack(samples: list[float]) -> dict[str, float | int | None]:
            return {
                "n": len(samples),
                "p50_ms": percentile(samples, 50),
                "p95_ms": percentile(samples, 95),
                "max_ms": max(samples) if samples else None,
            }

        return {
            "render": pack(self.render_samples_ms),
            "event_to_visible": pack(self.event_to_visible_ms),
            "input": pack(self.input_latency_ms),
            "resize": pack(self.resize_latency_ms),
        }

    def snapshot(self) -> dict[str, float | int | dict[str, Any]]:
        return {
            "queued_updates": self.queued_updates,
            "coalesced_updates": self.coalesced_updates,
            "invalidate_calls": self.invalidate_calls,
            "render_passes": self.render_passes,
            "active_cell_renders": self.active_cell_renders,
            "committed_cache_hits": self.committed_cache_hits,
            "committed_cache_misses": self.committed_cache_misses,
            "max_queue_depth": self.max_queue_depth,
            "render_duration_ms_total": round(self.render_duration_ms_total, 3),
            "spinner_frames": self.spinner_frames,
            "latency": self.latency_summary(),
        }


@dataclass
class UiPreferences:
    """Durable-capable UI preferences (only those in config may persist)."""

    theme: str = "xsimon"
    density: str = "comfortable"  # compact | comfortable
    animations: str = "auto"  # auto | on | off
    alternate_screen: str = "auto"  # auto | always | never
    terminal_title: bool = True
    live_history_lines: int = 1000
    redraw_interval_ms: int = 50
    show_timestamps: bool = True
    color: bool = True
    unicode: bool = True
    charset: str = "auto"  # auto | unicode | ascii
