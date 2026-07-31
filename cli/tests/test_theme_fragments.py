"""Semantic color fragments for Signal Console (presentation only)."""

from __future__ import annotations

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.renderables import (
    format_cell,
    format_cell_fragments,
    fragments_to_text,
)
from xsimon.ui.shell import (
    format_home_workspace_fragments,
    format_working_header_fragments,
)
from xsimon.ui.theme import resolve_theme


def _styles(frags) -> set[str]:
    return {s for s, t in frags if s and t}


def test_fragment_text_matches_format_cell():
    cases = [
        make_cell(CellKind.USER_TASK, body="Find auth"),
        make_cell(
            CellKind.ASSISTANT_RESPONSE,
            body="Hello\nworld",
            status=CellStatus.SUCCESS,
        ),
        make_cell(CellKind.TOOL_GROUP, title="Working", status=CellStatus.SUCCESS),
        make_cell(CellKind.EDIT_PREVIEW, title="a.py"),
        make_cell(CellKind.COMMAND_PREVIEW, title="pytest"),
        make_cell(
            CellKind.VALIDATION_RESULT,
            summary="ok",
            status=CellStatus.SUCCESS,
        ),
        make_cell(CellKind.ERROR, body="boom"),
        make_cell(CellKind.COMPLETION, summary="done"),
    ]
    cases[2].steps = [
        {"tool": "grep", "label": "grep x", "status": "success"},
        {"tool": "read_file", "label": "read", "status": "failed"},
    ]
    cases[3].details = "+ new\n- old\n context"
    cases[3].meta = {"fingerprint": "abc"}

    for cell in cases:
        plain = format_cell(cell, unicode=True)
        frags = format_cell_fragments(cell, unicode=True)
        assert fragments_to_text(frags) == plain, cell.kind


def test_user_and_brand_styles():
    user = make_cell(CellKind.USER_TASK, body="hi")
    us = _styles(format_cell_fragments(user))
    assert "class:text.muted" in us
    assert "class:text.primary" in us

    asst = make_cell(
        CellKind.ASSISTANT_RESPONSE, body="ok", status=CellStatus.SUCCESS
    )
    assert "class:brand" in _styles(format_cell_fragments(asst))


def test_tool_timeline_status_colors():
    cell = make_cell(CellKind.TOOL_GROUP, title="Work", status=CellStatus.ACTIVE)
    cell.steps = [
        {"tool": "grep", "label": "g", "status": "success"},
        {"tool": "read_file", "label": "r", "status": "running"},
        {"tool": "shell", "label": "s", "status": "failed"},
    ]
    styles = _styles(format_cell_fragments(cell))
    assert "class:status.success" in styles
    assert "class:accent" in styles
    assert "class:status.error" in styles


def test_approval_and_diff_colors():
    edit = make_cell(CellKind.EDIT_PREVIEW, title="a.py")
    edit.details = "+ added\n- removed"
    frags = format_cell_fragments(edit)
    styles = _styles(frags)
    assert "class:status.warning" in styles
    assert "class:diff.added" in styles
    assert "class:diff.removed" in styles


def test_failure_and_completion():
    err = make_cell(CellKind.ERROR, body="nope")
    assert "class:status.error" in _styles(format_cell_fragments(err))
    done = make_cell(CellKind.COMPLETION, summary="all good")
    assert "class:status.success" in _styles(format_cell_fragments(done))


def test_xsimon_theme_has_real_colors():
    tid, tokens = resolve_theme(
        "xsimon",
        color=True,
        environ={"COLORTERM": "truecolor", "TERM": "xterm-256color"},
    )
    assert tid == "xsimon"
    d = tokens.to_style_dict()
    assert "#" in d["brand"] or "cyan" in d["brand"]
    assert "#" in d["status.success"] or "green" in d["status.success"]


def test_home_and_header_fragments_colored():
    home = format_home_workspace_fragments(
        model="gemma",
        workspace="/tmp/repo",
        online=True,
        width=100,
        unicode=True,
    )
    assert fragments_to_text(home)
    assert any(s for s, _ in home if s.startswith("class:"))

    header = format_working_header_fragments(
        model="gemma",
        workspace="/tmp/repo",
        branch="main",
        online=True,
        width=100,
        unicode=True,
        context_label="ctx 90%",
        approval="ask",
    )
    assert "class:brand" in _styles(header)


