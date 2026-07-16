"""Phase 4 mutation prepare/apply, journal, and undo."""

from __future__ import annotations

import difflib
import hashlib
import json
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from xsimon.events import EventLedger
from xsimon.permissions import (
    ActionCategory,
    PermissionEngine,
    PermissionMode,
)
from xsimon.protocol import ToolCall, ToolResult, ToolStatus
from xsimon.redaction import redact_content_text
from xsimon.tools.base import make_error_result, make_success_result
from xsimon.workspace import Workspace, WorkspaceError

MAX_SOURCE_BYTES = 256 * 1024
MAX_NEW_FILE_BYTES = 64 * 1024
MAX_PREVIEW_CHARS = 8000


class MutationOp(StrEnum):
    EDIT = "edit_file"
    CREATE = "write_file"


@dataclass(frozen=True, slots=True)
class PreparedMutation:
    operation: MutationOp
    workspace_identity: str
    path: str
    original_bytes: bytes | None  # None for create
    original_hash: str | None
    proposed_bytes: bytes
    proposed_hash: str
    original_mode: int | None
    preview_diff: str
    fingerprint: str
    created_at: float
    tool_call_id: str
    tool_name: str
    old_text: str | None = None
    new_text: str | None = None
    content: str | None = None
    changed_lines_added: int = 0
    changed_lines_removed: int = 0

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "operation": self.operation.value,
            "path": self.path,
            "original_hash": self.original_hash,
            "proposed_hash": self.proposed_hash,
            "preview_diff": self.preview_diff,
            "fingerprint": self.fingerprint,
            "tool_call_id": self.tool_call_id,
        }


@dataclass
class PendingMutation:
    prepared: PreparedMutation
    confirmation_id: str | None
    status: str = "pending"  # pending | approved | denied | cancelled | applied | failed


@dataclass(frozen=True, slots=True)
class AppliedMutation:
    prepared: PreparedMutation
    after_hash: str
    applied_at: float
    mode_preserved: bool
    atomic: bool = True


@dataclass
class UndoTransaction:
    applied: AppliedMutation
    sequence: int
    undone: bool = False
    undone_at: float | None = None


@dataclass
class MutationReceipt:
    status: str
    operation: str
    path: str
    before_hash: str | None
    after_hash: str | None
    diff: str
    mode_preserved: bool
    atomic: bool
    integrity_check: str
    task_validation: str
    lines_added: int
    lines_removed: int

    def to_payload(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "operation": self.operation,
            "path": self.path,
            "before_hash": self.before_hash,
            "after_hash": self.after_hash,
            "diff": self.diff,
            "mode_preserved": self.mode_preserved,
            "atomic": self.atomic,
            "integrity_check": self.integrity_check,
            "task_validation": self.task_validation,
            "validation": self.task_validation,
            "lines_added": self.lines_added,
            "lines_removed": self.lines_removed,
            "truncated": False,
            "mutation": self.status,
        }


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def unified_diff(
    path: str,
    before: str | None,
    after: str,
    *,
    from_label: str | None = None,
    to_label: str | None = None,
) -> str:
    a = (before if before is not None else "").splitlines(keepends=True)
    b = after.splitlines(keepends=True)
    # Ensure difflib sees trailing newline semantics consistently
    if before is not None and before and not before.endswith("\n") and a:
        # keep as-is; splitlines(keepends=True) handles last line without nl
        pass
    diff = difflib.unified_diff(
        a,
        b,
        fromfile=from_label or f"a/{path}",
        tofile=to_label or f"b/{path}",
        lineterm="\n",
    )
    return "".join(diff)


def count_diff_lines(diff: str) -> tuple[int, int]:
    added = removed = 0
    for line in diff.splitlines():
        if line.startswith("+++") or line.startswith("---") or line.startswith("@@"):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return added, removed


