"""Signal-flow grammar symbols and brand lockup for the xsimon Signal Console."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SignalSymbols:
    """Two vocabularies, kept apart on purpose.

    **Marks** say what happened — ``ready`` / ``active`` / ``decision`` /
    ``verified`` / ``failed`` / ``step``. They sit at the head of a line and
    carry status.

    **Containment** says what a line belongs to, and there is exactly one glyph
    for it: :attr:`block_rail`. A code block's rail, a tool group's step rows
    and a summary footer are all the same idea, and used to be drawn three
    different ways — ``▎``, ``├─`` and ``╰─``. The tree connectors also implied
    a parent/child hierarchy and a "last child" that the transcript does not
    have, so the distinction cost a glyph and bought nothing.
    """

    ready: str  # idle / local
    active: str  # thinking / running
    step: str  # neutral: no outcome reported
    decision: str  # approval required
    verified: str  # completed
    failed: str  # failed / blocked / stale
    # Compact brand bars (secondary mark)
    brand: str
    # Mini face glyph for working header (from mascot)
    face: str
    # The one containment glyph. Deliberately not box corners — user/assistant
    # cells are "soft weight by design".
    block_rail: str = "▎"
    rule: str = "─"
    # List marker for prose bullets ("- item" in the model's markdown source).
    bullet: str = "•"


UNICODE_SYMBOLS = SignalSymbols(
    ready="◇",
    active="✦",
    step="·",
    decision="◆",
    verified="✓",
    failed="!",
    brand="▰ ▱ ▰",
    face="◈",
)

ASCII_SYMBOLS = SignalSymbols(
    ready="o",
    active="*",
    step="-",
    decision=">",
    verified="+",
    failed="!",
    brand="[=]",
    face="@",
    block_rail="|",
    rule="-",
    bullet="-",
)


def get_symbols(*, unicode: bool = True) -> SignalSymbols:
    return UNICODE_SYMBOLS if unicode else ASCII_SYMBOLS


def brand_mark(*, unicode: bool = True) -> str:
    """Compact signal bars — secondary product mark."""
    return get_symbols(unicode=unicode).brand


def face_mark(*, unicode: bool = True) -> str:
    """Mini figure glyph for headers (pairs with full home mascot)."""
    return get_symbols(unicode=unicode).face
