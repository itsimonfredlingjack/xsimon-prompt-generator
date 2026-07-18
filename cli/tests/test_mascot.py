"""Tethered Relay mascot — Phase 9.1 deterministic tests."""

from __future__ import annotations

from xsimon.ui.mascot import (
    EXPECTED_ASCII_WIDTH,
    EXPECTED_UNICODE_WIDTH,
    MASCOT_NAME,
    MascotState,
    MascotVariant,
    cell_width,
    compact_indicator,
    get_frame,
    layout_home,
    map_status_to_mascot_state,
    pad_to_width,
    select_variant,
    strip_ansi,
    validate_variant,
)


def test_mascot_name():
    assert MASCOT_NAME == "Tethered Relay"


def test_unicode_frames_fixed_rectangle():
    m = validate_variant(MascotVariant.UNICODE)
    assert m.valid, m.notes
    assert m.rows == 6
    assert m.measured_width == 13
    assert m.measured_width == EXPECTED_UNICODE_WIDTH
    for state in MascotState:
        fr = get_frame(MascotVariant.UNICODE, state)
        assert fr.rows == 6
        assert fr.width == 13
        for line in fr.lines:
            assert "\t" not in line
            assert cell_width(line) == 13
            assert line == pad_to_width(line.rstrip(), 13)


def test_ascii_frames_fixed_rectangle():
    m = validate_variant(MascotVariant.ASCII)
    assert m.valid, m.notes
    assert m.rows == 6
    assert m.measured_width == 15
    assert m.measured_width == EXPECTED_ASCII_WIDTH
    for state in MascotState:
        fr = get_frame(MascotVariant.ASCII, state)
        assert fr.rows == 6
        assert fr.width == 15
        for line in fr.lines:
            assert all(ord(c) < 128 for c in line)
            assert cell_width(line) == 15


def test_signal_motif_and_no_face():
    idle = get_frame(MascotVariant.UNICODE, MascotState.IDLE)
    blob = "\n".join(idle.lines)
    assert "▰ ▱ ▰" in blob or "▰" in blob
    # Single sensor diamond, not two eyes / mouth
    assert "☺" not in blob
    assert "😊" not in blob
    # Working denser band
    work = get_frame(MascotVariant.UNICODE, MascotState.WORKING)
    assert "▰▰▱▰▰" in "\n".join(work.lines)
    # Approval external bang
    appr = get_frame(MascotVariant.UNICODE, MascotState.APPROVAL_REQUIRED)
    assert appr.lines[0].rstrip() == "!"


def test_feet_and_tether_stable_across_states():
    # Body rows 2–5 (0-index) must share feet/tether columns for fixed silhouette
    frames = [
        get_frame(MascotVariant.UNICODE, s)
        for s in MascotState
    ]
    # Last two body lines (feet + tether row) identical across states
    for i in (4, 5):
        bodies = {fr.lines[i] for fr in frames}
        assert len(bodies) == 1, f"row {i} shifted: {bodies}"


def test_ascii_signal_motif():
    idle = "\n".join(get_frame(MascotVariant.ASCII, MascotState.IDLE).lines)
    assert "# . #" in idle
    work = "\n".join(get_frame(MascotVariant.ASCII, MascotState.WORKING).lines)
    assert "##.##" in work


def test_cell_width_ignores_ansi():
    raw = "hello"
    styled = "\x1b[31mhello\x1b[0m"
    assert cell_width(raw) == 5
    assert cell_width(styled) == 5
    assert strip_ansi(styled) == "hello"


def test_measurement_not_len():
    # Space-padded art line: len may equal width here, but we use cell_width
    line = "█ ▰  ▱  ▰ █─┐"
    assert cell_width(line) == 13
    assert cell_width(line) == len(line)  # all 1-cell in this art


