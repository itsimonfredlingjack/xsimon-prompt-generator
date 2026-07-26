"""Phase 3B-2A: GrepObservation — semantic foundation, no UI specialization.

Tests cover:
  - observation creation from event data, failure data, and tool content
  - serialization round-trip (to_meta / from_meta)
  - path, line-number, and matched-text preservation
  - Unicode, indentation, whitespace
  - zero-match, failure, truncation, and unparseable states
  - matched-file count derivation
  - enrich_grep_event does not alter other tool events
  - no ANSI or presentation data enters semantic metadata
"""

from __future__ import annotations

import json

from xsimon.ui.cells import CellKind, CellStatus, make_cell
from xsimon.ui.grep_results import (
    GrepObservation,
    enrich_grep_event,
    format_count_label,
    observation_from_event_data,
    observation_from_failure_data,
    observation_from_tool_content,
    read_grep_observation,
)

# ======================================================================
# Helpers
# ======================================================================

_CONTENT_PAYLOAD_BASE = {
    "ok": True,
    "pattern": "def ",
    "search_mode": "content",
    "skipped_files": 0,
}


def _content_payload(matches: list[dict], **overrides: object) -> str:
    d = dict(_CONTENT_PAYLOAD_BASE)
    d["count"] = len(matches)
    d["omitted"] = 0
    d["truncated"] = False
    d["matches"] = matches
    d.update(overrides)
    return json.dumps(d)


_FILENAME_PAYLOAD_BASE = {
    "ok": True,
    "pattern": r"\.py",
    "search_mode": "filename",
    "skipped_files": 0,
}


def _filename_payload(matches: list[dict], **overrides: object) -> str:
    d = dict(_FILENAME_PAYLOAD_BASE)
    d["count"] = len(matches)
    d["omitted"] = 0
    d["truncated"] = False
    d["matches"] = matches
    d.update(overrides)
    return json.dumps(d)


# ======================================================================
# 1 – Basic one match
# ======================================================================


def test_one_match():
    obs = observation_from_event_data(
        {
            "pattern": "def ",
            "matches": [{"path": "a.py", "line": 1, "text": "def foo():"}],
            "count": 1,
        }
    )
    assert obs is not None
    assert not obs.failed
    assert obs.displayed_count == 1
    assert obs.total_count == 1
    assert obs.matched_file_count == 1
    assert obs.pattern == "def "
    assert len(obs.matches) == 1
    assert obs.matches[0]["path"] == "a.py"
    assert obs.matches[0]["line"] == 1
    assert obs.matches[0]["text"] == "def foo():"
    assert format_count_label(obs) == "1 match"


# ======================================================================
# 2 – Multiple matches in one file
# ======================================================================


def test_multiple_matches_one_file():
    obs = observation_from_event_data(
        {
            "pattern": "def ",
            "matches": [
                {"path": "a.py", "line": 1, "text": "def foo():"},
                {"path": "a.py", "line": 10, "text": "def bar():"},
                {"path": "a.py", "line": 20, "text": "def baz():"},
            ],
            "count": 3,
        }
    )
    assert obs is not None
    assert obs.displayed_count == 3
    assert obs.matched_file_count == 1
    assert format_count_label(obs) == "3 matches"


# ======================================================================
# 3 – Matches in multiple files
# ======================================================================


def test_matches_multiple_files():
    obs = observation_from_event_data(
        {
            "pattern": "class ",
            "matches": [
                {"path": "a.py", "line": 1, "text": "class A:"},
                {"path": "b.py", "line": 1, "text": "class B:"},
                {"path": "c.py", "line": 1, "text": "class C:"},
            ],
            "count": 3,
        }
    )
    assert obs is not None
    assert obs.matched_file_count == 3
    assert len(obs.matches) == 3


# ======================================================================
# 4 – Exact path preservation
# ======================================================================


