"""Durable local session persistence (Phase 6).

Semantic state only — never ANSI, UI frames, grants, API keys, or process handles.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from xsimon.ui.cells import Cell

from xsimon import __version__
from xsimon.errors import XsimonError
from xsimon.redaction import redact, redact_content_text

SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = frozenset({1})
MAX_SESSION_ID_LEN = 80
SESSION_ID_RE = re.compile(r"^sess_[A-Za-z0-9_-]+$")
DEFAULT_MAX_FILE_BYTES = 8 * 1024 * 1024
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\].*?\x07|\x1b[PX^_].*?\x1b\\")


class SessionError(XsimonError):
    """Session persistence or validation failure."""

    def __init__(self, message: str, *, exit_code: int = 1, code: str = "SESSION_ERROR") -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.code = code


class SessionCorruptError(SessionError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="SESSION_CORRUPT")


class SessionIncompatibleError(SessionError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="SESSION_INCOMPATIBLE")


# ---------------------------------------------------------------------------
# Paths and IDs
# ---------------------------------------------------------------------------


def default_sessions_dir(*, environ: dict[str, str] | None = None) -> Path:
    """Platform-appropriate user state directory for sessions."""
    env = environ if environ is not None else os.environ
    override = env.get("XSIMON_SESSIONS_DIR")
    if override:
        return Path(override).expanduser().resolve()
    try:
        import platformdirs  # type: ignore[import-untyped]

        return Path(platformdirs.user_state_dir("xsimon", appauthor=False)) / "sessions"
    except Exception:
        pass
    xdg = env.get("XDG_STATE_HOME")
    if xdg:
        return Path(xdg).expanduser().resolve() / "xsimon" / "sessions"
    return Path.home() / ".local" / "state" / "xsimon" / "sessions"


def new_session_id(*, now: float | None = None) -> str:
    """Opaque, filesystem-safe session ID (time prefix + random)."""
    ts = time.strftime("%Y%m%dT%H%M%S", time.gmtime(now if now is not None else time.time()))
    return f"sess_{ts}_{secrets.token_hex(4)}"


def validate_session_id(session_id: str) -> str:
    if not isinstance(session_id, str) or not session_id:
        raise SessionError("Session ID must be a non-empty string", code="INVALID_SESSION_ID")
    if len(session_id) > MAX_SESSION_ID_LEN:
        raise SessionError("Session ID too long", code="INVALID_SESSION_ID")
    if ".." in session_id or "/" in session_id or "\\" in session_id:
        raise SessionError("Session ID must not contain path components", code="INVALID_SESSION_ID")
    if os.path.isabs(session_id):
        raise SessionError("Session ID must not be absolute", code="INVALID_SESSION_ID")
    if not SESSION_ID_RE.match(session_id):
        raise SessionError(
            f"Invalid session ID format: {session_id!r}",
            code="INVALID_SESSION_ID",
        )
    return session_id


def _chmod_private_dir(path: Path) -> None:
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def _chmod_private_file(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def ensure_sessions_dir(root: Path | None = None) -> Path:
    path = root if root is not None else default_sessions_dir()
    path.mkdir(parents=True, exist_ok=True)
    _chmod_private_dir(path)
    return path


# ---------------------------------------------------------------------------
# Document model
# ---------------------------------------------------------------------------


@dataclass
class SessionDocument:
    """Schema-versioned semantic session document."""

    schema_version: int = SCHEMA_VERSION
    session_id: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    application_version: str = __version__
    workspace: dict[str, Any] = field(default_factory=dict)
    mode: str = "agent"  # agent | chat
    model_metadata: dict[str, Any] = field(default_factory=dict)
    full_transcript: list[dict[str, Any]] = field(default_factory=list)
    working_context: list[dict[str, Any]] = field(default_factory=list)
    interaction_blocks: list[dict[str, Any]] = field(default_factory=list)
    state_capsule: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    semantic_events: list[dict[str, Any]] = field(default_factory=list)
    mutation_receipts: list[dict[str, Any]] = field(default_factory=list)
    command_receipts: list[dict[str, Any]] = field(default_factory=list)
    validation_receipts: list[dict[str, Any]] = field(default_factory=list)
    pending_action: dict[str, Any] | None = None
    compaction_state: dict[str, Any] = field(default_factory=dict)
    token_accounting: dict[str, Any] = field(default_factory=dict)
    redactions_applied: bool = False
    status: str = "clean"  # clean | pending | corrupt | incompatible
    dirty: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "application_version": self.application_version,
            "workspace": self.workspace,
            "mode": self.mode,
            "model_metadata": self.model_metadata,
            "full_transcript": self.full_transcript,
            "working_context": self.working_context,
            "interaction_blocks": self.interaction_blocks,
            "state_capsule": self.state_capsule,
            "summary": self.summary,
            "semantic_events": self.semantic_events,
            "mutation_receipts": self.mutation_receipts,
            "command_receipts": self.command_receipts,
            "validation_receipts": self.validation_receipts,
            "pending_action": self.pending_action,
            "compaction_state": self.compaction_state,
            "token_accounting": self.token_accounting,
            "redactions_applied": self.redactions_applied,
            "status": self.status,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SessionDocument:
        required = {
            "schema_version",
            "session_id",
            "created_at",
            "updated_at",
            "full_transcript",
            "working_context",
            "state_capsule",
        }
        missing = required - set(data)
        if missing:
            raise SessionCorruptError(f"Missing required fields: {sorted(missing)}")
        return cls(
            schema_version=int(data["schema_version"]),
            session_id=str(data["session_id"]),
            created_at=float(data["created_at"]),
            updated_at=float(data["updated_at"]),
            application_version=str(data.get("application_version") or ""),
            workspace=dict(data.get("workspace") or {}),
            mode=str(data.get("mode") or "agent"),
            model_metadata=dict(data.get("model_metadata") or {}),
            full_transcript=list(data.get("full_transcript") or []),
            working_context=list(data.get("working_context") or []),
            interaction_blocks=list(data.get("interaction_blocks") or []),
            state_capsule=dict(data.get("state_capsule") or {}),
            summary=str(data.get("summary") or ""),
            semantic_events=list(data.get("semantic_events") or []),
            mutation_receipts=list(data.get("mutation_receipts") or []),
            command_receipts=list(data.get("command_receipts") or []),
            validation_receipts=list(data.get("validation_receipts") or []),
            pending_action=data.get("pending_action"),
            compaction_state=dict(data.get("compaction_state") or {}),
            token_accounting=dict(data.get("token_accounting") or {}),
            redactions_applied=bool(data.get("redactions_applied")),
            status=str(data.get("status") or "clean"),
            dirty=False,
        )


def create_session(
    *,
    workspace_path: str,
    workspace_identity: str,
    mode: str = "agent",
    model_id: str = "",
    context_window: int = 8192,
    tool_mode: str = "native_with_fallback",
    session_id: str | None = None,
    objective: str = "",
) -> SessionDocument:
    now = time.time()
    sid = validate_session_id(session_id) if session_id else new_session_id()
    capsule = {
        "objective": objective,
        "constraints": [],
        "workspace": workspace_path,
        "workspace_identity": workspace_identity,
        "decisions": [],
        "files_read": [],
        "files_changed": [],
        "pending_action": None,
        "validations": [],
        "unresolved_errors": [],
        "failed_signatures": [],
        "rounds_used": 0,
        "tool_calls_used": 0,
        "session_id": sid,
        "mode": mode,
        "current_compaction_tier": 0,
        "token_estimate": 0,
        "last_termination": None,
    }
    return SessionDocument(
        schema_version=SCHEMA_VERSION,
        session_id=sid,
        created_at=now,
        updated_at=now,
        application_version=__version__,
        workspace={
            "path": workspace_path,
            "identity": workspace_identity,
            "display_name": Path(workspace_path).name or workspace_path,
        },
        mode=mode if mode in {"agent", "chat"} else "agent",
        model_metadata={
            "model": model_id,
            "context_window": context_window,
            "tool_mode": tool_mode,
            "application_mode": mode,
        },
        state_capsule=capsule,
        compaction_state={"tier": 0},
        dirty=True,
    )


# ---------------------------------------------------------------------------
# Interaction-block integrity
# ---------------------------------------------------------------------------


def validate_interaction_blocks(messages: list[dict[str, Any]]) -> list[str]:
    """Return list of error codes; empty means valid.

    Invariant: every assistant tool_call id has exactly one matching open
    tool result before the next model turn; no tool result without a
    producing assistant message.

    Tool-call IDs may be reused across completed turns (test fixtures and
    some models do this); reuse while still pending is an error.
    """
    errors: list[str] = []
    pending: dict[str, int] = {}  # currently unpaired id -> assistant index

    for i, msg in enumerate(messages):
        role = msg.get("role")
        if role == "assistant":
            tcs = msg.get("tool_calls") or []
            if not isinstance(tcs, list):
                errors.append("INVALID_TOOL_CALLS_FIELD")
                continue
            for tc in tcs:
                if not isinstance(tc, dict):
                    errors.append("INVALID_TOOL_CALL")
                    continue
                tid = str(tc.get("id") or "")
                if not tid:
                    errors.append("MISSING_TOOL_CALL_ID")
                    continue
                if tid in pending:
                    errors.append("DUPLICATE_TOOL_CALL_ID")
                pending[tid] = i
        elif role == "tool":
            tid = str(msg.get("tool_call_id") or "")
            if not tid:
                errors.append("ORPHAN_TOOL_RESULT")
                continue
            if tid not in pending:
                errors.append("ORPHAN_TOOL_RESULT")
                continue
            del pending[tid]

    for tid in pending:
        errors.append(f"UNPAIRED_TOOL_CALL:{tid}")
    return errors


def repair_cancelled_unpaired(
    messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Deterministic repair: append cancelled tool results for unpaired calls.

    Only invents cancelled outcomes — never success.
    """
    out = [dict(m) for m in messages]
    errors = validate_interaction_blocks(out)
    unpaired = [e.split(":", 1)[1] for e in errors if e.startswith("UNPAIRED_TOOL_CALL:")]
    if not unpaired:
        return out
    # Find tool call metadata
    id_to_name: dict[str, str] = {}
    for msg in out:
        if msg.get("role") != "assistant":
            continue
        for tc in msg.get("tool_calls") or []:
            if isinstance(tc, dict) and tc.get("id"):
                fn = (tc.get("function") or {}) if isinstance(tc.get("function"), dict) else {}
                id_to_name[str(tc["id"])] = str(fn.get("name") or tc.get("name") or "tool")
    for tid in unpaired:
        content = json.dumps(
            {
                "ok": False,
                "error_code": "cancelled",
                "error": "Unpaired tool call repaired as cancelled after interruption.",
                "tool": id_to_name.get(tid, "tool"),
            }
        )
        out.append(
            {
                "role": "tool",
                "tool_call_id": tid,
                "content": content,
            }
        )
    return out


