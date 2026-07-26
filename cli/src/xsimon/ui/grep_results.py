"""Structured grep-observation for grep tool results (Phase 3B-2A).

Deliberately presentation-neutral — no ANSI, tree glyphs, styles, or
render caches.  Matches are stored as plain dicts keyed on the authoritative
fields the tool returns (path, line, text).

This module is the *semantic* foundation.  UI specialization (reducer,
renderer, collapse/expand, duplicate suppression) will be added in later
sub-phases.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from xsimon.ui.cells import Cell, CellKind, CellStatus, make_cell

__all__ = [
    "GrepObservation",
    "GREP_META_KEY",
    "observation_from_event_data",
    "observation_from_failure_data",
    "observation_from_tool_content",
    "enrich_grep_event",
    "format_count_label",
    "read_grep_observation",
    "apply_grep_to_cell",
    "cell_from_grep_observation",
    "GREP_OBSERVATION_VERSION",
    "is_pure_repetition",
    "concise_grep_summary",
    "find_recent_search_results_cell",
    "normalize_assistant_after_grep",
]

GREP_META_KEY = "grep"
GREP_OBSERVATION_VERSION = "grep-v1"

VALID_SEARCH_MODES = frozenset({"content", "filename"})


@dataclass
class GrepObservation:
    """Semantic grep observation — authoritative tool output, not rendered view.

    Every field is derived from the tool result or from the parsed tool
    arguments.  No field is derived from model prose, terminal rendering,
    or theme data.

    The ``matches`` list preserves the original per-match structure returned
    by the tool::

        {"path": str, "line": int | None, "text": str}

    ``line`` is ``None`` only for filename-mode searches.
    ``text`` is the matched line content (content mode) or the basename
    (filename mode), both as returned by the tool.
    """

    tool: str = "grep"
    pattern: str = ""
    search_mode: str = "content"
    scope: str = "."
    case_insensitive: bool = False
    matches: list[dict[str, Any]] = field(default_factory=list)
    displayed_count: int = 0
    omitted: int = 0
    truncated: bool = False
    skipped_files: int = 0
    failed: bool = False
    error: str = ""
    duration_ms: float | None = None

    # ------------------------------------------------------------------
    # Derived properties (computed from authoritative fields, never
    # from presentation state).
    # ------------------------------------------------------------------

    @property
    def is_empty(self) -> bool:
        """True when the grep ran successfully but found no matches."""
        return not self.failed and self.displayed_count == 0

    @property
    def total_count(self) -> int:
        """Total matches including those omitted due to truncation."""
        if self.failed:
            return 0
        return self.displayed_count + self.omitted

    @property
    def matched_file_count(self) -> int:
        """Number of distinct files with at least one match."""
        if self.failed or not self.matches:
            return 0
        return len({m["path"] for m in self.matches if isinstance(m.get("path"), str)})

    # ------------------------------------------------------------------
    # Serialization helpers (presentation-neutral dict round-trip).
    # ------------------------------------------------------------------

    def to_meta(self) -> dict[str, Any]:
        d = asdict(self)
        d["_version"] = GREP_OBSERVATION_VERSION
        return d

    @classmethod
    def from_meta(cls, data: dict[str, Any] | None) -> GrepObservation | None:
        if not isinstance(data, dict):
            return None
        matches_raw = data.get("matches")
        matches: list[dict[str, Any]] = []
        if isinstance(matches_raw, list):
            for m in matches_raw:
                if isinstance(m, dict):
                    matches.append(
                        {
                            "path": str(m.get("path") or ""),
                            "line": m.get("line"),  # keep None for filename mode
                            "text": str(m.get("text") or ""),
                        }
                    )
        return cls(
            tool=str(data.get("tool") or "grep"),
            pattern=str(data.get("pattern") or ""),
            search_mode=str(data.get("search_mode") or "content"),
            scope=str(data.get("scope") or "."),
            case_insensitive=bool(data.get("case_insensitive")),
            matches=matches,
            displayed_count=int(data.get("displayed_count") or data.get("count") or len(matches)),
            omitted=int(data.get("omitted") or 0),
            truncated=bool(data.get("truncated")),
            skipped_files=int(data.get("skipped_files") or 0),
            failed=bool(data.get("failed")),
            error=str(data.get("error") or ""),
            duration_ms=(
                float(data["duration_ms"])
                if data.get("duration_ms") is not None
                else None
            ),
        )


# ======================================================================
# Observation builders
# ======================================================================


def _parse_matches_from_payload(
    payload: dict[str, Any],
) -> list[dict[str, Any]]:
    """Extract and normalize matches from the payload dict.

    Returns an empty list when there are no matches or when the matches
    field is missing / invalid.
    """
    raw = payload.get("matches")
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    for m in raw:
        if not isinstance(m, dict):
            continue
        path = m.get("path")
        if not isinstance(path, str) or not path:
            continue
        line = m.get("line")
        if line is not None and not isinstance(line, int):
            try:
                line = int(line)
            except (TypeError, ValueError):
                line = None
        text = m.get("text")
        result.append(
            {
                "path": path,
                "line": line,
                "text": str(text) if text is not None else "",
            }
        )
    return result


def observation_from_event_data(data: dict[str, Any]) -> GrepObservation | None:
    """Build observation from tool.completed event data.

    Returns ``None`` when the data is unparseable (no authoritative
    grep result available).  Never fabricates zero matches or a
    success state from unparseable input.
    """
    pattern = str(data.get("pattern") or "")
    search_mode = str(data.get("search_mode") or "content")
    if search_mode not in VALID_SEARCH_MODES:
        search_mode = "content"
    raw_matches = data.get("matches")
    if not isinstance(raw_matches, list):
        return None
    matches = _parse_matches_from_payload({"matches": raw_matches})
    if raw_matches and not matches:
        return None
    displayed_count = int(data.get("count") or data.get("displayed_count") or len(matches))
    omitted = int(data.get("omitted") or 0)
    truncated = bool(data.get("truncated"))
    skipped_files = int(data.get("skipped_files") or 0)
    scope = str(data.get("scope") or data.get("path") or ".")
    case_insensitive = bool(data.get("case_insensitive"))
    duration_ms = data.get("duration_ms")
    if duration_ms is None and data.get("duration") is not None:
        try:
            duration_ms = float(data["duration"]) * 1000.0
        except (TypeError, ValueError):
            duration_ms = None
    return GrepObservation(
        tool="grep",
        pattern=pattern,
        search_mode=search_mode,
        scope=scope,
        case_insensitive=case_insensitive,
        matches=matches,
        displayed_count=displayed_count,
        omitted=omitted,
        truncated=truncated,
        skipped_files=skipped_files,
        failed=False,
        duration_ms=float(duration_ms) if duration_ms is not None else None,
    )


def observation_from_failure_data(data: dict[str, Any]) -> GrepObservation:
    """Build observation from tool.failed event data.

    Always returns a ``GrepObservation`` with ``failed=True`` — never
    ``None`` — because failure state is always recoverable from the
    event metadata.
    """
    pattern = str(data.get("pattern") or "")
    scope = str(data.get("scope") or data.get("path") or ".")
    err = str(
        data.get("summary")
        or data.get("error")
        or data.get("error_code")
        or "failed"
    )
    duration_ms = data.get("duration_ms")
    if duration_ms is None and data.get("duration") is not None:
        try:
            duration_ms = float(data["duration"]) * 1000.0
        except (TypeError, ValueError):
            duration_ms = None
    return GrepObservation(
        tool="grep",
        pattern=pattern,
        scope=scope,
        failed=True,
        error=err,
        duration_ms=float(duration_ms) if duration_ms is not None else None,
    )


def observation_from_tool_content(
    content: str,
    *,
    pattern: str = "",
    scope: str = ".",
    case_insensitive: bool = False,
) -> GrepObservation | None:
    """Reconstruct observation from persisted tool-role message JSON.

    Returns ``None`` when the content cannot be parsed as a valid grep
    result — *never* fabricates a zero-match observation.
    """
    if not content or not content.strip():
        return None
    try:
        payload = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None

    if payload.get("ok") is False:
        err = str(
            payload.get("summary")
            or payload.get("error")
            or payload.get("error_code")
            or "failed"
        )
        return GrepObservation(
            tool="grep",
            pattern=str(payload.get("pattern") or pattern),
            scope=scope,
            case_insensitive=case_insensitive,
            failed=True,
            error=err,
        )

    raw_matches = payload.get("matches")
    if not isinstance(raw_matches, list):
        return None
    matches = _parse_matches_from_payload(payload)
    if raw_matches and not matches:
        return None
    displayed = int(payload.get("count") or len(matches))
    omitted = int(payload.get("omitted") or 0)
    truncated = bool(payload.get("truncated"))
    skipped_files = int(payload.get("skipped_files") or 0)
    search_mode = str(payload.get("search_mode") or "content")
    if search_mode not in VALID_SEARCH_MODES:
        search_mode = "content"
    return GrepObservation(
        tool="grep",
        pattern=str(payload.get("pattern") or pattern),
        search_mode=search_mode,
        scope=scope,
        case_insensitive=case_insensitive,
        matches=matches,
        displayed_count=displayed,
        omitted=omitted,
        truncated=truncated,
        skipped_files=skipped_files,
    )


# ======================================================================
# Event enrichment
# ======================================================================


def enrich_grep_event(
    model_content: str,
    *,
    pattern: str = "",
    scope: str = ".",
    case_insensitive: bool = False,
    duration: float | None = None,
    truncated: bool = False,
) -> dict[str, Any]:
    """Extra fields for tool.completed / tool.failed UI events.

    Follows the same pattern as ``enrich_list_files_event`` /
    ``enrich_read_file_event``: extracts authoritative structured data
    from the tool's ``model_content`` JSON without parsing model prose
    or rendered output.

    Returns a dict suitable for ``**kwargs`` expansion into the emit()
    call.  Unparseable payloads still return empty dict plus duration
    metadata — they do *not* fabricate ``matches``, ``count``, or
    ``pattern``.
    """
    out: dict[str, Any] = {
        "pattern": pattern,
        "scope": scope,
        "case_insensitive": case_insensitive,
    }
    if duration is not None:
        out["duration"] = duration
        out["duration_ms"] = duration * 1000.0
    try:
        payload = json.loads(model_content)
    except (json.JSONDecodeError, TypeError):
        return out
    if not isinstance(payload, dict):
        return out
    if payload.get("ok") is False:
        out["error"] = str(
            payload.get("summary")
            or payload.get("error")
            or payload.get("error_code")
            or "failed"
        )
        return out
    matches = _parse_matches_from_payload(payload)
    out["matches"] = matches
    out["count"] = int(payload.get("count") or len(matches))
    out["omitted"] = int(payload.get("omitted") or 0)
    out["truncated"] = bool(payload.get("truncated") or truncated)
    out["skipped_files"] = int(payload.get("skipped_files") or 0)
    out["search_mode"] = str(payload.get("search_mode") or "content")
    out["pattern"] = str(payload.get("pattern") or pattern)
    return out


# ======================================================================
# Read helper
# ======================================================================


def read_grep_observation(cell: Any) -> GrepObservation:
    """Read grep observation from cell metadata, with safe fallback.

    Uses the same pattern as ``read_file_list_observation`` and
    ``read_file_content_observation``.
    """
    if not isinstance(cell, Cell):
        return GrepObservation(failed=True, error="grep data unavailable")
    raw = cell.meta.get(GREP_META_KEY)
    obs = GrepObservation.from_meta(raw if isinstance(raw, dict) else None)
    if obs is not None:
        return obs
    return GrepObservation(
        pattern=str(cell.meta.get("pattern") or ""),
        failed=True,
        error="grep data unavailable",
    )


# ======================================================================
# Cell-level helpers (solo grep operation)
# ======================================================================


def apply_grep_to_cell(cell: Cell, obs: GrepObservation) -> None:
    """Attach grep semantics to a *solo* grep tool-group cell.

    Only call this when the cell represents exactly one grep operation
    (see ``_is_solo_grep_group``).  Presentation kind is derived lazily
    by ``build_presentation`` from ``meta["grep"]`` plus the current step
    structure — it is never stamped here — so a cell that later gains
    additional tool steps is re-inferred as a generic TOOL_STEP timeline
    instead of staying frozen as SEARCH_RESULTS.
    """
    cell.meta[GREP_META_KEY] = obs.to_meta()
    cell.meta["tool"] = obs.tool
    cell.meta["pattern"] = obs.pattern
    cell.meta["path"] = obs.scope
    if obs.duration_ms is not None:
        cell.meta["duration_ms"] = obs.duration_ms
    cell.title = f"grep · {obs.pattern}" if obs.pattern else "grep"
    cell.expandable = obs.truncated or len(obs.matches) > 6
    if obs.failed:
        cell.status = CellStatus.FAILED
        cell.summary = obs.error or "failed"
    elif obs.is_empty:
        cell.summary = "no matches"
        cell.status = CellStatus.SUCCESS
    else:
        cell.summary = format_count_label(obs)
        cell.status = CellStatus.SUCCESS
    cell.meta.pop("presentation", None)
    cell.bump()


def cell_from_grep_observation(obs: GrepObservation) -> Cell:
    cell = make_cell(
        CellKind.TOOL_GROUP,
        title=f"grep · {obs.pattern}" if obs.pattern else "grep",
        summary=format_count_label(obs),
        status=CellStatus.FAILED if obs.failed else CellStatus.SUCCESS,
        expandable=obs.truncated or len(obs.matches) > 6,
    )
    cell.steps = [
        {
            "tool": obs.tool,
            "label": f"grep · {format_count_label(obs)}",
            "status": "failed" if obs.failed else "success",
            "summary": obs.error if obs.failed else format_count_label(obs),
        }
    ]
    apply_grep_to_cell(cell, obs)
    cell.finalize(status=cell.status)
    return cell


# ======================================================================
# Label helpers
# ======================================================================


def format_count_label(obs: GrepObservation) -> str:
    """Presentation-neutral count summary (no ANSI, no tree glyphs)."""
    if obs.failed:
        return "failed"
    if obs.is_empty:
        return "no matches"
    shown = obs.displayed_count
    total = obs.total_count
    if obs.truncated or total > shown:
        return f"{shown:,} of {total:,} matches"
    if obs.search_mode == "filename":
        if shown == 1:
            return "1 filename match"
        return f"{shown:,} filename matches"
    if shown == 1:
        return "1 match"
    return f"{shown:,} matches"


# ======================================================================
# Assistant duplicate suppression (Phase 3B-2D)
# ======================================================================

_TUPLE_LINE_RE = re.compile(
    r"^"
    r"`?"
    r"(?P<path>[\w.\-/\\]+)"
    r":(?P<line>\d+):"
    r"\s*(?P<text>.+?)\s*"
    r"`?"
    r"$"
)

_BULLET_PREFIX_RE = re.compile(r"^[\s\-*+.]*\s*")


def _parse_candidate_lines(
    body: str, obs: GrepObservation
) -> list[tuple[str, int, str]] | None:
    """Parse every nonblank body line as an authoritative match listing.

    Returns ``None`` when *any* nonblank line cannot be recognised as a
    match listing (including when a parsed tuple does not appear in the
    authoritative observation).  Blank lines and fence markers are
    silently skipped.

    When all lines are recognised, returns the list of parsed
    ``(path, line_number, text)`` tuples.
    """
    auth_lookup: set[tuple[str, int | None, str]] = set()
    for m in obs.matches:
        auth_lookup.add((m["path"], m.get("line"), m.get("text", "").strip()))

    lines = body.splitlines()
    candidates: list[tuple[str, int, str]] = []

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("```") or line.startswith("~~~"):
            continue
        line = _BULLET_PREFIX_RE.sub("", line).strip()
        if line.startswith("`") and line.endswith("`"):
            line = line[1:-1].strip()
        if not line:
            continue

        m = _TUPLE_LINE_RE.match(line)
        if not m:
            return None

        parsed_path = m.group("path")
        line_no = int(m.group("line"))
        text = m.group("text").strip()

        # Resolve to authoritative path (handle suffix forms like
        # ``a.py`` for authoritative ``src/a.py``) so the multiset
        # comparison uses identical path strings.
        auth_path = None
        for ap, al, _ in auth_lookup:
            if al == line_no and (ap == parsed_path or ap.endswith("/" + parsed_path)):
                auth_path = ap
                break
        if auth_path is None:
            return None

        candidates.append((auth_path, line_no, text))

    if not candidates:
        return None

    return candidates


def _build_authoritative_multiset(obs: GrepObservation) -> Counter:
    return Counter(
        (m["path"], m.get("line"), m.get("text", "").strip())
        for m in obs.matches
    )


def is_pure_repetition(body: str, obs: GrepObservation) -> bool:
    """True when the assistant body is a pure structural listing of the
    authoritative grep matches with no added prose.

    Suppresses only when:
      - observation succeeded and contains at least 2 displayed matches
      - every nonblank body line is a recognised authoritative match line
      - the parsed tuple multiset equals the authoritative multiset
    """
    if obs.failed or obs.is_empty:
        return False
    if len(obs.matches) < 2:
        return False

    candidates = _parse_candidate_lines(body, obs)
    if candidates is None:
        return False

    return Counter(candidates) == _build_authoritative_multiset(obs)


def concise_grep_summary(obs: GrepObservation) -> str:
    """Short factual count summary (no ANSI, no glyphs)."""
    if obs.failed or obs.is_empty or obs.total_count == 0:
        return ""
    n = obs.total_count
    m = obs.matched_file_count
    pat = f'"{obs.pattern}"' if obs.pattern else "query"
    if n == 1:
        return f"Found 1 match in {m or 1} file for {pat}."
    return f"Found {n} matches in {m or 1} files for {pat}."


def find_recent_search_results_cell(state: Any) -> Cell | None:
    """Most recent solo ``SEARCH_RESULTS`` cell in the current workflow.

    Guards against stale cells from prior turns by checking for
    intervening user task or assistant response cells.
    """
    from xsimon.ui.presentation import PresentationKind, read_cell_presentation

    target_idx = None
    for i in range(len(state.committed_cells) - 1, -1, -1):
        cell = state.committed_cells[i]
        pres = read_cell_presentation(cell)
        if pres.kind is PresentationKind.SEARCH_RESULTS:
            target_idx = i
            break

    if target_idx is None:
        return None

    for i in range(target_idx + 1, len(state.committed_cells)):
        c = state.committed_cells[i]
        if c.kind in (CellKind.USER_TASK, CellKind.ASSISTANT_RESPONSE):
            return None

    return state.committed_cells[target_idx]


def normalize_assistant_after_grep(state: Any) -> None:
    """Replace pure-repetition assistant prose with a concise summary."""
    active = state.active_cell
    if active is None or active.kind is not CellKind.ASSISTANT_RESPONSE:
        return
    if active.status is CellStatus.CANCELLED:
        return

    grep_cell = find_recent_search_results_cell(state)
    if grep_cell is None:
        return

    obs = read_grep_observation(grep_cell)
    body = (active.body or "").strip()
    if not body:
        return

    if not is_pure_repetition(body, obs):
        return

    replacement = concise_grep_summary(obs)
    if replacement.strip():
        active.body = replacement
        active.bump()
    else:
        state.active_cell = None