def test_path_preservation():
    obs = observation_from_event_data(
        {
            "pattern": "TODO",
            "matches": [
                {"path": "src/components/ui/button.tsx", "line": 42, "text": "// TODO: fix"}
            ],
            "count": 1,
        }
    )
    assert obs is not None
    assert obs.matches[0]["path"] == "src/components/ui/button.tsx"


# ======================================================================
# 5 – Line-number preservation
# ======================================================================


def test_line_number_preservation():
    obs = observation_from_event_data(
        {
            "pattern": "error",
            "matches": [
                {"path": "log.txt", "line": 999, "text": "error: out of memory"},
            ],
            "count": 1,
        }
    )
    assert obs is not None
    assert obs.matches[0]["line"] == 999


# ======================================================================
# 6 – Exact matched-text preservation
# ======================================================================


def test_matched_text_preservation():
    obs = observation_from_event_data(
        {
            "pattern": "import",
            "matches": [
                {
                    "path": "main.py",
                    "line": 1,
                    "text": "from __future__ import annotations",
                }
            ],
            "count": 1,
        }
    )
    assert obs is not None
    assert obs.matches[0]["text"] == "from __future__ import annotations"


# ======================================================================
# 7 – Indentation and whitespace preservation
# ======================================================================


def test_indentation_whitespace_preservation():
    obs = observation_from_event_data(
        {
            "pattern": "def ",
            "matches": [
                {"path": "a.py", "line": 3, "text": "    def inner():"},
            ],
            "count": 1,
        }
    )
    assert obs is not None
    assert obs.matches[0]["text"] == "    def inner():"


# ======================================================================
# 8 – Unicode query and matched content
# ======================================================================


def test_unicode_query_and_content():
    obs = observation_from_event_data(
        {
            "pattern": "über",
            "matches": [
                {
                    "path": "strings.txt",
                    "line": 5,
                    "text": "dieser Text enthält überall Umlaute",
                }
            ],
            "count": 1,
        }
    )
    assert obs is not None
    assert obs.pattern == "über"
    assert "überall" in obs.matches[0]["text"]


# ======================================================================
# 9 – No matches as successful zero result
# ======================================================================


def test_no_matches_zero_result():
    obs = observation_from_event_data(
        {
            "pattern": "ZZZNOTHING",
            "matches": [],
            "count": 0,
        }
    )
    assert obs is not None
    assert not obs.failed
    assert obs.is_empty
    assert obs.displayed_count == 0
    assert obs.total_count == 0
    assert obs.matched_file_count == 0
    assert format_count_label(obs) == "no matches"


# ======================================================================
# 10 – Failed grep
# ======================================================================


def test_failed_grep():
    obs = observation_from_failure_data(
        {
            "pattern": "[unterminated",
            "error": "Invalid search pattern: unterminated character set",
            "summary": "Invalid search pattern: unterminated character set",
        }
    )
    assert obs is not None
    assert obs.failed
    assert "Invalid search pattern" in obs.error
    assert format_count_label(obs) == "failed"
    assert obs.is_empty is False
    assert obs.displayed_count == 0
    assert obs.matched_file_count == 0


# ======================================================================
# 11 – Truncated result
# ======================================================================


def test_truncated_result():
    matches = [{"path": f"f{i}.txt", "line": 1, "text": f"match {i}"} for i in range(80)]
    obs = observation_from_event_data(
        {
            "pattern": "match",
            "matches": matches,
            "count": 80,
            "omitted": 120,
            "truncated": True,
        }
    )
    assert obs is not None
    assert obs.truncated
    assert obs.displayed_count == 80
    assert obs.total_count == 200
    assert format_count_label(obs) == "80 of 200 matches"


# ======================================================================
# 12 – Displayed count versus total count
# ======================================================================


def test_displayed_vs_total_count():
    obs = observation_from_event_data(
        {
            "pattern": "TODO",
            "matches": [{"path": "a.py", "line": 1, "text": "TODO"}],
            "count": 1,
            "omitted": 9,
            "truncated": True,
        }
    )
    assert obs is not None
    assert obs.displayed_count == 1
    assert obs.omitted == 9
    assert obs.total_count == 10