def test_select_variant_auto_and_explicit():
    v, reason = select_variant("ascii")
    assert v is MascotVariant.ASCII
    v, reason = select_variant(
        "auto",
        unicode_enabled=True,
        encoding="utf-8",
        plain=False,
        term="xterm-256color",
        environ={},
    )
    assert v is MascotVariant.UNICODE
    v, reason = select_variant(
        "auto",
        unicode_enabled=True,
        encoding="ascii",
        plain=False,
        environ={},
    )
    assert v is MascotVariant.ASCII
    v, reason = select_variant("auto", plain=True, environ={})
    assert v is MascotVariant.ASCII
    v, reason = select_variant("auto", term="dumb", environ={})
    assert v is MascotVariant.ASCII


def test_map_status():
    assert map_status_to_mascot_state(status="Idle") is MascotState.IDLE
    assert map_status_to_mascot_state(status="Thinking", busy=True) is MascotState.WORKING
    assert map_status_to_mascot_state(status="Reading", busy=True) is MascotState.WORKING
    assert (
        map_status_to_mascot_state(awaiting_confirmation=True)
        is MascotState.APPROVAL_REQUIRED
    )
    assert (
        map_status_to_mascot_state(status="Awaiting approval")
        is MascotState.APPROVAL_REQUIRED
    )


def test_compact_indicators_have_text():
    work = compact_indicator(
        state=MascotState.WORKING, activity="reading"
    ).lower()
    assert "read" in work or "working" in work
    appr = compact_indicator(state=MascotState.APPROVAL_REQUIRED).lower()
    assert "approval" in appr
    assert "failed" in compact_indicator(failed=True).lower()
    assert "offline" in compact_indicator(offline=True).lower()
    # Not glyph-only
    assert "xsimon" in compact_indicator(state=MascotState.IDLE)


def test_layout_wide_stacked_omit():
    text = [
        "  ▰ ▱ ▰",
        "  xsimon 0.9.0",
        "  Local coding agent",
        "  gemma · llama.cpp",
    ]
    wide = layout_home(
        text,
        terminal_width=80,
        variant=MascotVariant.UNICODE,
        state=MascotState.IDLE,
    )
    assert wide.mode.value == "wide"
    blob = "\n".join(wide.lines)
    assert "xsimon" in blob
    assert "◇" in blob or "▄▄▄◇" in blob

    narrow = layout_home(
        text,
        terminal_width=max(wide.measured_mascot_width + 6, 30),
        variant=MascotVariant.UNICODE,
        state=MascotState.IDLE,
    )
    # Either stacked or wide depending on text width; must not crop
    assert narrow.mode.value in {"stacked", "wide", "omit"}
    for line in narrow.lines:
        # Full frame lines when present aren't truncated mid-glyph
        assert "\t" not in line

    tiny = layout_home(
        text,
        terminal_width=10,
        variant=MascotVariant.UNICODE,
        state=MascotState.IDLE,
    )
    assert tiny.mode.value == "omit"


def test_no_mascot_in_semantic_export():
    # Frame lines are presentation; to_plain dict of cells must not include them
    from xsimon.ui.state import UIState, append_user_task

    s = UIState()
    append_user_task(s, "hello")
    d = s.committed_cells[0].to_plain_dict()
    art = "\n".join(get_frame(MascotVariant.UNICODE, MascotState.IDLE).lines)
    assert art not in str(d)
    assert "Tethered" not in str(d)
    assert "▄▄▄◇" not in d["body"]
    assert "████" not in d["body"]


def test_home_shell_includes_tethered_relay():
    from xsimon.ui.shell import format_home_workspace

    home = format_home_workspace(
        model="gemma-4",
        workspace="/home/simon/xsimon-agent",
        width=88,
        unicode=True,
        version="0.9.0",
        mascot_state=MascotState.IDLE,
    )
    assert "xsimon 0.9.0" in home
    assert "◇" in home or "▄▄▄◇" in home
    assert "▰" in home
    # Idle receiver
    assert "╱" in home
    # Working state changes crown only
    work = format_home_workspace(
        model="gemma-4",
        workspace="/home/simon/xsimon-agent",
        width=88,
        unicode=True,
        mascot_state=MascotState.WORKING,
    )
    assert "╲│╱" in work or "◆" in work
