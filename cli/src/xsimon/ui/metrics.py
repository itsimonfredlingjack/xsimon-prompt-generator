"""Presentation performance metrics (tests/debug only — never session/model)."""

from __future__ import annotations

from dataclasses import dataclass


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

    def snapshot(self) -> dict[str, float | int]:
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