# ======================================================================
# 13 – Matched-file count derivation
# ======================================================================


def test_matched_file_count():
    obs = observation_from_event_data(
        {
            "pattern": "TODO",
            "matches": [
                {"path": "a.py", "line": 1, "text": "TODO"},
                {"path": "a.py", "line": 20, "text": "TODO"},
                {"path": "b.py", "line": 1, "text": "TODO"},
            ],
            "count": 3,
        }
    )
    assert obs is not None
    assert obs.matched_file_count == 2


def test_matched_file_count_empty():
    obs = observation_from_event_data({"pattern": "x", "matches": [], "count": 0})
    assert obs is not None
    assert obs.matched_file_count == 0


def test_matched_file_count_failed():
    obs = observation_from_failure_data({"error": "fail"})
    assert obs.matched_file_count == 0


# ======================================================================
# 14 – Serialization round-trip (to_meta / from_meta)
# ======================================================================


def test_serialization_round_trip():
    obs = GrepObservation(
        pattern="class ",
        search_mode="content",
        scope=".",
        matches=[
            {"path": "a.py", "line": 1, "text": "class A:"},
            {"path": "b.py", "line": 10, "text": "class B:"},
        ],
        displayed_count=2,
        omitted=5,
        truncated=True,
        skipped_files=1,
        duration_ms=42.5,
    )
    meta = obs.to_meta()
    restored = GrepObservation.from_meta(meta)
    assert restored is not None
    assert restored.pattern == "class "
    assert restored.search_mode == "content"
    assert len(restored.matches) == 2
    assert restored.matches[0]["path"] == "a.py"
    assert restored.matches[0]["line"] == 1
    assert restored.matches[1]["text"] == "class B:"
    assert restored.displayed_count == 2
    assert restored.omitted == 5
    assert restored.truncated is True
    assert restored.skipped_files == 1
    assert restored.duration_ms == 42.5
    assert not restored.failed
    assert restored.matched_file_count == 2


def test_serialization_round_trip_empty():
    obs = GrepObservation()
    meta = obs.to_meta()
    restored = GrepObservation.from_meta(meta)
    assert restored is not None
    assert not restored.failed
    assert restored.is_empty
    assert restored.matched_file_count == 0


def test_serialization_round_trip_failed():
    obs = GrepObservation(
        failed=True,
        error="Invalid pattern",
        pattern="[",
    )
    meta = obs.to_meta()
    restored = GrepObservation.from_meta(meta)
    assert restored is not None
    assert restored.failed
    assert restored.error == "Invalid pattern"
    assert format_count_label(restored) == "failed"


def test_from_meta_none():
    assert GrepObservation.from_meta(None) is None


def test_from_meta_not_dict():
    assert GrepObservation.from_meta("bad") is None


def test_from_meta_partial():
    meta = {"pattern": "TODO"}
    restored = GrepObservation.from_meta(meta)
    assert restored is not None
    assert restored.pattern == "TODO"
    assert not restored.failed
    assert restored.is_empty


# ======================================================================
# 15 – Persisted tool/model payload reconstruction
# ======================================================================


def test_observation_from_tool_content_success():
    content = _content_payload(
        [{"path": "a.py", "line": 1, "text": "def foo():"}],
        count=1,
    )
    obs = observation_from_tool_content(content, pattern="def ", scope=".")
    assert obs is not None
    assert not obs.failed
    assert obs.displayed_count == 1
    assert obs.matches[0]["path"] == "a.py"
    assert obs.matches[0]["line"] == 1


def test_observation_from_tool_content_zero_matches():
    content = _content_payload([], count=0)
    obs = observation_from_tool_content(content, pattern="ZZZ")
    assert obs is not None
    assert not obs.failed
    assert obs.is_empty
    assert obs.displayed_count == 0


