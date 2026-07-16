"""Presentation boundary for the xsimon terminal workspace (Phase 5.5).

Core agent/tools/execution emit semantic facts and live fragments here.
Renderers own all terminal I/O. Semantic events never store ANSI or UI state.
"""

from __future__ import annotations

from xsimon.ui.contracts import (
    ConfirmationPort,
    ConfirmationRequest,
    LiveUpdateSink,
    NullPresentation,
    PresentationSink,
)
from xsimon.ui.selection import UiMode, resolve_ui_mode, terminal_capable

__all__ = [
    "ConfirmationPort",
    "ConfirmationRequest",
    "LiveUpdateSink",
    "NullPresentation",
    "PresentationSink",
    "UiMode",
    "resolve_ui_mode",
    "terminal_capable",
]
