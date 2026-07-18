"""Tethered Relay — presentation-only xsimon mascot (Phase 9.1).

Product identity for the Signal Console home surface. Not an agent, not
semantic state, not persisted. Uses terminal-cell measurement (wcwidth).

Name: Tethered Relay
States: idle | working | approval_required
Variants: unicode | ascii
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

# ---------------------------------------------------------------------------
# Terminal-cell measurement (never use bare len() for layout)
# ---------------------------------------------------------------------------

try:
    from wcwidth import wcswidth as _wcswidth
    from wcwidth import wcwidth as _wcwidth
except ImportError:  # pragma: no cover

    def _wcwidth(ch: str) -> int:  # type: ignore[misc]
        if not ch or ch < " ":
            return 0 if ch in {"\n", "\r", "\t"} else -1
        # East Asian Width approximation
        o = ord(ch)
        if o < 0x1100:
            return 1
        return 1

    def _wcswidth(s: str) -> int:  # type: ignore[misc]
        total = 0
        for ch in s:
            w = _wcwidth(ch)
            if w < 0:
                return -1
            total += w
        return total


_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\].*?\x07|\x1b[PX^_].*?\x1b\\")


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def cell_width(text: str) -> int:
    """Terminal cell width of unstyled text. -1 if unmeasurable."""
    clean = strip_ansi(text)
    if "\t" in clean:
        return -1
    w = _wcswidth(clean)
    return int(w) if w is not None else -1


def pad_to_width(text: str, width: int) -> str:
    """Right-pad logical text to *width* terminal cells (no trailing art spaces required)."""
    clean = strip_ansi(text).rstrip("\n")
    cur = cell_width(clean)
    if cur < 0:
        return clean
    if cur >= width:
        return clean
    return clean + (" " * (width - cur))


# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------


class MascotVariant(StrEnum):
    UNICODE = "unicode"
    ASCII = "ascii"


class MascotState(StrEnum):
    IDLE = "idle"
    WORKING = "working"
    APPROVAL_REQUIRED = "approval_required"


class MascotLayoutMode(StrEnum):
    WIDE = "wide"  # text | gap | mascot
    STACKED = "stacked"  # mascot above text
    OMIT = "omit"  # compact identity only


class CharsetMode(StrEnum):
    AUTO = "auto"
    UNICODE = "unicode"
    ASCII = "ascii"


VALID_CHARSETS = frozenset(m.value for m in CharsetMode)

MASCOT_NAME = "Tethered Relay"
INTER_COLUMN_GAP = 4
UNICODE_ROWS = 6
ASCII_ROWS = 6
# Research estimates; measured canonical widths recorded after validation
EXPECTED_UNICODE_WIDTH = 13
EXPECTED_ASCII_WIDTH = 15


# ---------------------------------------------------------------------------
# Approved artwork (logical lines, no required trailing spaces, no tabs)
# ---------------------------------------------------------------------------

# Idle — Unicode (filled body; 6×13 measured)
_U_IDLE: tuple[str, ...] = (
    "╱",
    "  ▄▄▄◇▄▄▄",
    "▄█████████▄",
    "█ ▰  ▱  ▰ █─┐",
    "▀█████████▀ │",
    "  ╝     ╚  └╴",
)

# Working — Unicode (crown, sensor, signal band only; feet/tether fixed)
_U_WORKING: tuple[str, ...] = (
    "╲│╱",
    "  ▄▄▄◆▄▄▄",
    "▄█████████▄",
    "█  ▰▰▱▰▰  █─┐",
    "▀█████████▀ │",
    "  ╝     ╚  └╴",
)

# Approval — Unicode (external ! only)
_U_APPROVAL: tuple[str, ...] = (
    "!",
    "  ▄▄▄◇▄▄▄",
    "▄█████████▄",
    "█ ▰  ▱  ▰ █─┐",
    "▀█████████▀ │",
    "  ╝     ╚  └╴",
)

# Idle — ASCII (filled body; 6×15 measured)
_A_IDLE: tuple[str, ...] = (
    "/",
    "  .---*---.",
    "/#########\\",
    "| # . # . # |--",
    "\\#########/   |",
    '  "     "     \'',
)

# Working — ASCII (crown, sensor, signal band only; feet/tether fixed)
_A_WORKING: tuple[str, ...] = (
    r"\|/",
    "  .---O---.",
    "/#########\\",
    "| # ##.## # |--",
    "\\#########/   |",
    '  "     "     \'',
)

# Approval — ASCII (external ! only)
_A_APPROVAL: tuple[str, ...] = (
    "!",
    "  .---*---.",
    "/#########\\",
    "| # . # . # |--",
    "\\#########/   |",
    '  "     "     \'',
)

_FRAMES: dict[tuple[MascotVariant, MascotState], tuple[str, ...]] = {
    (MascotVariant.UNICODE, MascotState.IDLE): _U_IDLE,
    (MascotVariant.UNICODE, MascotState.WORKING): _U_WORKING,
    (MascotVariant.UNICODE, MascotState.APPROVAL_REQUIRED): _U_APPROVAL,
    (MascotVariant.ASCII, MascotState.IDLE): _A_IDLE,
    (MascotVariant.ASCII, MascotState.WORKING): _A_WORKING,
    (MascotVariant.ASCII, MascotState.APPROVAL_REQUIRED): _A_APPROVAL,
}


@dataclass(frozen=True, slots=True)
class MascotMetrics:
    variant: MascotVariant
    rows: int
    measured_width: int
    expected_width: int
    valid: bool
    notes: str = ""


@dataclass(frozen=True, slots=True)
class MascotFrame:
    """One fixed-rectangle frame — logical unstyled lines."""

    variant: MascotVariant
    state: MascotState
    lines: tuple[str, ...]  # already right-padded to measured_width
    width: int
    rows: int


@dataclass(frozen=True, slots=True)
class MascotLayout:
    mode: MascotLayoutMode
    lines: tuple[str, ...]
    variant: MascotVariant
    state: MascotState
    measured_mascot_width: int
    required_wide_width: int


# ---------------------------------------------------------------------------
# Validation & frame construction
# ---------------------------------------------------------------------------


def _raw_art(variant: MascotVariant, state: MascotState) -> tuple[str, ...]:
    return _FRAMES[(variant, state)]


def validate_variant(variant: MascotVariant) -> MascotMetrics:
    """Validate all states share one measured rectangle for *variant*."""
    expected = (
        EXPECTED_UNICODE_WIDTH
        if variant is MascotVariant.UNICODE
        else EXPECTED_ASCII_WIDTH
    )
    expected_rows = UNICODE_ROWS if variant is MascotVariant.UNICODE else ASCII_ROWS
    widths: list[int] = []
    notes: list[str] = []
    for state in MascotState:
        art = _raw_art(variant, state)
        if len(art) != expected_rows:
            notes.append(f"{state}: rows={len(art)} expected={expected_rows}")
        for i, line in enumerate(art):
            if "\t" in line:
                notes.append(f"{state} L{i}: tab")
            w = cell_width(line)
            if w < 0:
                notes.append(f"{state} L{i}: unmeasurable")
            else:
                widths.append(w)
            for ch in line:
                cw = _wcwidth(ch)
                if cw is not None and cw < 0:
                    notes.append(f"{state}: invalid width glyph {ch!r}")
                if cw is not None and cw > 1:
                    notes.append(f"{state}: wide glyph {ch!r} w={cw}")
    if not widths:
        return MascotMetrics(variant, expected_rows, 0, expected, False, "; ".join(notes))
    measured = max(widths)
    # All states must reach the same max (padding will equalize)
    state_maxes: list[int] = []
    for state in MascotState:
        art = _raw_art(variant, state)
        state_maxes.append(max(cell_width(ln) for ln in art))
    if len(set(state_maxes)) != 1:
        notes.append(f"state width drift: {state_maxes}")
    if measured != expected:
        notes.append(
            f"measured_width={measured} research_estimate={expected} "
            f"(using measured as canonical)"
        )
    # Hard failures only: unmeasurable glyphs, tabs, width drift
    hard = [
        n
        for n in notes
        if "unmeasurable" in n or "tab" in n or "invalid" in n or "drift" in n
    ]
    valid = len(hard) == 0 and measured > 0
    return MascotMetrics(
        variant=variant,
        rows=expected_rows,
        measured_width=measured,
        expected_width=expected,
        valid=valid,
        notes="; ".join(notes),
    )


def get_frame(variant: MascotVariant, state: MascotState) -> MascotFrame:
    metrics = validate_variant(variant)
    width = metrics.measured_width or (
        EXPECTED_UNICODE_WIDTH
        if variant is MascotVariant.UNICODE
        else EXPECTED_ASCII_WIDTH
    )
    raw = _raw_art(variant, state)
    padded = tuple(pad_to_width(line, width) for line in raw)
    return MascotFrame(
        variant=variant,
        state=state,
        lines=padded,
        width=width,
        rows=len(padded),
    )


def canonical_width(variant: MascotVariant) -> int:
    return validate_variant(variant).measured_width


# ---------------------------------------------------------------------------
# Charset selection
# ---------------------------------------------------------------------------


def select_variant(
    mode: str | CharsetMode = CharsetMode.AUTO,
    *,
    unicode_enabled: bool = True,
    encoding: str | None = None,
    plain: bool = False,
    term: str | None = None,
    environ: dict[str, str] | None = None,
) -> tuple[MascotVariant, str]:
    """Return (variant, reason). Never returns broken Unicode art."""
    env = environ if environ is not None else os.environ
    m = CharsetMode(mode) if not isinstance(mode, CharsetMode) else mode
    term = (term if term is not None else env.get("TERM") or "").lower()
    enc = (encoding or getattr(sys.stdout, "encoding", None) or "utf-8").lower()

    if m is CharsetMode.ASCII:
        return MascotVariant.ASCII, "explicit ascii"

    if plain or term in {"", "dumb", "unknown"}:
        if m is CharsetMode.UNICODE:
            # Explicit unicode in plain: try, fallback if invalid
            met = validate_variant(MascotVariant.UNICODE)
            if met.valid and "utf" in enc and unicode_enabled:
                return MascotVariant.UNICODE, "explicit unicode (plain capable)"
            return MascotVariant.ASCII, "plain/dumb fallback to ascii"
        return MascotVariant.ASCII, "plain or dumb term"

    if m is CharsetMode.UNICODE:
        if not unicode_enabled or "utf" not in enc:
            return MascotVariant.ASCII, "unicode requested but encoding/settings forbid"
        met = validate_variant(MascotVariant.UNICODE)
        if not met.valid:
            return MascotVariant.ASCII, f"unicode measurement invalid: {met.notes}"
        return MascotVariant.UNICODE, "explicit unicode"

    # auto
    if not unicode_enabled:
        return MascotVariant.ASCII, "auto: unicode disabled"
    if "utf" not in enc:
        return MascotVariant.ASCII, "auto: non-utf encoding"
    if env.get("XSIMON_ASCII", "").lower() in {"1", "true", "yes"}:
        return MascotVariant.ASCII, "auto: XSIMON_ASCII"
    met = validate_variant(MascotVariant.UNICODE)
    if not met.valid:
        return MascotVariant.ASCII, f"auto: unicode invalid ({met.notes})"
    return MascotVariant.UNICODE, "auto: utf-8 unicode ok"


# ---------------------------------------------------------------------------
# State mapping (presentation adapter)
# ---------------------------------------------------------------------------


def map_status_to_mascot_state(
    *,
    status: str = "Idle",
    busy: bool = False,
    awaiting_confirmation: bool = False,
) -> MascotState:
    """Map UI/product status labels into the three mascot states."""
    if awaiting_confirmation:
        return MascotState.APPROVAL_REQUIRED
    st = (status or "").lower()
    if "approval" in st or "await" in st:
        return MascotState.APPROVAL_REQUIRED
    if busy or st in {
        "thinking",
        "reading",
        "searching",
        "preparing edit",
        "running",
        "cancelling",
    }:
        # Cancelling uses compact indicator in active work; home rarely busy+cancel
        if st == "cancelling":
            return MascotState.WORKING
        return MascotState.WORKING
    if st in {"failed", "offline"}:
        # Full body stays idle-pose-ish; callers use compact indicator
        return MascotState.IDLE
    return MascotState.IDLE


def uses_compact_indicator_only(status: str) -> bool:
    st = (status or "").lower()
    return st in {"failed", "offline"} or "block" in st or "stale" in st


def compact_indicator(
    *,
    state: MascotState | None = None,
    status: str = "",
    activity: str = "",
    unicode: bool = True,
    failed: bool = False,
    offline: bool = False,
    blocked: bool = False,
    stale: bool = False,
) -> str:
    """One-line signal indicator for active work (not full body)."""
    if failed:
        return "!  xsimon · failed"
    if offline:
        return "!  xsimon · offline"
    if blocked:
        return "!  xsimon · blocked"
    if stale:
        return "!  xsimon · stale preview"
    if state is MascotState.APPROVAL_REQUIRED or "approval" in (status or "").lower():
        return "◇! xsimon · approval required" if unicode else "o! xsimon · approval required"
    if state is MascotState.WORKING or activity:
        sensor = "◆─" if unicode else "*-"
        act = activity or status or "working"
        return f"{sensor} xsimon · {act}"
    sensor = "◇─" if unicode else "o-"
    return f"{sensor} xsimon"


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------


def layout_home(
    text_lines: list[str],
    *,
    terminal_width: int,
    variant: MascotVariant,
    state: MascotState = MascotState.IDLE,
    gap: int = INTER_COLUMN_GAP,
) -> MascotLayout:
    """Compose home lockup + Tethered Relay with measured widths."""
    frame = get_frame(variant, state)
    mw = frame.width
    text_w = 0
    for line in text_lines:
        w = cell_width(line)
        if w > text_w:
            text_w = w
    required_wide = text_w + gap + mw

    # Very narrow: omit full mascot
    if terminal_width < mw + 4:
        return MascotLayout(
            mode=MascotLayoutMode.OMIT,
            lines=tuple(text_lines),
            variant=variant,
            state=state,
            measured_mascot_width=mw,
            required_wide_width=required_wide,
        )

    # Wide: side-by-side when it fits
    if terminal_width >= required_wide and terminal_width >= text_w + gap + mw:
        height = max(len(text_lines), frame.rows)
        left = list(text_lines) + [""] * (height - len(text_lines))
        right = list(frame.lines) + [pad_to_width("", mw)] * (height - frame.rows)
        out: list[str] = []
        for L, R in zip(left, right):
            lw = cell_width(L)
            if lw < 0:
                lw = len(L)
            pad = max(gap, terminal_width - lw - mw)
            # Keep at least gap; don't force flush-right into overflow
            if lw + gap + mw > terminal_width:
                pad = gap
            line = L + (" " * pad) + R.rstrip()
            # Safety: if still over width, fall through to stacked
            if cell_width(line) > terminal_width:
                return _stacked(text_lines, frame, variant, state, required_wide)
            out.append(line)
        return MascotLayout(
            mode=MascotLayoutMode.WIDE,
            lines=tuple(out),
            variant=variant,
            state=state,
            measured_mascot_width=mw,
            required_wide_width=required_wide,
        )

    # Narrow: stack mascot above text (centered when room)
    return _stacked(text_lines, frame, variant, state, required_wide)


def _stacked(
    text_lines: list[str],
    frame: MascotFrame,
    variant: MascotVariant,
    state: MascotState,
    required_wide: int,
) -> MascotLayout:
    fig = list(frame.lines)
    # Indent figure slightly for balance
    indent = "  "
    fig_block = [indent + line.rstrip() for line in fig]
    out = fig_block + [""] + list(text_lines)
    return MascotLayout(
        mode=MascotLayoutMode.STACKED,
        lines=tuple(out),
        variant=variant,
        state=state,
        measured_mascot_width=frame.width,
        required_wide_width=required_wide,
    )


def compact_identity_lines(
    *,
    version: str,
    tagline: str = "Local coding agent",
    model_line: str = "",
    unicode: bool = True,
) -> list[str]:
    """Very-narrow / omit-mascot product identity."""
    sensor = "◇─" if unicode else "o-"
    lines = [f"{sensor} xsimon {version}", tagline]
    if model_line:
        lines.append(model_line)
    return lines


# ---------------------------------------------------------------------------
# Renderer façade
# ---------------------------------------------------------------------------


@dataclass
class MascotRenderer:
    """Owns charset selection, frames, and home layout. Presentation only."""

    charset_mode: str = "auto"
    unicode_enabled: bool = True
    plain: bool = False
    variant: MascotVariant = MascotVariant.UNICODE
    selection_reason: str = ""
    warning: str = ""

    def __post_init__(self) -> None:
        self.refresh_variant()

    def refresh_variant(self, *, encoding: str | None = None) -> None:
        v, reason = select_variant(
            self.charset_mode,
            unicode_enabled=self.unicode_enabled,
            encoding=encoding,
            plain=self.plain,
        )
        if (
            self.charset_mode in {"unicode", CharsetMode.UNICODE}
            and v is MascotVariant.ASCII
            and "invalid" in reason
        ):
            self.warning = "Unicode mascot unavailable; using ASCII fallback."
        else:
            self.warning = ""
        self.variant = v
        self.selection_reason = reason

    def frame(self, state: MascotState = MascotState.IDLE) -> MascotFrame:
        return get_frame(self.variant, state)

    def metrics(self) -> dict[str, Any]:
        u = validate_variant(MascotVariant.UNICODE)
        a = validate_variant(MascotVariant.ASCII)
        return {
            "name": MASCOT_NAME,
            "active_variant": self.variant.value,
            "selection_reason": self.selection_reason,
            "unicode": {
                "rows": u.rows,
                "measured_width": u.measured_width,
                "expected_width": u.expected_width,
                "valid": u.valid,
                "notes": u.notes,
            },
            "ascii": {
                "rows": a.rows,
                "measured_width": a.measured_width,
                "expected_width": a.expected_width,
                "valid": a.valid,
                "notes": a.notes,
            },
        }

    def compose_home(
        self,
        text_lines: list[str],
        *,
        terminal_width: int,
        state: MascotState = MascotState.IDLE,
    ) -> MascotLayout:
        if self.plain:
            # Plain: omit full body by default
            return MascotLayout(
                mode=MascotLayoutMode.OMIT,
                lines=tuple(text_lines),
                variant=self.variant,
                state=state,
                measured_mascot_width=canonical_width(self.variant),
                required_wide_width=0,
            )
        return layout_home(
            text_lines,
            terminal_width=terminal_width,
            variant=self.variant,
            state=state,
        )


# Back-compat aliases used by earlier shell experiments
def figure_lines(*, unicode: bool = True) -> tuple[str, ...]:
    v = MascotVariant.UNICODE if unicode else MascotVariant.ASCII
    return get_frame(v, MascotState.IDLE).lines


def mini_mark(*, unicode: bool = True) -> str:
    return "◇" if unicode else "o"


def figure_width(*, unicode: bool = True) -> int:
    v = MascotVariant.UNICODE if unicode else MascotVariant.ASCII
    return canonical_width(v)


def compose_lockup_with_figure(
    left_lines: list[str],
    *,
    unicode: bool = True,
    width: int = 80,
    gap: int = INTER_COLUMN_GAP,
) -> list[str]:
    v = MascotVariant.UNICODE if unicode else MascotVariant.ASCII
    layout = layout_home(
        left_lines,
        terminal_width=width,
        variant=v,
        state=MascotState.IDLE,
        gap=gap,
    )
    return list(layout.lines)