def test_observation_from_tool_content_failure():
    content = json.dumps(
        {
            "ok": False,
            "error": "Invalid search pattern",
            "error_code": "invalid_pattern",
            "tool": "grep",
        }
    )
    obs = observation_from_tool_content(content, pattern="[")
    assert obs is not None
    assert obs.failed
    assert "Invalid search pattern" in obs.error


def test_observation_from_tool_content_truncated():
    content = _content_payload(
        [{"path": "a.py", "line": i, "text": f"line {i}"} for i in range(80)],
        count=80,
        omitted=120,
        truncated=True,
    )
    obs = observation_from_tool_content(content)
    assert obs is not None
    assert obs.truncated
    assert obs.displayed_count == 80
    assert obs.omitted == 120
    assert obs.total_count == 200


def test_observation_from_tool_content_empty_string():
    assert observation_from_tool_content("") is None
    assert observation_from_tool_content("   ") is None


def test_observation_from_tool_content_invalid_json():
    assert observation_from_tool_content("not json") is None


def test_observation_from_tool_content_non_dict_json():
    assert observation_from_tool_content("[1, 2, 3]") is None


# ======================================================================
# 16 – Unparseable legacy payload returns unavailable, not zero matches
# ======================================================================


def test_unparseable_event_data_returns_none():
    obs = observation_from_event_data({"pattern": "x"})
    assert obs is None


def test_unparseable_event_data_missing_matches():
    obs = observation_from_event_data(
        {
            "pattern": "x",
            "matches": "not a list",
            "count": 0,
        }
    )
    assert obs is None


def test_unparseable_event_data_non_dict_match():
    obs = observation_from_event_data(
        {
            "pattern": "x",
            "matches": [1, 2, 3],
            "count": 3,
        }
    )
    assert obs is None  # _parse_matches_from_payload rejects non-dict entries


def test_unparseable_tool_content_returns_none():
    assert observation_from_tool_content('{"ok": true, "matches": null}') is None


def test_unparseable_tool_content_missing_matches():
    assert observation_from_tool_content('{"ok": true, "count": 0}') is None


def test_legacy_observation_not_fabricated():
    """An unparseable grep payload must not fabricate zero matches."""
    obs = observation_from_tool_content('{"ok": true, "matches": [1, 2]}')
    assert obs is None


# ======================================================================
# 17 – Event enrichment does not alter other tool events
# ======================================================================


def test_enrich_grep_event_success():
    result = enrich_grep_event(
        _content_payload(
            [{"path": "a.py", "line": 1, "text": "def foo():"}],
            count=1,
        ),
        pattern="def ",
        scope=".",
        duration=0.5,
    )
    assert result["pattern"] == "def "
    assert result["count"] == 1
    assert len(result["matches"]) == 1
    assert result["matches"][0]["path"] == "a.py"
    assert "duration" in result
    assert "duration_ms" in result


def test_enrich_grep_event_does_not_add_tool_field():
    """enrich_grep_event must not inject a 'tool' key into the event."""
    result = enrich_grep_event(
        _content_payload([{"path": "a.py", "line": 1, "text": "x"}], count=1),
        pattern="x",
    )
    assert "tool" not in result


def test_enrich_grep_event_failure():
    result = enrich_grep_event(
        json.dumps({"ok": False, "error": "invalid pattern", "error_code": "invalid_pattern"}),
        pattern="[",
    )
    assert "error" in result


def test_enrich_grep_event_unparseable_fabricates_nothing():
    result = enrich_grep_event("not json", pattern="x")
    assert "matches" not in result
    assert "count" not in result


def test_enrich_grep_event_non_dict_json():
    result = enrich_grep_event("[1, 2]", pattern="x")
    assert "matches" not in result
    assert "count" not in result


def test_enrich_grep_event_zero_matches():
    result = enrich_grep_event(
        _content_payload([], count=0),
        pattern="ZZZ",
    )
    assert result["count"] == 0
    assert result["matches"] == []
    assert "error" not in result


# ======================================================================
# 18 – No ANSI or presentation data enters semantic metadata
# ======================================================================