def test_no_bare_parent_class_shadows_a_namespaced_one():
    """prompt_toolkit resolves style classes hierarchically.

    A rule for `status` also applies to `status.success` / `.warning` / `.error`.
    A legacy `"status": footer` alias (footer is "reverse") therefore rendered
    every ✓ / ◆ / ✗ row in the transcript as a reversed slab of solid colour.
    Any bare key that is also the prefix of a dotted one repeats that bug.
    """
    from xsimon.ui.theme import MONO_THEME, SYSTEM_THEME, XSIMON_THEME

    for theme in (XSIMON_THEME, SYSTEM_THEME, MONO_THEME):
        keys = set(theme.to_style_dict())
        namespaces = {k.split(".", 1)[0] for k in keys if "." in k}
        assert not (keys & namespaces), (
            f"bare style keys shadow a namespace: {sorted(keys & namespaces)}"
        )


def test_status_tokens_do_not_invert_the_terminal():
    from prompt_toolkit.styles import Style

    from xsimon.ui.theme import XSIMON_THEME

    d = XSIMON_THEME.to_style_dict()
    style = Style([(k, v) for k, v in d.items()])
    for cls in ("status.success", "status.warning", "status.error"):
        attrs = style.get_attrs_for_style_str(f"class:{cls}")
        assert not attrs.reverse, f"{cls} renders as a reversed block"
        assert not attrs.bgcolor, f"{cls} paints a background band"


def _luminance(hex_colour: str) -> float:
    """WCAG relative luminance of a #rrggbb value."""
    h = hex_colour.lstrip("#")
    parts = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in parts]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _saturation(hex_colour: str) -> float:
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))
    hi, lo = max(r, g, b), min(r, g, b)
    if hi == lo:
        return 0.0
    light = (hi + lo) / 2
    return (hi - lo) / (2 - hi - lo) if light > 0.5 else (hi - lo) / (hi + lo)


def _hex(token: str) -> str:
    """First #rrggbb in a style string."""
    import re

    from xsimon.ui.theme import XSIMON_THEME

    m = re.search(r"#[0-9a-fA-F]{6}", XSIMON_THEME.to_style_dict()[token])
    assert m, f"{token} carries no hex colour"
    return m.group(0)


def test_emphasis_hierarchy_ranks_the_answer_above_the_receipts():
    """The ordering is the design, not an accident of colour picking.

    Success used to sit brighter than supporting text, so a screen of receipts
    out-shouted the answer they were about.
    """
    order = ["md.heading", "text.primary", "text.secondary", "status.success", "text.muted"]
    lums = [_luminance(_hex(t)) for t in order]
    for (a, la), (b, lb) in zip(zip(order, lums), zip(order[1:], lums[1:]), strict=False):
        assert la > lb, f"{a} ({la:.3f}) must outrank {b} ({lb:.3f})"


def test_colour_is_spent_on_exceptions_not_on_confirmations():
    """Warning and error interrupt a read; success confirms the expected."""
    assert _saturation(_hex("status.success")) < 0.35
    assert _saturation(_hex("status.warning")) > 0.6
    assert _saturation(_hex("status.error")) > 0.6


def test_mono_does_not_bold_the_expected_case():
    from xsimon.ui.theme import MONO_THEME

    d = MONO_THEME.to_style_dict()
    assert d["status.success"] == ""
    assert "bold" in d["status.warning"] and "bold" in d["status.error"]


def test_truecolor_is_detected_for_terminals_that_omit_colorterm():
    """prompt_toolkit only inspects TERM for dumb/linux, then defaults to 256.

    On a 24-bit terminal that quantization is not neutral: it compressed the
    luminance gap between text.secondary and status.success from 0.064 to 0.016,
    which is the exact distinction the emphasis hierarchy is built on.
    """
    from xsimon.ui.theme import supports_truecolor

    assert supports_truecolor(environ={"COLORTERM": "truecolor"})
    assert supports_truecolor(environ={"COLORTERM": "24bit"})
    assert supports_truecolor(environ={"TERM": "xterm-ghostty"})
    assert supports_truecolor(environ={"TERM": "xterm-kitty"})
    assert supports_truecolor(environ={"TERM": "wezterm"})
    assert supports_truecolor(environ={"TERM": "xterm-direct"})

    assert not supports_truecolor(environ={"TERM": "xterm-256color"})
    assert not supports_truecolor(environ={"TERM": "dumb"})
    assert not supports_truecolor(environ={})


def test_inline_code_does_not_out_shout_the_sentence_it_is_in():
    """Inline code is texture inside prose, not emphasis.

    It sat at saturation 0.95 against prose at 0.05 — luminance was already
    below the body text, but saturation is what shouts.
    """
    assert _saturation(_hex("code.inline")) < 0.5
    assert _luminance(_hex("code.inline")) <= _luminance(_hex("text.primary"))
    assert _saturation(_hex("code.inline")) < _saturation(_hex("status.warning"))
