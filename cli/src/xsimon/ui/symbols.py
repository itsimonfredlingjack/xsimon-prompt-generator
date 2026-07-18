"""Signal-flow grammar symbols and brand lockup for the xsimon Signal Console."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SignalSymbols:
    ready: str  # idle / local
    active: str  # thinking / running
    step: str  # substep / observation
    decision: str  # approval required
    verified: str  # completed
    failed: str  # failed / blocked / stale
    rail_mid: str
    rail_end: str
    user_top: str
    user_mid: str
    user_bot: str
    # Compact brand bars (secondary mark)
    brand: str
    # Mini face glyph for working header (from mascot)
    face: str


UNICODE_SYMBOLS = SignalSymbols(
    ready="◇",
    active="✦",
    step="├─",
    decision="◆",
    verified="✓",
    failed="!",
    rail_mid="│",
    rail_end="╰─",
    user_top="╭─",
    user_mid="│",
    user_bot="╰─",
    brand="▰ ▱ ▰",
    face="◈",
)

ASCII_SYMBOLS = SignalSymbols(
    ready="o",
    active="*",
    step="|-",
    decision=">",
    verified="+",
    failed="!",
    rail_mid="|",
    rail_end="`-",
    user_top="+-",
    user_mid="|",
    user_bot="`-",
    brand="[=]",
    face="@",
)


def get_symbols(*, unicode: bool = True) -> SignalSymbols:
    return UNICODE_SYMBOLS if unicode else ASCII_SYMBOLS


def brand_mark(*, unicode: bool = True) -> str:
    """Compact signal bars — secondary product mark."""
    return get_symbols(unicode=unicode).brand


def face_mark(*, unicode: bool = True) -> str:
    """Mini figure glyph for headers (pairs with full home mascot)."""
    return get_symbols(unicode=unicode).face