def test_no_ansi_in_meta():
    obs = GrepObservation(
        pattern="def ",
        matches=[{"path": "a.py", "line": 1, "text": "def foo():"}],
        displayed_count=1,
    )
    meta = obs.to_meta()
    text = json.dumps(meta)
    assert "\x1b" not in text
    assert "\033" not in text
    assert "ansi" not in text.lower()
    assert "style" not in text
    assert "color" not in text
    assert "glyph" not in text
    assert "tree" not in text
    assert "unicode" not in meta or meta.get("unicode") is None
    assert "render" not in text


def test_no_ansi_in_enrichment():
    result = enrich_grep_event(
        _content_payload(
            [{"path": "a.py", "line": 1, "text": "def foo():"}],
            count=1,
        ),
        pattern="def ",
    )
    text = json.dumps(result)
    assert "\x1b" not in text


# ======================================================================
# Additional edge cases
# ======================================================================


def test_filename_search():
    payload = json.dumps(
        {
            "ok": True,
            "matches": [
                {"path": "a.py", "line": None, "text": "a.py"},
            ],
            "count": 1,
            "omitted": 0,
            "truncated": False,
            "pattern": "\\.py",
            "search_mode": "filename",
            "skipped_files": 0,
        }
    )
    obs = observation_from_tool_content(payload)
    assert obs is not None
    assert obs.search_mode == "filename"
    assert obs.matches[0]["line"] is None
    assert format_count_label(obs) == "1 filename match"


def test_filename_search_multiple():
    payload = json.dumps(
        {
            "ok": True,
            "matches": [
                {"path": "a.py", "line": None, "text": "a.py"},
                {"path": "b.py", "line": None, "text": "b.py"},
            ],
            "count": 2,
            "omitted": 0,
            "truncated": False,
            "pattern": "\\.py",
            "search_mode": "filename",
            "skipped_files": 0,
        }
    )
    obs = observation_from_tool_content(payload)
    assert obs is not None
    assert format_count_label(obs) == "2 filename matches"


def test_skipped_files():
    obs = observation_from_event_data(
        {
            "pattern": "x",
            "matches": [{"path": "a.txt", "line": 1, "text": "x"}],
            "count": 1,
            "skipped_files": 3,
        }
    )
    assert obs is not None
    assert obs.skipped_files == 3


def test_read_grep_observation_from_cell():
    obs = GrepObservation(
        pattern="TODO",
        matches=[{"path": "a.py", "line": 1, "text": "TODO"}],
        displayed_count=1,
    )
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    cell.meta["grep"] = obs.to_meta()
    restored = read_grep_observation(cell)
    assert restored is not None
    assert restored.pattern == "TODO"
    assert restored.matched_file_count == 1


def test_read_grep_observation_fallback():
    cell = make_cell(CellKind.TOOL_GROUP, status=CellStatus.SUCCESS)
    restored = read_grep_observation(cell)
    assert restored.failed
    assert restored.error == "grep data unavailable"


def test_read_grep_observation_non_cell():
    restored = read_grep_observation(None)
    assert restored.failed
    assert restored.error == "grep data unavailable"


def test_duration_inference_from_seconds():
    obs = observation_from_event_data(
        {
            "pattern": "x",
            "matches": [{"path": "a.py", "line": 1, "text": "x"}],
            "count": 1,
            "duration": 1.5,
        }
    )
    assert obs is not None
    assert obs.duration_ms == 1500.0


def test_duration_from_failure():
    obs = observation_from_failure_data(
        {
            "error": "fail",
            "duration": 0.5,
        }
    )
    assert obs is not None
    assert obs.duration_ms == 500.0


def test_pattern_from_scope_based_observation():
    """observation_from_event_data should capture pattern from event data."""
    obs = observation_from_event_data(
        {
            "pattern": "search term",
            "matches": [{"path": "f.txt", "line": 1, "text": "search term found"}],
            "count": 1,
            "scope": "src/",
        }
    )
    assert obs is not None
    assert obs.pattern == "search term"
    assert obs.scope == "src/"