def _fingerprint(payload: dict[str, Any]) -> str:
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _count_non_overlapping(haystack: str, needle: str) -> int:
    if not needle:
        return 0
    count = 0
    start = 0
    while True:
        idx = haystack.find(needle, start)
        if idx < 0:
            break
        count += 1
        start = idx + len(needle)
    return count


def _reanchor_context(text: str, old_text: str, *, max_lines: int = 6) -> dict[str, Any]:
    lines = text.splitlines()
    token = next((t for t in old_text.split() if len(t) >= 4), old_text[:20] if old_text else "")
    hit_line = None
    for i, line in enumerate(lines, start=1):
        if token and token in line:
            hit_line = i
            break
    if hit_line is None:
        return {
            "total_lines": len(lines),
            "head": lines[:3],
            "tail": lines[-3:] if lines else [],
            "note": "No exact token match for re-anchoring",
        }
    lo = max(1, hit_line - 2)
    hi = min(len(lines), hit_line + 2)
    return {
        "total_lines": len(lines),
        "match_line": hit_line,
        "context": [
            {"line": n, "text": lines[n - 1][:200]} for n in range(lo, hi + 1)
        ],
    }


class MutationService:
    """Prepare/apply mutations, journal, and process-lifetime undo stack."""

    def __init__(
        self,
        workspace: Workspace,
        *,
        permissions: PermissionEngine | None = None,
        ledger: EventLedger | None = None,
    ) -> None:
        self.workspace = workspace
        self.permissions = permissions
        self.ledger = ledger if ledger is not None else EventLedger()
        self._pending_by_call: dict[str, PendingMutation] = {}
        self._pending_by_confirm: dict[str, PendingMutation] = {}
        self._journal: list[UndoTransaction] = []
        self._seq = 0
        self._latest_preview: str | None = None

    @property
    def journal(self) -> list[UndoTransaction]:
        return self._journal

    def latest_successful(self) -> UndoTransaction | None:
        for tx in reversed(self._journal):
            if not tx.undone:
                return tx
        return None

    def get_pending_for_call(self, tool_call_id: str) -> PendingMutation | None:
        return self._pending_by_call.get(tool_call_id)

    def latest_pending(self) -> PendingMutation | None:
        for p in reversed(list(self._pending_by_call.values())):
            if p.status == "pending":
                return p
        return None

    def latest_diff_text(self) -> str | None:
        pending = self.latest_pending()
        if pending is not None:
            return pending.prepared.preview_diff
        tx = self.latest_successful()
        if tx is not None:
            label = " (undone)" if tx.undone else ""
            return f"{tx.applied.prepared.preview_diff}{label}"
        # Also show last undone if all undone
        if self._journal:
            last = self._journal[-1]
            state = "undone" if last.undone else "active"
            return f"# state: {state}\n{last.applied.prepared.preview_diff}"
        return self._latest_preview

    # --- prepare ---

    def prepare_edit(
        self,
        call: ToolCall,
        *,
        path: str,
        old_text: str,
        new_text: str,
    ) -> ToolResult | PreparedMutation:
        self.ledger.append(
            "mutation.requested",
            operation=MutationOp.EDIT.value,
            path=path,
            tool_call_id=call.id,
        )
        if not old_text or not old_text.strip():
            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary="old_text must be non-empty",
                error_code="EMPTY_ANCHOR",
            )
        if old_text == new_text:
            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary="old_text and new_text must differ",
                error_code="NO_OP",
            )

        try:
            resolved = self.workspace.resolve_for_mutation_edit(path)
            size, _ = self.workspace.stat_size(path)
        except WorkspaceError as exc:
            return make_error_result(
                call,
                status=ToolStatus.DENIED
                if exc.code
                in {
                    "SENSITIVE_PATH",
                    "IGNORED_PATH",
                    "OUTSIDE_WORKSPACE",
                    "ABSOLUTE_PATH_NOT_ALLOWED",
                    "PATH_TRAVERSAL",
                    "SYMLINK_DISABLED",
                    "SYMLINK_ESCAPE",
                }
                else ToolStatus.INVALID,
                summary=exc.message,
                error_code=exc.code,
            )

        if size > MAX_SOURCE_BYTES:
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary=f"Source file exceeds {MAX_SOURCE_BYTES} bytes",
                error_code="oversized_file",
            )

        try:
            raw, _r = self.workspace.read_bytes(path)
        except WorkspaceError as exc:
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary=exc.message,
                error_code=exc.code,
            )

        if b"\x00" in raw[:8192]:
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary="Binary or non-text file",
                error_code="binary_file",
            )
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary="Invalid UTF-8",
                error_code="invalid_utf8",
            )

        # Full-file replacement blocked
        if old_text == text:
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary="Full-file replacement is not allowed; use a smaller unique anchor",
                error_code="FULL_FILE_REPLACE_BLOCKED",
            )

        occurrences = _count_non_overlapping(text, old_text)
        before_hash = content_hash(raw)
        if occurrences == 0:
            ctx = _reanchor_context(text, old_text)
            payload = {
                "ok": False,
                "status": "FAILED",
                "error_code": "ANCHOR_NOT_FOUND",
                "occurrences": 0,
                "file_hash": before_hash,
                "reanchor_context": ctx,
                "error": "Anchor not found (0 matches)",
                "tool": call.name,
            }
            return ToolResult(
                tool_call_id=call.id,
                name=call.name,
                status=ToolStatus.FAILED,
                summary="Anchor not found (0 matches)",
                model_content=json.dumps(payload, ensure_ascii=False),
                metadata=payload,
                error_code="ANCHOR_NOT_FOUND",
            )
        if occurrences > 1:
            # collect match line numbers
            lines_info: list[dict[str, Any]] = []
            start = 0
            while len(lines_info) < 10:
                idx = text.find(old_text, start)
                if idx < 0:
                    break
                line_no = text.count("\n", 0, idx) + 1
                line_text = text.splitlines()[line_no - 1][:200] if text.splitlines() else ""
                lines_info.append({"line": line_no, "text": line_text})
                start = idx + len(old_text)
            payload = {
                "ok": False,
                "status": "FAILED",
                "error_code": "ANCHOR_AMBIGUOUS",
                "occurrences": occurrences,
                "matches": lines_info,
                "file_hash": before_hash,
                "error": f"Anchor ambiguous ({occurrences} matches)",
                "tool": call.name,
            }
            return ToolResult(
                tool_call_id=call.id,
                name=call.name,
                status=ToolStatus.FAILED,
                summary=f"Anchor ambiguous ({occurrences} matches)",
                model_content=json.dumps(payload, ensure_ascii=False),
                metadata=payload,
                error_code="ANCHOR_AMBIGUOUS",
            )

        proposed_text = text.replace(old_text, new_text, 1)
        try:
            proposed_bytes = proposed_text.encode("utf-8")
        except UnicodeEncodeError:
            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary="new_text is not valid UTF-8",
                error_code="invalid_utf8",
            )

        # Preserve exact bytes: if original had BOM, keep it
        if raw.startswith(b"\xef\xbb\xbf") and not proposed_bytes.startswith(b"\xef\xbb\xbf"):
            # decode already stripped BOM into text for utf-8-sig?
            # utf-8 decode keeps BOM as character \ufeff
            pass

        preview = unified_diff(resolved.relative, text, proposed_text)
        if len(preview) > MAX_PREVIEW_CHARS:
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary="Mutation preview exceeds size limit; make a smaller change",
                error_code="PREVIEW_TOO_LARGE",
                metadata={"preview_chars": len(preview), "limit": MAX_PREVIEW_CHARS},
            )

        # Sensitive content in preview: if redaction would alter preview, fail closed
        redacted_preview = redact_content_text(preview)
        if redacted_preview != preview:
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary="Mutation preview contains sensitive content",
                error_code="SENSITIVE_CONTENT_IN_MUTATION",
            )

        added, removed = count_diff_lines(preview)
        mode = resolved.absolute.stat().st_mode
        fp = _fingerprint(
            {
                "op": MutationOp.EDIT.value,
                "ws": self.workspace.identity,
                "path": resolved.relative,
                "before": before_hash,
                "after": content_hash(proposed_bytes),
                "old": old_text,
                "new": new_text,
            }
        )
        prepared = PreparedMutation(
            operation=MutationOp.EDIT,
            workspace_identity=self.workspace.identity,
            path=resolved.relative,
            original_bytes=raw,
            original_hash=before_hash,
            proposed_bytes=proposed_bytes,
            proposed_hash=content_hash(proposed_bytes),
            original_mode=mode,
            preview_diff=preview,
            fingerprint=fp,
            created_at=time.time(),
            tool_call_id=call.id,
            tool_name=call.name,
            old_text=old_text,
            new_text=new_text,
            changed_lines_added=added,
            changed_lines_removed=removed,
        )
        self.ledger.append(
            "mutation.previewed",
            operation=MutationOp.EDIT.value,
            path=prepared.path,
            original_hash=before_hash,
            proposed_hash=prepared.proposed_hash,
            fingerprint=fp,
            lines_added=added,
            lines_removed=removed,
        )
        self._latest_preview = preview
        return prepared

    def prepare_write(
        self,
        call: ToolCall,
        *,
        path: str,
        content: str,
    ) -> ToolResult | PreparedMutation:
        self.ledger.append(
            "mutation.requested",
            operation=MutationOp.CREATE.value,
            path=path,
            tool_call_id=call.id,
        )
        if "\x00" in content:
            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary="Content contains NUL bytes",
                error_code="NUL_CONTENT",
            )
        try:
            content_bytes = content.encode("utf-8")
        except UnicodeEncodeError:
            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary="Content is not valid UTF-8",
                error_code="invalid_utf8",
            )
        if len(content_bytes) > MAX_NEW_FILE_BYTES:
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary=f"New file exceeds {MAX_NEW_FILE_BYTES} bytes",
                error_code="oversized_file",
            )

        try:
            logical, _parent, _target = self.workspace.resolve_for_mutation_create(path)
        except WorkspaceError as exc:
            return make_error_result(
                call,
                status=ToolStatus.DENIED
                if exc.code
                in {
                    "SENSITIVE_PATH",
                    "IGNORED_PATH",
                    "OUTSIDE_WORKSPACE",
                    "ABSOLUTE_PATH_NOT_ALLOWED",
                    "PATH_TRAVERSAL",
                    "SYMLINK_DISABLED",
                    "SYMLINK_ESCAPE",
                    "TARGET_EXISTS",
                }
                else ToolStatus.INVALID,
                summary=exc.message,
                error_code=exc.code,
            )

        preview = unified_diff(
            logical,
            None,
            content,
            from_label="/dev/null",
            to_label=f"b/{logical}",
        )
        if len(preview) > MAX_PREVIEW_CHARS:
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary="Mutation preview exceeds size limit; make a smaller change",
                error_code="PREVIEW_TOO_LARGE",
            )
        redacted_preview = redact_content_text(preview)
        if redacted_preview != preview:
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary="Mutation preview contains sensitive content",
                error_code="SENSITIVE_CONTENT_IN_MUTATION",
            )

        added, removed = count_diff_lines(preview)
        after_hash = content_hash(content_bytes)
        fp = _fingerprint(
            {
                "op": MutationOp.CREATE.value,
                "ws": self.workspace.identity,
                "path": logical,
                "after": after_hash,
                "content": content,
            }
        )
        prepared = PreparedMutation(
            operation=MutationOp.CREATE,
            workspace_identity=self.workspace.identity,
            path=logical,
            original_bytes=None,
            original_hash=None,
            proposed_bytes=content_bytes,
            proposed_hash=after_hash,
            original_mode=None,
            preview_diff=preview,
            fingerprint=fp,
            created_at=time.time(),
            tool_call_id=call.id,
            tool_name=call.name,
            content=content,
            changed_lines_added=added,
            changed_lines_removed=removed,
        )
        self.ledger.append(
            "mutation.previewed",
            operation=MutationOp.CREATE.value,
            path=logical,
            proposed_hash=after_hash,
            fingerprint=fp,
            lines_added=added,
            lines_removed=removed,
        )
        self._latest_preview = preview
        return prepared

    def register_pending(
        self,
        prepared: PreparedMutation,
        *,
        confirmation_id: str | None,
    ) -> PendingMutation:
        pending = PendingMutation(prepared=prepared, confirmation_id=confirmation_id)
        self._pending_by_call[prepared.tool_call_id] = pending
        if confirmation_id:
            self._pending_by_confirm[confirmation_id] = pending
        return pending

    def evaluate_write_permission(
        self, prepared: PreparedMutation
    ) -> Any:
        if self.permissions is None:
            # Default CONFIRM without engine
            class _D:
                mode = PermissionMode.CONFIRM
                reason_code = "CONFIRM_WRITE"
                safe_summary = "Write requires confirmation"
                confirmation_id = None
                matched_grant_id = None

            return _D()
        return self.permissions.evaluate(
            ActionCategory.WRITE,
            prepared.operation.value,
            prepared.path,
            metadata={
                "fingerprint": prepared.fingerprint,
                "proposed_hash": prepared.proposed_hash,
            },
        )

    def apply_prepared(self, prepared: PreparedMutation) -> ToolResult | AppliedMutation:
        """Apply stored prepared mutation after approval / AUTO grant."""
        call = ToolCall(
            id=prepared.tool_call_id,
            name=prepared.tool_name,
            arguments_raw="{}",
        )
        if prepared.workspace_identity != self.workspace.identity:
            self.ledger.append(
                "mutation.stale",
                path=prepared.path,
                error_code="STALE_PREVIEW",
                reason="workspace_mismatch",
            )
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary="Workspace identity mismatch",
                error_code="STALE_PREVIEW",
            )

        self.ledger.append(
            "mutation.started",
            operation=prepared.operation.value,
            path=prepared.path,
            fingerprint=prepared.fingerprint,
        )
        try:
            if prepared.operation is MutationOp.EDIT:
                return self._apply_edit(prepared, call)
            return self._apply_create(prepared, call)
        except WorkspaceError as exc:
            code = exc.code
            if code in {"UNDO_STALE", "TARGET_EXISTS", "SYMLINK_CHANGED"} or "STALE" in code:
                self.ledger.append(
                    "mutation.stale",
                    path=prepared.path,
                    error_code=code,
                )
                return make_error_result(
                    call,
                    status=ToolStatus.FAILED,
                    summary=exc.message,
                    error_code="STALE_PREVIEW" if "STALE" not in code else code,
                )
            self.ledger.append(
                "mutation.failed",
                path=prepared.path,
                error_code=code,
            )
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary=exc.message,
                error_code=code,
            )
        except Exception as exc:  # noqa: BLE001
            self.ledger.append(
                "mutation.failed",
                path=prepared.path,
                error_code="APPLY_FAILED",
            )
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary=f"Apply failed: {exc}",
                error_code="APPLY_FAILED",
            )

    def _apply_edit(
        self, prepared: PreparedMutation, call: ToolCall
    ) -> ToolResult | AppliedMutation:
        # Stale checks
        try:
            self.workspace.resolve_for_mutation_edit(prepared.path)
        except WorkspaceError as exc:
            self.ledger.append("mutation.stale", path=prepared.path, error_code=exc.code)
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary=exc.message,
                error_code="STALE_PREVIEW",
            )
        raw, _ = self.workspace.read_bytes(prepared.path)
        if content_hash(raw) != prepared.original_hash:
            self.ledger.append("mutation.stale", path=prepared.path, error_code="STALE_PREVIEW")
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary="File changed since preview (hash mismatch)",
                error_code="STALE_PREVIEW",
            )
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary="File no longer valid UTF-8",
                error_code="STALE_PREVIEW",
            )
        assert prepared.old_text is not None
        occ = _count_non_overlapping(text, prepared.old_text)
        if occ != 1:
            self.ledger.append(
                "mutation.stale",
                path=prepared.path,
                error_code="STALE_PREVIEW",
                occurrences=occ,
            )
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary=f"Anchor no longer unique (occurrences={occ})",
                error_code="STALE_PREVIEW",
            )
        # Apply
        self.workspace.atomic_replace_file(
            prepared.path,
            prepared.proposed_bytes,
            expected_mode=prepared.original_mode,
        )
        after = prepared.path
        final = self.workspace.read_bytes(after)[0]
        after_hash = content_hash(final)
        if after_hash != prepared.proposed_hash:
            self.ledger.append(
                "mutation.failed",
                path=prepared.path,
                error_code="HASH_MISMATCH",
            )
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary="Post-apply hash mismatch",
                error_code="HASH_MISMATCH",
            )
        applied = AppliedMutation(
            prepared=prepared,
            after_hash=after_hash,
            applied_at=time.time(),
            mode_preserved=True,
            atomic=True,
        )
        self._record_success(applied)
        return applied

    def _apply_create(
        self, prepared: PreparedMutation, call: ToolCall
    ) -> ToolResult | AppliedMutation:
        try:
            self.workspace.resolve_for_mutation_create(prepared.path)
        except WorkspaceError as exc:
            code = "STALE_PREVIEW" if exc.code == "TARGET_EXISTS" else exc.code
            self.ledger.append("mutation.stale", path=prepared.path, error_code=code)
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary=exc.message,
                error_code=code if code != "TARGET_EXISTS" else "STALE_PREVIEW",
            )
        self.workspace.atomic_create_file(prepared.path, prepared.proposed_bytes)
        final = self.workspace.read_bytes(prepared.path)[0]
        after_hash = content_hash(final)
        if after_hash != prepared.proposed_hash:
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary="Post-create hash mismatch",
                error_code="HASH_MISMATCH",
            )
        applied = AppliedMutation(
            prepared=prepared,
            after_hash=after_hash,
            applied_at=time.time(),
            mode_preserved=True,  # created with 0o644
            atomic=True,
        )
        self._record_success(applied)
        return applied

    def _record_success(self, applied: AppliedMutation) -> None:
        self._seq += 1
        tx = UndoTransaction(applied=applied, sequence=self._seq)
        self._journal.append(tx)
        p = applied.prepared
        self.ledger.append(
            "mutation.completed",
            operation=p.operation.value,
            path=p.path,
            before_hash=p.original_hash,
            after_hash=applied.after_hash,
            lines_added=p.changed_lines_added,
            lines_removed=p.changed_lines_removed,
            fingerprint=p.fingerprint,
        )
        self.ledger.append(
            "file.changed",
            operation=p.operation.value,
            path=p.path,
            before_hash=p.original_hash,
            after_hash=applied.after_hash,
        )
        pending = self._pending_by_call.get(p.tool_call_id)
        if pending:
            pending.status = "applied"

    def receipt_from_applied(self, applied: AppliedMutation) -> MutationReceipt:
        p = applied.prepared
        return MutationReceipt(
            status="SUCCESS",
            operation=p.operation.value,
            path=p.path,
            before_hash=p.original_hash,
            after_hash=applied.after_hash,
            diff=p.preview_diff,
            mode_preserved=applied.mode_preserved,
            atomic=applied.atomic,
            integrity_check="PASSED",
            task_validation="NOT_RUN",
            lines_added=p.changed_lines_added,
            lines_removed=p.changed_lines_removed,
        )

    def tool_result_from_applied(
        self, call: ToolCall, applied: AppliedMutation
    ) -> ToolResult:
        receipt = self.receipt_from_applied(applied)
        return make_success_result(
            call,
            summary=(
                f"{applied.prepared.operation.value} applied to "
                f"{applied.prepared.path}"
            ),
            model_payload=receipt.to_payload(),
            truncated=False,
            metadata={
                "path": applied.prepared.path,
                "after_hash": applied.after_hash,
                "before_hash": applied.prepared.original_hash,
            },
        )

    def undo_latest(self) -> dict[str, Any]:
        """Undo latest successful non-undone mutation. User-initiated only."""
        self.ledger.append("undo.requested")
        tx = self.latest_successful()
        if tx is None:
            self.ledger.append("undo.failed", error_code="NO_TRANSACTION")
            return {
                "ok": False,
                "error_code": "NO_TRANSACTION",
                "summary": "No successful mutation to undo",
            }
        applied = tx.applied
        prepared = applied.prepared
        if prepared.workspace_identity != self.workspace.identity:
            self.ledger.append("undo.failed", error_code="WORKSPACE_MISMATCH")
            return {
                "ok": False,
                "error_code": "WORKSPACE_MISMATCH",
                "summary": "Workspace identity mismatch",
            }

        reverse = unified_diff(
            prepared.path,
            prepared.proposed_bytes.decode("utf-8", errors="replace")
            if prepared.operation is MutationOp.CREATE
            else (
                prepared.proposed_bytes.decode("utf-8")
                if prepared.proposed_bytes
                else ""
            ),
            (
                prepared.original_bytes.decode("utf-8")
                if prepared.original_bytes is not None
                else ""
            ),
            from_label=f"b/{prepared.path}",
            to_label=(
                f"a/{prepared.path}"
                if prepared.operation is MutationOp.EDIT
                else "/dev/null"
            ),
        )

        try:
            if prepared.operation is MutationOp.EDIT:
                assert prepared.original_bytes is not None
                # Hash check
                current, _ = self.workspace.read_bytes(prepared.path)
                if content_hash(current) != applied.after_hash:
                    self.ledger.append("undo.failed", error_code="UNDO_STALE")
                    return {
                        "ok": False,
                        "error_code": "UNDO_STALE",
                        "summary": "File changed since mutation; refusing undo",
                        "reverse_diff": reverse,
                    }
                # Reject if now a symlink
                try:
                    self.workspace.resolve_for_mutation_edit(prepared.path)
                except WorkspaceError as exc:
                    self.ledger.append("undo.failed", error_code=exc.code)
                    return {
                        "ok": False,
                        "error_code": "UNDO_STALE",
                        "summary": exc.message,
                    }
                self.workspace.atomic_replace_file(
                    prepared.path,
                    prepared.original_bytes,
                    expected_mode=prepared.original_mode,
                )
            else:
                # CREATE undo: remove only if hash matches
                self.workspace.atomic_remove_created_file(
                    prepared.path,
                    expected_hash=applied.after_hash,
                )
        except WorkspaceError as exc:
            self.ledger.append("undo.failed", error_code=exc.code)
            return {
                "ok": False,
                "error_code": exc.code if exc.code == "UNDO_STALE" else "UNDO_STALE",
                "summary": exc.message,
                "reverse_diff": reverse,
            }

        tx.undone = True
        tx.undone_at = time.time()
        self.ledger.append(
            "undo.completed",
            operation=prepared.operation.value,
            path=prepared.path,
            before_hash=applied.after_hash,
            after_hash=prepared.original_hash,
        )
        return {
            "ok": True,
            "path": prepared.path,
            "operation": prepared.operation.value,
            "reverse_diff": reverse,
            "summary": f"Undid {prepared.operation.value} on {prepared.path}",
        }