def sanitize_tool_history(
    messages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Quarantine malformed tool envelopes so resume cannot wedge the agent.

    Preserves raw evidence in tool result content when inventing cancelled
    outcomes. Never invents success. Returns (messages, notes).
    """
    notes: list[str] = []
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    pending: dict[str, str] = {}  # id -> name

    for msg in messages:
        if not isinstance(msg, dict):
            notes.append("dropped_non_object_message")
            continue
        role = msg.get("role")
        m = dict(msg)

        if role == "assistant":
            tcs = m.get("tool_calls")
            if tcs is None:
                out.append(m)
                continue
            if not isinstance(tcs, list):
                notes.append("assistant_tool_calls_not_list")
                m.pop("tool_calls", None)
                if m.get("content") is None:
                    m["content"] = ""
                out.append(m)
                continue
            cleaned: list[dict[str, Any]] = []
            for i, tc in enumerate(tcs):
                if not isinstance(tc, dict):
                    notes.append(f"dropped_non_object_tool_call:{i}")
                    continue
                tid = str(tc.get("id") or "").strip()
                if not tid:
                    tid = f"repaired_call_{len(seen_ids)}_{i}"
                    notes.append(f"invented_tool_call_id:{tid}")
                if tid in seen_ids or tid in pending:
                    notes.append(f"duplicate_tool_call_id:{tid}")
                    tid = f"{tid}_dup{len(seen_ids)}"
                fn = tc.get("function")
                name = ""
                args_raw = ""
                if isinstance(fn, dict):
                    name = str(fn.get("name") or "").strip()
                    args = fn.get("arguments")
                    if isinstance(args, str):
                        args_raw = args
                    elif args is None:
                        args_raw = ""
                    else:
                        # Non-string arguments (llama.cpp edge cases)
                        try:
                            args_raw = json.dumps(args, ensure_ascii=False)
                            notes.append(f"coerced_arguments_to_json:{tid}")
                        except (TypeError, ValueError):
                            args_raw = ""
                            notes.append(f"dropped_unserializable_arguments:{tid}")
                else:
                    name = str(tc.get("name") or "").strip()
                    notes.append(f"missing_function_envelope:{tid}")
                if not name:
                    name = "unknown_tool"
                    notes.append(f"empty_tool_name:{tid}")
                # Incomplete / non-JSON args: keep raw; execution validates later
                if args_raw and args_raw.strip():
                    try:
                        json.loads(args_raw)
                    except json.JSONDecodeError:
                        notes.append(f"malformed_arguments_json:{tid}")
                cleaned.append(
                    {
                        "id": tid,
                        "type": "function",
                        "function": {"name": name, "arguments": args_raw},
                    }
                )
                pending[tid] = name
                seen_ids.add(tid)
            m["tool_calls"] = cleaned
            if m.get("content") is None and not cleaned:
                m["content"] = ""
            out.append(m)
            continue

        if role == "tool":
            tid = str(m.get("tool_call_id") or "").strip()
            content = m.get("content")
            if content is None:
                m["content"] = ""
                notes.append(f"null_tool_content:{tid or '?'}")
            elif not isinstance(content, str):
                try:
                    m["content"] = json.dumps(content, ensure_ascii=False)
                    notes.append(f"coerced_tool_content:{tid or '?'}")
                except (TypeError, ValueError):
                    m["content"] = str(content)
                    notes.append(f"stringified_tool_content:{tid or '?'}")
            if not tid:
                notes.append("orphan_tool_result_no_id")
                # Drop — cannot pair
                continue
            if tid not in pending:
                notes.append(f"orphan_tool_result:{tid}")
                # Keep content as user-visible quarantine note only if we can attach
                # Drop orphan to avoid hard fail on resume
                continue
            pending.pop(tid, None)
            m["tool_call_id"] = tid
            out.append(m)
            continue

        # user / system / other
        if m.get("content") is None and role in {"user", "system"}:
            m["content"] = ""
        out.append(m)

    # Close remaining unpaired as cancelled (never success)
    for tid, name in list(pending.items()):
        notes.append(f"unpaired_tool_call_cancelled:{tid}")
        out.append(
            {
                "role": "tool",
                "tool_call_id": tid,
                "content": json.dumps(
                    {
                        "ok": False,
                        "error_code": "cancelled",
                        "error": "Unpaired or malformed tool call sanitized as cancelled.",
                        "tool": name,
                    }
                ),
            }
        )
    return out, notes


def assert_valid_history(
    messages: list[dict[str, Any]], *, repair: bool = False
) -> list[dict[str, Any]]:
    if repair:
        msgs, _notes = sanitize_tool_history(messages)
        msgs = repair_cancelled_unpaired(msgs)
    else:
        msgs = list(messages)
    errors = validate_interaction_blocks(msgs)
    # After repair, unpaired should be gone; other errors still fail
    hard = [e for e in errors if not e.startswith("UNPAIRED_TOOL_CALL:")]
    if repair:
        errors = hard
    if errors:
        raise SessionCorruptError(
            "Invalid tool-call/result history: " + ", ".join(errors[:8])
        )
    return msgs


# ---------------------------------------------------------------------------
# Redaction / ANSI
# ---------------------------------------------------------------------------


def _contains_ansi(obj: Any) -> bool:
    if isinstance(obj, str):
        return bool(_ANSI_RE.search(obj))
    if isinstance(obj, dict):
        return any(_contains_ansi(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_contains_ansi(v) for v in obj)
    return False


def redact_session_document(doc: SessionDocument) -> tuple[SessionDocument, bool]:
    """Deep-redact session; return (new_doc, changed)."""
    # JSON round-trip isolates shared object identity between full_transcript
    # and working_context (shallow copies of the same message dicts) so the
    # redactor does not treat them as cycles.
    before = json.dumps(doc.to_dict(), sort_keys=True, default=str)
    raw = json.loads(before)
    redacted = redact(raw)
    if not isinstance(redacted, dict):
        raise SessionError("Redaction produced non-object session")
    # Also scrub message contents
    for key in ("full_transcript", "working_context"):
        msgs = redacted.get(key) or []
        if isinstance(msgs, list):
            for m in msgs:
                if isinstance(m, dict) and isinstance(m.get("content"), str):
                    m["content"] = redact_content_text(m["content"])
    after = json.dumps(redacted, sort_keys=True, default=str)
    changed = before != after
    redacted["redactions_applied"] = bool(redacted.get("redactions_applied")) or changed
    # Strip forbidden secrets from model_metadata
    mm = dict(redacted.get("model_metadata") or {})
    for bad in ("api_key", "authorization", "token", "password"):
        mm.pop(bad, None)
    redacted["model_metadata"] = mm
    if _contains_ansi(redacted):
        # Strip ANSI rather than failing hard — presentation must not persist
        redacted = json.loads(_ANSI_RE.sub("", json.dumps(redacted, default=str)))
    new_doc = SessionDocument.from_dict(redacted)
    new_doc.dirty = doc.dirty
    return new_doc, changed


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


@dataclass
class SessionListEntry:
    session_id: str
    updated_at: float
    workspace_display: str
    mode: str
    summary: str
    status: str
    path: str


class SessionStore:
    """Filesystem session store with atomic writes and private permissions."""

    def __init__(
        self,
        root: Path | None = None,
        *,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    ) -> None:
        self.root = ensure_sessions_dir(root)
        self.max_file_bytes = max_file_bytes

    def path_for(self, session_id: str) -> Path:
        sid = validate_session_id(session_id)
        path = (self.root / f"{sid}.json").resolve()
        # Confine to root
        try:
            path.relative_to(self.root.resolve())
        except ValueError as exc:
            raise SessionError("Session path escapes store root") from exc
        return path

    def save(self, doc: SessionDocument, *, events_sink: Any | None = None) -> SessionDocument:
        """Validate, redact, atomically save. Returns saved document."""
        validate_session_id(doc.session_id)
        if doc.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
            raise SessionIncompatibleError(
                f"Unsupported schema_version {doc.schema_version}"
            )
        # History integrity (repair cancelled unpaired only)
        try:
            doc.full_transcript = assert_valid_history(doc.full_transcript, repair=True)
            doc.working_context = assert_valid_history(doc.working_context, repair=True)
        except SessionCorruptError:
            doc.status = "corrupt"
            raise

        redacted, changed = redact_session_document(doc)
        redacted.updated_at = time.time()
        redacted.dirty = False
        if redacted.pending_action:
            redacted.status = "pending"
        elif redacted.status not in {"corrupt", "incompatible"}:
            redacted.status = "clean"

        payload = redacted.to_dict()
        # Never persist grants / confirm authority
        if payload.get("pending_action") and isinstance(payload["pending_action"], dict):
            pa = dict(payload["pending_action"])
            for k in (
                "confirmation_id",
                "grant_id",
                "executable_path",
                "executable_identity",
                "pid",
                "temp_home",
                "process_handle",
            ):
                pa.pop(k, None)
            pa["requires_revalidation"] = True
            payload["pending_action"] = pa
            redacted.pending_action = pa

        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str)
        data = text.encode("utf-8")
        if len(data) > self.max_file_bytes:
            raise SessionError(
                f"Session exceeds max_file_bytes ({self.max_file_bytes})",
                code="SESSION_TOO_LARGE",
            )

        dest = self.path_for(redacted.session_id)
        # Refuse to follow symlink destinations for the final path
        if dest.is_symlink():
            raise SessionError("Refusing to write through session-file symlink")

        tmp = dest.with_suffix(dest.suffix + f".tmp.{secrets.token_hex(4)}")
        try:
            with open(tmp, "wb") as fh:
                fh.write(data)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            _chmod_private_file(tmp)
            os.replace(tmp, dest)
            _chmod_private_file(dest)
            # fsync directory
            try:
                dir_fd = os.open(str(self.root), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            if events_sink is not None:
                try:
                    events_sink("session.save_failed", session_id=redacted.session_id)
                except Exception:
                    pass
            raise
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

        if events_sink is not None:
            try:
                events_sink(
                    "session.saved",
                    session_id=redacted.session_id,
                    redacted=changed,
                )
            except Exception:
                pass
        return redacted

    def load(self, session_id: str) -> SessionDocument:
        sid = validate_session_id(session_id)
        path = self.path_for(sid)
        if path.is_symlink():
            raise SessionError("Refusing to load session-file symlink")
        if not path.is_file():
            raise SessionError(f"Session not found: {sid}", code="SESSION_NOT_FOUND")
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise SessionError(f"Cannot stat session: {exc}") from exc
        if size > self.max_file_bytes:
            raise SessionError("Session file exceeds size limit", code="SESSION_TOO_LARGE")
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SessionCorruptError(f"Corrupt session JSON: {exc}") from exc
        except OSError as exc:
            raise SessionError(f"Cannot read session: {exc}") from exc
        if not isinstance(data, dict):
            raise SessionCorruptError("Session root must be an object")
        try:
            doc = SessionDocument.from_dict(data)
        except SessionCorruptError:
            raise
        except Exception as exc:
            raise SessionCorruptError(f"Invalid session document: {exc}") from exc

        if doc.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
            raise SessionIncompatibleError(
                f"Unsupported schema_version {doc.schema_version}; "
                f"supported={sorted(SUPPORTED_SCHEMA_VERSIONS)}"
            )
        if doc.session_id != sid:
            raise SessionCorruptError("session_id does not match filename")
        # Validate history — repair cancelled unpaired only
        try:
            doc.full_transcript = assert_valid_history(doc.full_transcript, repair=True)
            doc.working_context = assert_valid_history(doc.working_context, repair=True)
        except SessionCorruptError:
            doc.status = "corrupt"
            raise
        # Pending actions lose authority on load
        if doc.pending_action and isinstance(doc.pending_action, dict):
            pa = dict(doc.pending_action)
            for k in (
                "confirmation_id",
                "grant_id",
                "executable_path",
                "executable_identity",
                "pid",
                "temp_home",
            ):
                pa.pop(k, None)
            pa["requires_revalidation"] = True
            doc.pending_action = pa
            if doc.state_capsule is not None:
                doc.state_capsule["pending_action"] = {
                    "kind": pa.get("kind"),
                    "requires_revalidation": True,
                    "summary": pa.get("summary"),
                }
            doc.status = "pending"
        return doc

    def list_sessions(self) -> list[SessionListEntry]:
        ensure_sessions_dir(self.root)
        entries: list[SessionListEntry] = []
        try:
            paths = sorted(self.root.glob("sess_*.json"))
        except OSError:
            return []
        for path in paths:
            if path.is_symlink():
                entries.append(
                    SessionListEntry(
                        session_id=path.stem,
                        updated_at=0.0,
                        workspace_display="?",
                        mode="?",
                        summary="",
                        status="corrupt",
                        path=str(path),
                    )
                )
                continue
            try:
                # Read only metadata fields when possible
                raw = path.read_text(encoding="utf-8")
                if len(raw.encode("utf-8")) > self.max_file_bytes:
                    status = "corrupt"
                    data: dict[str, Any] = {}
                else:
                    data = json.loads(raw)
                    status = str(data.get("status") or "clean")
                    if int(data.get("schema_version", -1)) not in SUPPORTED_SCHEMA_VERSIONS:
                        status = "incompatible"
            except Exception:
                data = {}
                status = "corrupt"
            ws = data.get("workspace") or {}
            capsule = data.get("state_capsule") or {}
            summary = str(data.get("summary") or capsule.get("objective") or "")[:120]
            entries.append(
                SessionListEntry(
                    session_id=str(data.get("session_id") or path.stem),
                    updated_at=float(data.get("updated_at") or 0.0),
                    workspace_display=str(
                        ws.get("display_name") or ws.get("path") or "?"
                    ),
                    mode=str(data.get("mode") or "?"),
                    summary=summary,
                    status=status,
                    path=str(path),
                )
            )
        entries.sort(key=lambda e: e.updated_at, reverse=True)
        return entries

    def format_listing(self, entries: list[SessionListEntry] | None = None) -> str:
        items = entries if entries is not None else self.list_sessions()
        if not items:
            return "No sessions found."
        lines = ["Sessions:"]
        for e in items:
            ts = (
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e.updated_at))
                if e.updated_at
                else "?"
            )
            lines.append(
                f"  {e.session_id}  {ts}  {e.mode}  [{e.status}]  "
                f"{e.workspace_display}  {e.summary[:60]}"
            )
        return "\n".join(lines)


def reconstruct_scrollback_items(doc: SessionDocument) -> list[dict[str, Any]]:
    """Build presentation-neutral scrollback descriptors from semantic state."""
    items: list[dict[str, Any]] = []
    for msg in doc.full_transcript:
        role = msg.get("role")
        if role == "user":
            content = str(msg.get("content") or "")
            if content.startswith("Tool result"):
                continue
            items.append({"kind": "user", "title": "User", "body": content})
        elif role == "assistant":
            content = str(msg.get("content") or "")
            if content:
                items.append({"kind": "assistant", "title": "Assistant", "body": content})
        elif role == "tool":
            items.append(
                {
                    "kind": "tool",
                    "title": "tool",
                    "body": str(msg.get("content") or "")[:500],
                    "status": "success",
                }
            )
    for r in doc.mutation_receipts:
        items.append(
            {
                "kind": "mutation",
                "title": f"Mutation · {r.get('path', '')}",
                "body": str(r.get("status") or ""),
                "status": str(r.get("status") or ""),
            }
        )
    for r in doc.command_receipts:
        argv = r.get("argv") or []
        cmd = " ".join(str(x) for x in argv) if isinstance(argv, list) else str(argv)
        items.append(
            {
                "kind": "command",
                "title": cmd,
                "body": f"exit={r.get('exit_code')}",
                "status": str(r.get("status") or ""),
            }
        )
    return items


def reconstruct_committed_cells(doc: SessionDocument) -> list[Cell]:
    """Rebuild committed :class:`Cell` objects from session transcript + receipts.

    Produces the same cell sequence the live ``UIState`` reducer would have
    created during the original session, enabling proper rendering through
    the ``RENDERER_REGISTRY`` dispatch (``FILE_LIST``, ``TOOL_STEP``, etc.).

    Receipt-based cells (mutations, commands) are appended after all
    transcript-derived cells.  Legacy sessions without presentation metadata
    are inferred safely via ``stamp_cell_presentation``.
    """
    from xsimon.ui.cells import CellKind, CellStatus, make_cell  # noqa: PLC0415
    from xsimon.ui.presentation import stamp_cell_presentation  # noqa: PLC0415

    cells: list[Cell] = []
    transcript = list(doc.full_transcript)
    idx = 0

    while idx < len(transcript):
        msg = transcript[idx]
        role = str(msg.get("role") or "")

        if role == "user":
            content = str(msg.get("content") or "")
            if content.startswith("Tool result"):
                idx += 1
                continue
            cell = make_cell(CellKind.USER_TASK, title="You", body=content)
            cell.finalize(status=CellStatus.SUCCESS)
            stamp_cell_presentation(cell)
            cells.append(cell)
            idx += 1

        elif role == "assistant":
            content = str(msg.get("content") or "")
            tool_calls = msg.get("tool_calls") or []

            if not tool_calls:
                if content.strip():
                    ast_cell = make_cell(CellKind.ASSISTANT_RESPONSE, body=content)
                    ast_cell.finalize(status=CellStatus.SUCCESS)
                    stamp_cell_presentation(ast_cell)
                    cells.append(ast_cell)
                idx += 1
                continue

            # --- Assistant with tool_calls → tool group -----------------------
            if content.strip():
                ast_cell = make_cell(CellKind.ASSISTANT_RESPONSE, body=content)
                ast_cell.finalize(status=CellStatus.SUCCESS)
                stamp_cell_presentation(ast_cell)
                cells.append(ast_cell)

            # Build tool-call lookup
            tc_map: dict[str, str] = {}
            tc_args: dict[str, str] = {}
            for tc in (tool_calls if isinstance(tool_calls, list) else []):
                if not isinstance(tc, dict):
                    continue
                tid = str(tc.get("id") or "")
                fn_obj = tc.get("function")
                if isinstance(fn_obj, dict):
                    name = str(fn_obj.get("name") or tc.get("name") or "tool")
                    try:
                        raw_args = json.loads(str(fn_obj.get("arguments") or "{}"))
                        if isinstance(raw_args, dict):
                            tc_args[tid] = str(raw_args.get("path") or ".")
                    except (json.JSONDecodeError, TypeError):
                        pass
                else:
                    name = str(tc.get("name") or "tool")
                tc_map[tid] = name

            idx += 1

            # Collect consecutive tool results as one group
            tool_cell = make_cell(
                CellKind.TOOL_GROUP,
                title="Working",
                status=CellStatus.ACTIVE,
                expandable=True,
            )

            while idx < len(transcript) and transcript[idx].get("role") == "tool":
                tool_msg = transcript[idx]
                tc_id = str(tool_msg.get("tool_call_id") or "")
                fn_name = tc_map.get(tc_id, "tool")
                raw = str(tool_msg.get("content") or "{}")

                try:
                    payload = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    payload = {}

                ok = payload.get("ok") is not False
                step_status = "success" if ok else "failed"
                step_summary = str(
                    payload.get("summary")
                    or payload.get("error")
                    or payload.get("error_code")
                    or "completed"
                )

                step: dict[str, Any] = {
                    "tool": fn_name,
                    "label": fn_name,
                    "status": step_status,
                    "summary": step_summary,
                }

                if fn_name == "list_files":
                    from xsimon.ui.file_list import (  # noqa: PLC0415
                        format_count_label,
                        observation_from_tool_content,
                    )

                    scope = tc_args.get(tc_id, ".")
                    obs = observation_from_tool_content(raw, scope=scope)
                    if obs is not None:
                        step["file_list"] = obs.to_meta()
                        step["label"] = f"list_files · {format_count_label(obs)}"
                        step["summary"] = format_count_label(obs)
                    else:
                        step["label"] = "list_files"
                        step["summary"] = "data unavailable"

                if fn_name == "read_file":
                    from xsimon.ui.file_content import (  # noqa: PLC0415
                        format_file_label,
                        observation_from_tool_content,
                    )

                    rpath = tc_args.get(tc_id, "")
                    obs = observation_from_tool_content(raw, path=rpath)
                    if obs is not None:
                        step["file_content"] = obs.to_meta()
                        step["label"] = f"read_file · {format_file_label(obs)}"
                        step["summary"] = format_file_label(obs)
                    else:
                        step["label"] = "read_file"
                        step["summary"] = "data unavailable"

                if fn_name == "grep":
                    from xsimon.ui.grep_results import (  # noqa: PLC0415
                        format_count_label,
                        observation_from_tool_content,
                    )

                    gscope = tc_args.get(tc_id, ".")
                    obs = observation_from_tool_content(raw, scope=gscope)
                    if obs is not None:
                        step["grep"] = obs.to_meta()
                        step["label"] = f"grep · {format_count_label(obs)}"
                        step["summary"] = format_count_label(obs)
                    else:
                        step["label"] = "grep"
                        step["summary"] = "data unavailable"

                tool_cell.steps.append(step)
                idx += 1

            # No tool results for declared tool_calls: do not invent a green
            # empty timeline. Represent incomplete calls as cancelled steps,
            # or skip when there are no call names to surface.
            if not tool_cell.steps:
                if not tc_map:
                    continue
                for tid, name in tc_map.items():
                    tool_cell.steps.append(
                        {
                            "tool": name,
                            "label": name,
                            "status": "cancelled",
                            "summary": "no result",
                        }
                    )
                tool_cell.summary = "cancelled · no result"
                tool_cell.finalize(status=CellStatus.CANCELLED)
                last_tool = next(iter(tc_map.values()), "tool")
                _set_tool_group_title(tool_cell, last_tool)
                stamp_cell_presentation(tool_cell)
                cells.append(tool_cell)
                continue

            # Finalize the tool group
            has_failed = any(s.get("status") == "failed" for s in tool_cell.steps)
            final_status = CellStatus.FAILED if has_failed else CellStatus.SUCCESS
            tool_cell.finalize(status=final_status)

            # Apply FILE_LIST semantics only for solo list_files groups
            if (
                len(tool_cell.steps) == 1
                and tool_cell.steps[0].get("tool") == "list_files"
                and tool_cell.steps[0].get("file_list")
            ):
                from xsimon.ui.file_list import (  # noqa: PLC0415
                    FileListObservation,
                    apply_list_files_to_cell,
                )

                fl_meta = tool_cell.steps[0]["file_list"]
                obs = FileListObservation.from_meta(fl_meta)
                if obs is not None:
                    apply_list_files_to_cell(tool_cell, obs)

            # Apply FILE_CONTENT semantics only for solo read_file groups
            if (
                len(tool_cell.steps) == 1
                and tool_cell.steps[0].get("tool") == "read_file"
                and tool_cell.steps[0].get("file_content")
            ):
                from xsimon.ui.file_content import (  # noqa: PLC0415
                    FileReadObservation,
                    apply_read_file_to_cell,
                )

                fc_meta = tool_cell.steps[0]["file_content"]
                obs = FileReadObservation.from_meta(fc_meta)
                if obs is not None:
                    apply_read_file_to_cell(tool_cell, obs)

            # Apply SEARCH_RESULTS semantics only for solo grep groups
            if (
                len(tool_cell.steps) == 1
                and tool_cell.steps[0].get("tool") == "grep"
                and tool_cell.steps[0].get("grep")
            ):
                from xsimon.ui.grep_results import (  # noqa: PLC0415
                    GrepObservation,
                    apply_grep_to_cell,
                )

                gr_meta = tool_cell.steps[0]["grep"]
                obs = GrepObservation.from_meta(gr_meta)
                if obs is not None:
                    apply_grep_to_cell(tool_cell, obs)

            # Set group title
            last_tool = tool_cell.steps[-1].get("tool", "tool") if tool_cell.steps else "tool"
            _set_tool_group_title(tool_cell, last_tool)

            stamp_cell_presentation(tool_cell)
            cells.append(tool_cell)

        elif role == "tool":
            # Orphan tool result – skip (history repair handles these)
            idx += 1

        else:
            # system, other
            idx += 1

    # --- Receipt-based cells ------------------------------------------------
    for r in doc.mutation_receipts:
        path = str(r.get("path") or "")
        st = str(r.get("status") or "applied")
        if st == "undone":
            cst = CellStatus.STALE
            outcome = "stale"
        elif st in {"applied", "success", "ok"}:
            cst = CellStatus.SUCCESS
            outcome = "applied"
        elif st in {"denied", "blocked"}:
            cst = CellStatus.DENIED
            outcome = "denied" if st == "denied" else "blocked"
        elif st in {"cancelled", "canceled"}:
            cst = CellStatus.CANCELLED
            outcome = "cancelled"
        else:
            cst = CellStatus.FAILED
            outcome = st if st not in {"failed", "error"} else "failed"
        cell = make_cell(
            CellKind.EDIT_RESULT,
            title=f"Mutation · {path}",
            summary=outcome,
            status=cst,
            meta=dict(r),
        )
        if r.get("preview") or r.get("diff"):
            cell.details = str(r.get("preview") or r.get("diff") or "")
            cell.expandable = True
        cell.finalize(status=cst)
        stamp_cell_presentation(cell)
        cells.append(cell)

    for r in doc.command_receipts:
        argv = r.get("argv") or []
        cmd = " ".join(str(x) for x in argv) if isinstance(argv, list) else str(argv)
        st = str(r.get("status") or "completed")
        cst = (
            CellStatus.SUCCESS
            if st in {"completed", "success", "ok"}
            else CellStatus.CANCELLED
            if st == "cancelled"
            else CellStatus.DENIED
            if st in {"denied", "blocked"}
            else CellStatus.FAILED
        )
        exit_code = r.get("exit_code")
        if cst is CellStatus.SUCCESS and exit_code is not None:
            summary = f"completed · exit {exit_code}"
        elif st in {"timed_out", "timeout"} or "timed" in st:
            summary = "timed out"
            cst = CellStatus.FAILED
        elif cst is CellStatus.FAILED and exit_code is not None:
            summary = f"failed · exit {exit_code}"
        elif cst is CellStatus.DENIED:
            summary = "blocked" if st == "blocked" else "denied"
        elif cst is CellStatus.CANCELLED:
            summary = "cancelled"
        else:
            summary = st if st not in {"failed", "error"} else "failed"
        cell = make_cell(
            CellKind.COMMAND_RUN,
            title=cmd or "command",
            summary=summary,
            status=cst,
            meta=dict(r),
        )
        if exit_code is not None:
            cell.meta["exit_code"] = exit_code
        # Capture stdout/stderr when receipts include them
        if r.get("stdout"):
            cell.stdout = str(r.get("stdout") or "")
        if r.get("stderr"):
            cell.stderr = str(r.get("stderr") or "")
        has_output = bool(cell.stdout.strip() or cell.stderr.strip())
        cell.expandable = has_output or bool(r.get("expandable"))
        cell.finalize(status=cst)
        stamp_cell_presentation(cell)
        cells.append(cell)

    for r in doc.validation_receipts:
        result = str(r.get("result") or "UNKNOWN")
        cst = CellStatus.SUCCESS if result == "PASSED" else CellStatus.FAILED
        cell = make_cell(
            CellKind.VALIDATION_RESULT,
            title="Validation",
            summary=result,
            status=cst,
            meta=dict(r),
        )
        if r.get("detail"):
            cell.details = str(r.get("detail") or "")
        cell.finalize(status=cst)
        stamp_cell_presentation(cell)
        cells.append(cell)

    # COMPLETION receipt — same predicate grammar as live turn-end
    _maybe_append_completion_from_session(doc, cells)

    return cells


def _session_last_termination_reason(doc: SessionDocument) -> str | None:
    """Last agent.terminated reason from semantic events, if present."""
    last: str | None = None
    for ev in doc.semantic_events or []:
        if not isinstance(ev, dict):
            continue
        et = str(ev.get("event_type") or ev.get("kind") or "")
        if et != "agent.terminated":
            continue
        payload = ev.get("safe_payload") or ev.get("data") or {}
        if isinstance(payload, dict):
            last = str(payload.get("reason") or "")
    return last


def _maybe_append_completion_from_session(
    doc: SessionDocument, cells: list[Cell]
) -> None:
    """Append one COMPLETION cell when session evidence shows successful work-backed turn.

    Requires an authoritative ``agent.terminated`` reason of COMPLETED in
    ``semantic_events`` — never invents success from transcript alone.
    """
    from xsimon.ui.cells import CellKind as _CK  # noqa: PLC0415
    from xsimon.ui.presentation import stamp_cell_presentation as _stamp  # noqa: PLC0415
    from xsimon.ui.state import (  # noqa: PLC0415
        UIState,
        cells_since_last_user_task,
        make_completion_cell_from_turn,
        should_emit_completion_cell,
    )

    if any(c.kind is _CK.COMPLETION for c in cells):
        return
    if doc.pending_action:
        return

    reason = _session_last_termination_reason(doc)
    if not reason:
        return

    # Transient UIState mirror so the live predicate applies unchanged.
    shadow = UIState()
    shadow.committed_cells = list(cells)
    shadow.awaiting_confirmation = False
    if not should_emit_completion_cell(
        shadow, reason=reason, was_awaiting_approval=False
    ):
        return
    turn = cells_since_last_user_task(shadow)
    cell = make_completion_cell_from_turn(turn)
    _stamp(cell)
    cells.append(cell)


def _set_tool_group_title(cell: Cell, current_name: str) -> None:
    """Match the title heuristic from ``state.py:_human_tool_group_title``."""
    verb_map = {
        "read_file": "read", "list_files": "list",
        "edit_file": "edit", "write_file": "write",
        "shell": "shell", "grep": "grep",
    }
    n_steps = len(cell.steps or [])
    if n_steps >= 2:
        cell.title = "Inspecting workspace"
        return
    verb = verb_map.get(current_name, current_name)
    if verb in {"read", "list", "grep"}:
        cell.title = "Inspecting workspace"
    elif verb in {"edit", "write"}:
        cell.title = "Preparing change"
    elif verb == "shell":
        cell.title = "Running command"
    else:
        cell.title = "Working"
