"""Syntax styles must survive into finalized interactive assistant fragments.

Loss path (pre-fix):
  highlight_code_fragments → (never called for cells)
  finalize_markdown_display(color=False) → plain string
  render_assistant_text → every line class:text.primary
  format_cell_fragments → FormattedTextControl
"""

from __future__ import annotations

import pytest

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.presentation import cell_from_plain_dict, stamp_cell_presentation
from xsimon.ui.renderables import format_cell, format_cell_fragments, fragments_to_text
from xsimon.ui.syntax import has_pygments, highlight_code_fragments
from xsimon.ui.theme import resolve_theme


CODE_BODY = (
    "Here is a helper:\n"
    "```python\n"
    "def greet(name):\n"
    '    return "hi"  # note\n'
    "```\n"
    "Done."
)

CODE_STYLES = {
    "class:code.keyword",
    "class:code.string",
    "class:code.comment",
}


def _assistant_cell(
    body: str = CODE_BODY,
    *,
    status: CellStatus = CellStatus.SUCCESS,
    language: str | None = None,
) -> object:
    meta = {}
    if language:
        meta["language"] = language
    cell = make_cell(
        CellKind.ASSISTANT_RESPONSE,
        body=body,
        status=status,
        meta=meta,
        expandable=True,
    )
    stamp_cell_presentation(cell)
    return cell


def _styles(frags) -> set[str]:
    return {s for s, t in frags if s and str(t)}


@pytest.mark.skipif(not has_pygments(), reason="pygments required for syntax styles")
def test_highlight_helper_emits_code_token_styles():
    """Baseline: the helper itself is not the bug."""
    frags = highlight_code_fragments(
        'def greet(name):\n    return "hi"  # note\n', "python"
    )
    styles = _styles(frags)
    assert "class:code.keyword" in styles
    assert "class:code.string" in styles
    assert "class:code.comment" in styles


@pytest.mark.skipif(not has_pygments(), reason="pygments required for syntax styles")
def test_finalized_assistant_cell_keeps_code_styles_in_fragments():
    """Regression: styles must reach format_cell_fragments (interactive path)."""
    cell = _assistant_cell()
    assert cell.status is CellStatus.SUCCESS
    frags = format_cell_fragments(cell, unicode=True, finalize_syntax=True)
    styles = _styles(frags)
    # Must not be flattened to only brand + text.primary
    assert "class:code.keyword" in styles
    assert "class:code.string" in styles
    assert "class:code.comment" in styles
    # Prose outside the fence stays primary / brand
    assert "class:brand" in styles
    text = fragments_to_text(frags)
    assert "def greet" in text
    assert "Done." in text


@pytest.mark.skipif(not has_pygments(), reason="pygments required for syntax styles")
def test_plain_parity_with_highlighted_assistant():
    """Plain path is unstyled text; must match fragment text join."""
    cell = _assistant_cell()
    plain = format_cell(cell, unicode=True, finalize_syntax=True)
    frags = format_cell_fragments(cell, unicode=True, finalize_syntax=True)
    assert fragments_to_text(frags) == plain
    # Plain output must not embed style class names
    assert "class:code" not in plain
    assert "def greet" in plain


@pytest.mark.skipif(not has_pygments(), reason="pygments required for syntax styles")
def test_streaming_active_assistant_does_not_highlight():
    cell = _assistant_cell(status=CellStatus.ACTIVE)
    frags = format_cell_fragments(cell, unicode=True, finalize_syntax=True)
    styles = _styles(frags)
    assert not (styles & CODE_STYLES)


@pytest.mark.skipif(not has_pygments(), reason="pygments required for syntax styles")
def test_resume_plain_dict_assistant_still_highlights():
    raw = {
        "cell_id": "as1",
        "kind": "assistant_response",
        "status": "success",
        "body": CODE_BODY,
        "meta": {},
    }
    cell = cell_from_plain_dict(raw)
    frags = format_cell_fragments(cell, unicode=True, finalize_syntax=True)
    styles = _styles(frags)
    assert CODE_STYLES <= styles


@pytest.mark.skipif(not has_pygments(), reason="pygments required for syntax styles")
def test_expanded_and_collapsed_assistant_both_keep_styles():
    """Assistant fences are not strip-collapsed; both expansion states highlight."""
    cell = _assistant_cell()
    cell.expandable = True
    cell.expanded = False
    collapsed_styles = _styles(
        format_cell_fragments(cell, unicode=True, finalize_syntax=True)
    )
    cell.expanded = True
    expanded_styles = _styles(
        format_cell_fragments(cell, unicode=True, finalize_syntax=True)
    )
    assert CODE_STYLES <= collapsed_styles
    assert CODE_STYLES <= expanded_styles


@pytest.mark.skipif(not has_pygments(), reason="pygments required for syntax styles")
def test_code_presentation_kind_keeps_styles():
    cell = _assistant_cell(
        body='def x():\n    return "y"  # z\n',
        language="python",
    )
    frags = format_cell_fragments(cell, unicode=True, finalize_syntax=True)
    styles = _styles(frags)
    assert "class:code.keyword" in styles
    assert "class:code.string" in styles
    assert "class:code.comment" in styles


@pytest.mark.skipif(not has_pygments(), reason="pygments required for syntax styles")
def test_theme_maps_code_token_classes():
    """Theme tables expose the style classes the fragments reference."""
    for name in ("xsimon", "system", "mono"):
        _tid, tokens = resolve_theme(name, color=True)
        d = tokens.to_style_dict()
        assert "code.keyword" in d
        assert "code.string" in d
        assert "code.comment" in d
    # Mono still maps classes (values may be bold/italic/empty — fallback OK)
    _tid, mono = resolve_theme("mono", color=True)
    md = mono.to_style_dict()
    assert "code.keyword" in md
    # NO_COLOR / color=False forces mono theme
    tid, forced = resolve_theme("xsimon", color=False)
    assert tid == "mono"
    assert "code.keyword" in forced.to_style_dict()


def test_mono_fallback_without_pygments_styles_is_plain_safe(monkeypatch):
    """When pygments is unavailable, fragments stay style-empty but text-complete."""
    import xsimon.ui.syntax as syntax
    import xsimon.ui.cell_renderers as cr

    monkeypatch.setattr(syntax, "has_pygments", lambda: False)
    # cell_renderers imported finalize helpers at module level — patch both
    monkeypatch.setattr(cr, "has_pygments", lambda: False, raising=False)

    cell = _assistant_cell()
    # Force re-import path through syntax.has_pygments inside helpers
    frags = format_cell_fragments(cell, unicode=True, finalize_syntax=True)
    styles = _styles(frags)
    assert not (styles & CODE_STYLES)
    plain = format_cell(cell, unicode=True, finalize_syntax=True)
    assert fragments_to_text(frags) == plain
    assert "def greet" in plain


@pytest.mark.skipif(not has_pygments(), reason="pygments required for syntax styles")
def test_finalize_syntax_false_skips_highlight_styles():
    cell = _assistant_cell()
    frags = format_cell_fragments(cell, unicode=True, finalize_syntax=False)
    styles = _styles(frags)
    assert not (styles & CODE_STYLES)
    assert "def greet" in fragments_to_text(frags)
