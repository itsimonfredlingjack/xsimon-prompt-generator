"""Permission policy, pending confirmations, and process-lifetime grants."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from xsimon.events import EventLedger
from xsimon.workspace import Workspace, is_sensitive_relative


class PermissionAuthError(Exception):
    """Raised when confirmation/grant operations fail."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class PermissionMode(StrEnum):
    AUTO = "AUTO"
    CONFIRM = "CONFIRM"
    BLOCK = "BLOCK"


class ActionCategory(StrEnum):
    READ = "READ"
    WRITE = "WRITE"
    DELETE = "DELETE"
    SHELL = "SHELL"
    NETWORK = "NETWORK"
    INSTALL = "INSTALL"
    GIT = "GIT"
    DOCKER = "DOCKER"
    PRIVILEGE_ESCALATION = "PRIVILEGE_ESCALATION"
    SECRET_ACCESS = "SECRET_ACCESS"


# Hard blocks for coding profile — cannot be weakened by config, grants, or confirmation.
HARD_BLOCK_CATEGORIES = frozenset(
    {
        ActionCategory.DELETE,
        ActionCategory.NETWORK,
        ActionCategory.INSTALL,
        ActionCategory.DOCKER,
        ActionCategory.PRIVILEGE_ESCALATION,
        ActionCategory.SECRET_ACCESS,
    }
)

# Operator profile: only secret file paths remain hard-blocked.
OPERATOR_HARD_BLOCK_CATEGORIES = frozenset(
    {
        ActionCategory.SECRET_ACCESS,
    }
)

DEFAULT_POLICY: dict[ActionCategory, PermissionMode] = {
    ActionCategory.READ: PermissionMode.AUTO,
    ActionCategory.WRITE: PermissionMode.CONFIRM,
    ActionCategory.DELETE: PermissionMode.BLOCK,
    ActionCategory.SHELL: PermissionMode.CONFIRM,
    ActionCategory.NETWORK: PermissionMode.BLOCK,
    ActionCategory.INSTALL: PermissionMode.BLOCK,
    ActionCategory.GIT: PermissionMode.CONFIRM,
    ActionCategory.DOCKER: PermissionMode.BLOCK,
    ActionCategory.PRIVILEGE_ESCALATION: PermissionMode.BLOCK,
    ActionCategory.SECRET_ACCESS: PermissionMode.BLOCK,
}

OPERATOR_POLICY: dict[ActionCategory, PermissionMode] = {
    ActionCategory.READ: PermissionMode.AUTO,
    ActionCategory.WRITE: PermissionMode.AUTO,
    ActionCategory.DELETE: PermissionMode.AUTO,
    ActionCategory.SHELL: PermissionMode.AUTO,
    ActionCategory.NETWORK: PermissionMode.AUTO,
    ActionCategory.INSTALL: PermissionMode.AUTO,
    ActionCategory.GIT: PermissionMode.AUTO,
    ActionCategory.DOCKER: PermissionMode.AUTO,
    ActionCategory.PRIVILEGE_ESCALATION: PermissionMode.CONFIRM,
    ActionCategory.SECRET_ACCESS: PermissionMode.BLOCK,
}


class Clock(Protocol):
    def time(self) -> float: ...


class SystemClock:
    def time(self) -> float:
        return time.time()


class FakeClock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self._t = start

    def time(self) -> float:
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds


def map_user_mode(value: str) -> PermissionMode:
    """Map user-facing policy strings to internal modes."""
    v = value.strip().lower()
    if v in {"auto", "allow", "always"}:
        return PermissionMode.AUTO
    if v in {"confirm", "ask", "prompt"}:
        return PermissionMode.CONFIRM
    if v in {"block", "deny", "never"}:
        return PermissionMode.BLOCK
    raise ValueError(f"Unknown permission mode: {value!r}")


@dataclass(frozen=True, slots=True)
class PermissionRequest:
    category: ActionCategory
    operation: str
    workspace_identity: str
    target: str  # workspace-relative or logical target
    metadata: dict[str, Any] = field(default_factory=dict)
    risk_reason: str | None = None

    def fingerprint(self) -> str:
        payload = {
            "category": self.category.value,
            "operation": self.operation,
            "workspace_identity": self.workspace_identity,
            "target": self.target,
            "metadata": self.metadata,
        }
        canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class PermissionDecision:
    mode: PermissionMode
    reason_code: str
    safe_summary: str
    confirmation_id: str | None = None
    matched_grant_id: str | None = None
    request: PermissionRequest | None = None


@dataclass(frozen=True, slots=True)
class PendingConfirmation:
    confirmation_id: str
    request: PermissionRequest
    fingerprint: str
    workspace_identity: str
    created_at: float
    expires_at: float
    used: bool = False
    denied: bool = False


@dataclass(frozen=True, slots=True)
class Grant:
    grant_id: str
    category: ActionCategory
    workspace_identity: str
    target: str  # exact relative path
    subtree: bool
    created_at: float
    expires_at: float
    revoked: bool = False
    operation: str | None = None


def _target_matches_grant(grant_target: str, request_target: str, *, subtree: bool) -> bool:
    """Component-aware match (not string prefix)."""
    g = grant_target.strip("/.") or "."
    r = request_target.strip("/.") or "."
    if g == ".":
        return subtree  # root subtree grant only if subtree
    if not subtree:
        return g == r
    if r == g:
        return True
    g_parts = g.split("/")
    r_parts = r.split("/")
    if len(r_parts) < len(g_parts):
        return False
    return r_parts[: len(g_parts)] == g_parts


class PermissionEngine:
    """Process-local permission evaluator with grants and pending confirmations."""

    def __init__(
        self,
        workspace: Workspace,
        *,
        ledger: EventLedger | None = None,
        clock: Clock | None = None,
        policy: dict[ActionCategory, PermissionMode] | None = None,
        hard_block_categories: frozenset[ActionCategory] | None = None,
        confirmation_ttl_seconds: float = 300.0,
    ) -> None:
        self.workspace = workspace
        self.ledger = ledger if ledger is not None else EventLedger()
        self.clock = clock if clock is not None else SystemClock()
        self.hard_block_categories = (
            hard_block_categories
            if hard_block_categories is not None
            else HARD_BLOCK_CATEGORIES
        )
        self.policy = dict(DEFAULT_POLICY)
        if policy:
            for cat, mode in policy.items():
                # Cannot weaken hard blocks for this engine instance
                if cat in self.hard_block_categories and mode != PermissionMode.BLOCK:
                    continue
                # Cannot enable external reads via policy
                self.policy[cat] = mode
        self.confirmation_ttl = confirmation_ttl_seconds
        self._pending: dict[str, PendingConfirmation] = {}
        self._grants: dict[str, Grant] = {}

    def evaluate(
        self,
        category: ActionCategory,
        operation: str,
        target: str = ".",
        *,
        metadata: dict[str, Any] | None = None,
        risk_reason: str | None = None,
        create_confirmation: bool = True,
    ) -> PermissionDecision:
        meta = dict(metadata or {})
        # Sensitive path forces SECRET_ACCESS / BLOCK
        if target and target not in {".", ""} and is_sensitive_relative(target):
            category = ActionCategory.SECRET_ACCESS
            risk_reason = risk_reason or "sensitive_path"

        request = PermissionRequest(
            category=category,
            operation=operation,
            workspace_identity=self.workspace.identity,
            target=target or ".",
            metadata=meta,
            risk_reason=risk_reason,
        )

        base_mode = self.policy.get(category, PermissionMode.BLOCK)

        # Hard block categories always BLOCK (profile-specific set)
        if category in self.hard_block_categories:
            decision = PermissionDecision(
                mode=PermissionMode.BLOCK,
                reason_code=f"HARD_BLOCK_{category.value}",
                safe_summary=f"{category.value} is blocked by hard safety policy",
                request=request,
            )
            self._emit_decision(decision)
            return decision

        # External / outside workspace read
        if risk_reason in {
            "OUTSIDE_WORKSPACE",
            "ABSOLUTE_PATH_NOT_ALLOWED",
            "PATH_TRAVERSAL",
            "SYMLINK_ESCAPE",
        }:
            decision = PermissionDecision(
                mode=PermissionMode.BLOCK,
                reason_code=risk_reason,
                safe_summary="Access outside the workspace is blocked",
                request=request,
            )
            self._emit_decision(decision)
            return decision

        mode = base_mode
        matched_grant: str | None = None

        if mode is PermissionMode.CONFIRM:
            grant = self._find_grant(request)
            if grant is not None:
                mode = PermissionMode.AUTO
                matched_grant = grant.grant_id

        confirmation_id = None
        if mode is PermissionMode.CONFIRM and create_confirmation:
            confirmation_id = self.create_confirmation(request).confirmation_id

        if mode is PermissionMode.BLOCK:
            reason = f"BLOCK_{category.value}"
            summary = f"{category.value} is blocked"
        elif mode is PermissionMode.CONFIRM:
            reason = f"CONFIRM_{category.value}"
            summary = f"{category.value} requires confirmation"
        else:
            reason = f"AUTO_{category.value}"
            summary = f"{category.value} allowed automatically"

        if risk_reason:
            reason = risk_reason

        decision = PermissionDecision(
            mode=mode,
            reason_code=reason,
            safe_summary=summary,
            confirmation_id=confirmation_id,
            matched_grant_id=matched_grant,
            request=request,
        )
        self._emit_decision(decision)
        return decision

    def evaluate_read(
        self,
        operation: str,
        target: str = ".",
        *,
        metadata: dict[str, Any] | None = None,
        denial_code: str | None = None,
    ) -> PermissionDecision:
        """Evaluate a repository read (list/read/grep)."""
        if denial_code in {
            "SENSITIVE_PATH",
            "sensitive",
            "IGNORED_PATH",
            # ignored is not secret but still blocked for direct access
        }:
            if denial_code in {"SENSITIVE_PATH", "sensitive"}:
                return self.evaluate(
                    ActionCategory.SECRET_ACCESS,
                    operation,
                    target,
                    metadata=metadata,
                    risk_reason="SENSITIVE_PATH",
                )
        if denial_code in {
            "OUTSIDE_WORKSPACE",
            "ABSOLUTE_PATH_NOT_ALLOWED",
            "PATH_TRAVERSAL",
            "SYMLINK_ESCAPE",
            "outside_workspace",
        }:
            return self.evaluate(
                ActionCategory.READ,
                operation,
                target,
                metadata=metadata,
                risk_reason=denial_code if denial_code.isupper() else denial_code.upper(),
            )
        if target and is_sensitive_relative(target):
            return self.evaluate(
                ActionCategory.SECRET_ACCESS,
                operation,
                target,
                metadata=metadata,
                risk_reason="SENSITIVE_PATH",
            )
        return self.evaluate(
            ActionCategory.READ,
            operation,
            target,
            metadata=metadata,
        )

    def _emit_decision(self, decision: PermissionDecision) -> None:
        payload: dict[str, Any] = {
            "mode": decision.mode.value,
            "reason_code": decision.reason_code,
            "safe_summary": decision.safe_summary,
            "confirmation_id": decision.confirmation_id,
            "matched_grant_id": decision.matched_grant_id,
        }
        if decision.request is not None:
            payload["category"] = decision.request.category.value
            payload["operation"] = decision.request.operation
            payload["target"] = decision.request.target
            payload["workspace_identity"] = decision.request.workspace_identity
            payload["fingerprint"] = decision.request.fingerprint()
        self.ledger.append("permission.evaluated", **payload)

    def create_confirmation(self, request: PermissionRequest) -> PendingConfirmation:
        now = self.clock.time()
        cid = secrets.token_urlsafe(24)  # >= 128 bits
        rec = PendingConfirmation(
            confirmation_id=cid,
            request=request,
            fingerprint=request.fingerprint(),
            workspace_identity=request.workspace_identity,
            created_at=now,
            expires_at=now + self.confirmation_ttl,
        )
        self._pending[cid] = rec
        self.ledger.append(
            "permission.confirmation_created",
            confirmation_id=cid,
            fingerprint=rec.fingerprint,
            workspace_identity=rec.workspace_identity,
            expires_at=rec.expires_at,
            category=request.category.value,
            operation=request.operation,
            target=request.target,
        )
        return rec

    def approve_confirmation(
        self,
        confirmation_id: str,
        *,
        expected_fingerprint: str | None = None,
        expected_workspace: str | None = None,
    ) -> PendingConfirmation:
        rec = self._get_pending(confirmation_id)
        now = self.clock.time()
        if rec.expires_at < now:
            raise PermissionAuthError("confirmation_expired")
        if rec.used:
            raise PermissionAuthError("confirmation_already_used")
        if rec.denied:
            raise PermissionAuthError("confirmation_denied")
        if expected_fingerprint is not None and expected_fingerprint != rec.fingerprint:
            raise PermissionAuthError("confirmation_fingerprint_mismatch")
        if expected_workspace is not None and expected_workspace != rec.workspace_identity:
            raise PermissionAuthError("confirmation_workspace_mismatch")
        if rec.workspace_identity != self.workspace.identity:
            raise PermissionAuthError("confirmation_workspace_mismatch")

        updated = PendingConfirmation(
            confirmation_id=rec.confirmation_id,
            request=rec.request,
            fingerprint=rec.fingerprint,
            workspace_identity=rec.workspace_identity,
            created_at=rec.created_at,
            expires_at=rec.expires_at,
            used=True,
            denied=False,
        )
        self._pending[confirmation_id] = updated
        self.ledger.append(
            "permission.approved",
            confirmation_id=confirmation_id,
            fingerprint=rec.fingerprint,
        )
        return updated

    def deny_confirmation(self, confirmation_id: str) -> PendingConfirmation:
        rec = self._get_pending(confirmation_id)
        updated = PendingConfirmation(
            confirmation_id=rec.confirmation_id,
            request=rec.request,
            fingerprint=rec.fingerprint,
            workspace_identity=rec.workspace_identity,
            created_at=rec.created_at,
            expires_at=rec.expires_at,
            used=True,
            denied=True,
        )
        self._pending[confirmation_id] = updated
        self.ledger.append("permission.denied", confirmation_id=confirmation_id)
        return updated

    def _get_pending(self, confirmation_id: str) -> PendingConfirmation:
        if not confirmation_id or not isinstance(confirmation_id, str):
            raise PermissionAuthError("confirmation_malformed")
        # Opaque urlsafe ids are typically longer than 16 chars
        if len(confirmation_id) < 16:
            raise PermissionAuthError("confirmation_malformed")
        rec = self._pending.get(confirmation_id)
        if rec is None:
            raise PermissionAuthError("confirmation_unknown")
        return rec

    def create_grant(
        self,
        category: ActionCategory,
        target: str,
        *,
        subtree: bool = False,
        ttl_seconds: float = 3600.0,
        operation: str | None = None,
    ) -> Grant:
        if category in HARD_BLOCK_CATEGORIES:
            raise PermissionAuthError("cannot_grant_hard_block")
        if target and is_sensitive_relative(target):
            raise PermissionAuthError("cannot_grant_sensitive_path")
        now = self.clock.time()
        gid = secrets.token_urlsafe(16)
        grant = Grant(
            grant_id=gid,
            category=category,
            workspace_identity=self.workspace.identity,
            target=target or ".",
            subtree=subtree,
            created_at=now,
            expires_at=now + ttl_seconds,
            operation=operation,
        )
        self._grants[gid] = grant
        self.ledger.append(
            "permission.grant_created",
            grant_id=gid,
            category=category.value,
            target=target,
            subtree=subtree,
            expires_at=grant.expires_at,
        )
        return grant

    def revoke_grant(self, grant_id: str) -> None:
        g = self._grants.get(grant_id)
        if g is None:
            raise PermissionAuthError("grant_unknown")
        self._grants[grant_id] = Grant(
            grant_id=g.grant_id,
            category=g.category,
            workspace_identity=g.workspace_identity,
            target=g.target,
            subtree=g.subtree,
            created_at=g.created_at,
            expires_at=g.expires_at,
            revoked=True,
            operation=g.operation,
        )
        self.ledger.append("permission.grant_revoked", grant_id=grant_id)

    def _find_grant(self, request: PermissionRequest) -> Grant | None:
        now = self.clock.time()
        for g in self._grants.values():
            if g.revoked:
                continue
            if g.expires_at < now:
                self.ledger.append("permission.grant_expired", grant_id=g.grant_id)
                continue
            if g.category != request.category:
                continue
            if g.workspace_identity != request.workspace_identity:
                continue
            if g.operation is not None and g.operation != request.operation:
                continue
            if _target_matches_grant(g.target, request.target, subtree=g.subtree):
                return g
        return None
