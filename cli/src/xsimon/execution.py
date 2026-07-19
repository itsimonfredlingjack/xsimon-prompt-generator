"""Phase 5 prepared command execution (argv array, shell=False)."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, TextIO

from xsimon.command_policy import (
    BLOCKED_CLASSES,
    DEFAULT_TIMEOUT,
    MAX_PREVIEW_CHARS,
    MAX_TIMEOUT,
    MIN_TIMEOUT,
    CommandClass,
    CommandClassification,
    ShellPolicyMode,
    classify_command,
    max_timeout_for_policy,
    resolve_executable,
    validate_argv_shape,
)
from xsimon.events import EventLedger
from xsimon.permissions import ActionCategory, PermissionEngine, PermissionMode
from xsimon.protocol import ToolCall, ToolResult, ToolStatus
from xsimon.redaction import redact, redact_content_text
from xsimon.risk import RiskTier, risk_tier_for_command
from xsimon.sandbox import (
    SandboxConfig,
    SandboxMode,
    SandboxPlan,
    build_sandbox_plan,
    cleanup_sandbox,
)
from xsimon.tools.base import make_error_result
from xsimon.workspace import Workspace, WorkspaceError

MAX_STDOUT_RETAIN = 64 * 1024
MAX_STDERR_RETAIN = 64 * 1024
MAX_MODEL_OUTPUT = 8000


class ProcessTermination(StrEnum):
    EXITED = "exited"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    SIGNALED = "signaled"
    FAILED_TO_START = "failed_to_start"


@dataclass(frozen=True, slots=True)
class OutputCapture:
    stdout: str
    stderr: str
    stdout_total_bytes: int
    stderr_total_bytes: int
    truncated: bool
    stdout_omitted: int = 0
    stderr_omitted: int = 0
    stdout_head: str = ""
    stdout_tail: str = ""
    stderr_head: str = ""
    stderr_tail: str = ""


@dataclass(frozen=True, slots=True)
class CommandRequest:
    argv: tuple[str, ...]
    cwd: str
    timeout_seconds: int


@dataclass(frozen=True, slots=True)
class PreparedCommand:
    argv: tuple[str, ...]
    executable_path: str
    executable_identity: str  # basename + inode/size or path hash
    workspace_identity: str
    cwd_relative: str
    cwd_absolute: str
    timeout_seconds: int
    classification: CommandClassification
    env_summary: dict[str, str]
    fingerprint: str
    created_at: float
    tool_call_id: str
    display_command: str
    sandbox_plan: SandboxPlan

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "argv": list(self.argv),
            "cwd": self.cwd_relative,
            "timeout_seconds": self.timeout_seconds,
            "classification": self.classification.category.value,
            "executable": Path(self.executable_path).name,
            "fingerprint": self.fingerprint,
            **self.sandbox_plan.receipt_fields(),
        }


@dataclass
class PendingCommand:
    prepared: PreparedCommand
    confirmation_id: str | None
    status: str = "pending"


@dataclass(frozen=True, slots=True)
class ValidationReceipt:
    kind: str  # validation | inspection | build | not_run
    result: str  # PASSED | FAILED | NOT_APPLICABLE | NOT_COMPLETED | NOT_RUN
    command: str
    exit_code: int | None


@dataclass(frozen=True, slots=True)
class CommandResult:
    status: str
    summary: str
    argv: tuple[str, ...]
    cwd: str
    classification: str
    exit_code: int | None
    duration_seconds: float
    stdout: str
    stderr: str
    stdout_total_bytes: int
    stderr_total_bytes: int
    truncated: bool
    termination: ProcessTermination
    validation: ValidationReceipt
    error_code: str | None = None
    retryable: bool = False
    # Sandbox receipt fields (safe; no host paths)
    sandbox_mode: str = "off"
    sandbox_backend: str = "host"
    sandboxed: bool = False
    filesystem_isolation: bool = False
    network_isolation: bool = False
    process_isolation: bool = False
    workspace_access: str = "read_write"
    sandbox_exit_status: str | None = None
    sandbox_failure_reason: str | None = None
    daemon_trust: str = ""
    daemon_locality: str = ""
    image_reference: str = ""
    image_id: str = ""
    container_user: str = ""
    rootfs_readonly: bool = False
    seccomp: str = ""
    pids_limit: int = 0
    memory_mb: int = 0
    cpus: float = 0.0
    nofile: int = 0
    host_etc_bound: bool = False
    mount_categories: tuple[str, ...] = ()

    def display_command(self) -> str:
        if self.argv:
            return " ".join(str(a) for a in self.argv)
        return self.validation.command or ""

    def to_payload(self) -> dict[str, Any]:
        """Full ledger/UI payload. Prefer to_model_receipt() for model-facing JSON."""
        dur = round(self.duration_seconds, 4)
        cmd = self.display_command()
        return {
            # Canonical receipt contract (section 2) — always present for models
            "command": cmd,
            "cwd": self.cwd,
            "exit_code": self.exit_code,
            "duration_s": dur,
            "stdout": self.stdout,
            "stderr": self.stderr,
            # Compatibility / harness fields
            "status": self.status,
            "summary": self.summary,
            "argv": list(self.argv),
            "classification": self.classification,
            "duration_seconds": dur,
            "stdout_total_bytes": self.stdout_total_bytes,
            "stderr_total_bytes": self.stderr_total_bytes,
            "truncated": self.truncated,
            "termination": self.termination.value,
            "validation": {
                "kind": self.validation.kind,
                "result": self.validation.result,
                "command": self.validation.command,
                "exit_code": self.validation.exit_code,
            },
            "error_code": self.error_code,
            "retryable": self.retryable,
            "sandbox_mode": self.sandbox_mode,
            "sandbox_backend": self.sandbox_backend,
            "sandboxed": self.sandboxed,
            "filesystem_isolation": self.filesystem_isolation,
            "network_isolation": self.network_isolation,
            "process_isolation": self.process_isolation,
            "workspace_access": self.workspace_access,
            "sandbox_exit_status": self.sandbox_exit_status,
            "sandbox_failure_reason": self.sandbox_failure_reason,
            "daemon_trust": self.daemon_trust,
            "daemon_locality": self.daemon_locality,
            "image_reference": self.image_reference,
            "image_id": self.image_id,
            "container_user": self.container_user,
            "rootfs_readonly": self.rootfs_readonly,
            "seccomp": self.seccomp,
            "pids_limit": self.pids_limit,
            "memory_mb": self.memory_mb,
            "cpus": self.cpus,
            "nofile": self.nofile,
            "host_etc_bound": self.host_etc_bound,
            "mount_categories": list(self.mount_categories),
        }

    def to_model_receipt(self) -> dict[str, Any]:
        """Compact model-facing receipt: stdout/stderr/exit_code/duration_s + command/cwd."""
        full = self.to_payload()
        return {
            "command": full["command"],
            "cwd": full["cwd"],
            "exit_code": full["exit_code"],
            "duration_s": full["duration_s"],
            "stdout": full["stdout"],
            "stderr": full["stderr"],
            "status": full["status"],
            "truncated": full["truncated"],
            "classification": full["classification"],
            "validation": full["validation"],
            "error_code": full["error_code"],
            "sandboxed": full["sandboxed"],
            "sandbox_backend": full["sandbox_backend"],
        }


def _fingerprint(payload: dict[str, Any]) -> str:
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _exec_identity(path: str) -> str:
    try:
        st = Path(path).stat()
        return f"{path}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return path


def _render_argv(argv: list[str] | tuple[str, ...]) -> str:
    parts: list[str] = []
    for a in argv:
        if re_needs_quote(a):
            parts.append("'" + a.replace("'", "'\"'\"'") + "'")
        else:
            parts.append(a)
    return " ".join(parts)


def re_needs_quote(s: str) -> bool:
    if not s:
        return True
    return any(c.isspace() or c in "\"'`$&|;<>(){}[]*?" for c in s)


def _bounded_stream_capture(
    stream,
    *,
    max_retain: int,
    on_chunk: Any | None = None,
) -> tuple[bytes, int, bool]:
    """Read stream fully; retain head+tail up to max_retain bytes."""
    total = 0
    head = bytearray()
    tail = bytearray()
    half = max(max_retain // 2, 1)
    truncated = False
    while True:
        chunk = stream.read(4096)
        if not chunk:
            break
        total += len(chunk)
        if on_chunk is not None:
            try:
                on_chunk(chunk)
            except Exception:
                pass
        if len(head) < half:
            need = half - len(head)
            head.extend(chunk[:need])
            rest = chunk[need:]
        else:
            rest = chunk
            truncated = True
        if rest:
            tail.extend(rest)
            if len(tail) > half:
                truncated = True
                tail = tail[-half:]
    if total <= max_retain and not truncated:
        data = bytes(head) + bytes(tail)
        return data, total, False
    # reconstruct retained = head + tail (may overlap conceptually)
    retained = bytes(head) + b"\n...[omitted]...\n" + bytes(tail)
    if len(retained) > max_retain:
        retained = retained[:max_retain]
    return retained, total, True


class ExecutionService:
    """Prepare and run confined commands with confirmation integration."""

    def __init__(
        self,
        workspace: Workspace,
        *,
        permissions: PermissionEngine | None = None,
        ledger: EventLedger | None = None,
        sandbox: SandboxConfig | None = None,
        shell_policy: str | ShellPolicyMode = ShellPolicyMode.STRICT,
        hard_confirm: bool = True,
        profile_operator: bool = False,
    ) -> None:
        self.workspace = workspace
        self.permissions = permissions
        self.ledger = ledger if ledger is not None else EventLedger()
        self.sandbox = sandbox if sandbox is not None else SandboxConfig()
        if isinstance(shell_policy, ShellPolicyMode):
            self.shell_policy = shell_policy
        else:
            self.shell_policy = ShellPolicyMode(
                str(shell_policy or ShellPolicyMode.STRICT.value).lower()
            )
        # Section 4: HARD_CONFIRM tier (sudo/wipe/reboot). False = YOLO for that tier only.
        self.hard_confirm = bool(hard_confirm)
        self.profile_operator = bool(profile_operator)
        self._pending: dict[str, PendingCommand] = {}
        self._last_result: CommandResult | None = None

    @property
    def last_result(self) -> CommandResult | None:
        return self._last_result

    @property
    def is_host_policy(self) -> bool:
        return self.shell_policy is ShellPolicyMode.HOST

    def prepare(
        self,
        call: ToolCall,
        *,
        argv: list[str],
        cwd: str = ".",
        timeout_seconds: int = DEFAULT_TIMEOUT,
    ) -> ToolResult | PreparedCommand:
        self.ledger.append(
            "command.requested",
            argv=list(argv),
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            tool_call_id=call.id,
            shell_policy=self.shell_policy.value,
        )

        try:
            shape = validate_argv_shape(argv, policy_mode=self.shell_policy)
        except TypeError:
            shape = validate_argv_shape(argv)
        if shape:
            self.ledger.append("command.blocked", reason=shape, argv=list(argv))
            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary=f"Invalid argv: {shape}",
                error_code=shape,
            )

        try:
            timeout = int(timeout_seconds)
        except (TypeError, ValueError):
            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary="timeout_seconds must be an integer",
                error_code="INVALID_TIMEOUT",
            )
        max_to = max_timeout_for_policy(self.shell_policy)
        if timeout < MIN_TIMEOUT or timeout > max_to:
            return make_error_result(
                call,
                status=ToolStatus.INVALID,
                summary=f"timeout_seconds must be {MIN_TIMEOUT}..{max_to}",
                error_code="INVALID_TIMEOUT",
            )

        try:
            classification = classify_command(argv, policy_mode=self.shell_policy)
        except TypeError:
            # Test doubles may still use the old single-arg signature.
            classification = classify_command(argv)
        self.ledger.append(
            "command.classified",
            category=classification.category.value,
            reason=classification.reason,
            allowed=classification.allowed,
            argv=list(argv),
            shell_policy=self.shell_policy.value,
        )
        if classification.is_blocked:
            self.ledger.append(
                "command.blocked",
                category=classification.category.value,
                reason=classification.reason,
                argv=list(argv),
            )
            return make_error_result(
                call,
                status=ToolStatus.DENIED,
                summary=f"Command blocked: {classification.reason}",
                error_code=classification.category.value,
                metadata={
                    "classification": classification.category.value,
                    "reason": classification.reason,
                    "argv": list(argv),
                },
            )

        # Resolve cwd through workspace (strict, no ignored/sensitive)
        try:
            cwd_rel = cwd or "."
            cwd_res = self.workspace.resolve(cwd_rel, expect_dir=True)
            # Stricter for execution: reject cwd paths with symlink components
            if cwd_res.relative not in {".", ""} and self.workspace._path_has_symlink_component(
                cwd_res.relative
            ):
                return make_error_result(
                    call,
                    status=ToolStatus.DENIED,
                    summary="cwd path contains symlink",
                    error_code="SYMLINK_DISABLED",
                )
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
                }
                else ToolStatus.INVALID,
                summary=exc.message,
                error_code=exc.code,
            )

        exe_name = argv[0]
        if self.is_host_policy and ("/" in exe_name or "\\" in exe_name):
            exe_path = exe_name if Path(exe_name).is_file() else None
            if exe_path is None:
                # still try PATH basename
                exe_path = resolve_executable(Path(exe_name).name)
        else:
            exe_path = resolve_executable(exe_name)
        if not exe_path:
            self.ledger.append(
                "command.blocked",
                reason="executable_not_found",
                argv=list(argv),
            )
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary=f"Executable not found on PATH: {exe_name}",
                error_code="EXECUTABLE_NOT_FOUND",
            )

        display = _render_argv(argv)
        if len(display) > MAX_PREVIEW_CHARS:
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary="Command preview too large",
                error_code="COMMAND_PREVIEW_TOO_LARGE",
            )

        env_summary = {
            "PATH": "(parent PATH, sanitized)",
            "HOME": "(isolated temporary directory)",
            "GIT_TERMINAL_PROMPT": "0",
            "PAGER": "cat",
        }
        identity = _exec_identity(exe_path)

        # Probe sandbox and bind policy into the prepared command fingerprint.
        # launch_argv is rebuilt at run with a fresh private HOME.
        placeholder_home = Path(tempfile.gettempdir()) / "xsimon-sbx-probe"
        probe_env = self._build_env(placeholder_home)
        argv_exec_probe = [exe_path, *argv[1:]]
        plan, caps, sbx_err = build_sandbox_plan(
            mode=self.sandbox.mode,
            backend_pref=self.sandbox.backend,
            argv_exec=argv_exec_probe,
            workspace_root=self.workspace.root,
            cwd=Path(cwd_res.absolute),
            tmp_home=placeholder_home,
            env=probe_env,
            workspace_access=self.sandbox.workspace_access,
            image=getattr(self.sandbox, "image", "alpine:latest"),
            pids_limit=int(getattr(self.sandbox, "pids_limit", 256)),
            memory_mb=int(getattr(self.sandbox, "memory_mb", 2048)),
            cpus=float(getattr(self.sandbox, "cpus", 2.0)),
            nofile=int(getattr(self.sandbox, "nofile", 1024)),
        )
        self.ledger.append(
            "sandbox.probed",
            mode=self.sandbox.mode,
            backend_pref=self.sandbox.backend,
            available=bool(caps and caps.available and caps.healthy),
            backend=caps.backend_name if caps else plan.backend,
            reason=(caps.reason_unavailable if caps else "") or "",
            daemon_trust=getattr(caps, "daemon_trust", "") if caps else "",
            daemon_locality=getattr(caps, "daemon_locality", "") if caps else "",
        )
        if sbx_err in {"SANDBOX_UNAVAILABLE", "SANDBOX_REMOTE_DAEMON_DENIED"}:
            self.ledger.append(
                "sandbox.unavailable",
                mode=self.sandbox.mode,
                reason=(caps.reason_unavailable if caps else "unavailable"),
                error_code=sbx_err,
            )
            summary = (
                "Sandbox required but remote Docker daemon is denied"
                if sbx_err == "SANDBOX_REMOTE_DAEMON_DENIED"
                else (
                    "Sandbox required but no hardened backend is available: "
                    f"{(caps.reason_unavailable if caps else 'unavailable')}"
                )
            )
            return make_error_result(
                call,
                status=ToolStatus.FAILED,
                summary=summary,
                error_code=sbx_err,
                metadata={
                    "sandbox_mode": self.sandbox.mode,
                    "sandbox_backend": caps.backend_name if caps else "none",
                    "reason": caps.reason_unavailable if caps else "unavailable",
                    "daemon_locality": getattr(caps, "daemon_locality", "") if caps else "",
                },
            )
        if plan.sandboxed:
            self.ledger.append(
                "sandbox.available",
                backend=plan.backend,
                backend_identity=plan.backend_identity,
            )
            self.ledger.append(
                "sandbox.plan_created",
                **plan.to_safe_dict(),
            )
        elif self.sandbox.mode == SandboxMode.AUTO.value:
            self.ledger.append(
                "sandbox.unavailable",
                mode=self.sandbox.mode,
                reason=(caps.reason_unavailable if caps else "host fallback"),
                host_fallback=True,
            )

        fp = _fingerprint(
            {
                "argv": argv,
                "cwd": cwd_res.relative,
                "timeout": timeout,
                "ws": self.workspace.identity,
                "exe": identity,
                "class": classification.category.value,
                **plan.policy_fingerprint_payload(),
            }
        )
        prepared = PreparedCommand(
            argv=tuple(argv),
            executable_path=exe_path,
            executable_identity=identity,
            workspace_identity=self.workspace.identity,
            cwd_relative=cwd_res.relative,
            cwd_absolute=str(cwd_res.absolute),
            timeout_seconds=timeout,
            classification=classification,
            env_summary=env_summary,
            fingerprint=fp,
            created_at=time.time(),
            tool_call_id=call.id,
            display_command=display,
            sandbox_plan=plan,
        )
        tier = risk_tier_for_command(
            classification, list(argv), shell_policy=self.shell_policy
        )
        self.ledger.append(
            "command.previewed",
            argv=list(argv),
            cwd=cwd_res.relative,
            timeout_seconds=timeout,
            classification=classification.category.value,
            risk_tier=tier.value,
            fingerprint=fp,
            sandbox_mode=plan.mode,
            sandbox_backend=plan.backend,
            sandboxed=plan.sandboxed,
        )
        self.ledger.append(
            "risk.tier",
            tier=tier.value,
            tool="shell",
            classification=classification.category.value,
            argv=list(argv)[:8],
        )
        return prepared

    def risk_tier(self, prepared: PreparedCommand) -> RiskTier:
        return risk_tier_for_command(
            prepared.classification,
            list(prepared.argv),
            shell_policy=self.shell_policy,
        )

    def evaluate_permission(self, prepared: PreparedCommand):
        if self.permissions is None:

            class _D:
                mode = PermissionMode.CONFIRM
                reason_code = "CONFIRM_SHELL"
                safe_summary = "Command requires confirmation"
                confirmation_id = None
                matched_grant_id = None

            return _D()

        tier = self.risk_tier(prepared)
        category = ActionCategory.SHELL
        risk_reason = None

        if tier is RiskTier.HARD_CONFIRM:
            category = ActionCategory.PRIVILEGE_ESCALATION
            risk_reason = prepared.classification.reason or "hard_confirm_tier"
            if not self.hard_confirm:
                # YOLO: nuclear tier still logged but AUTO
                self.ledger.append(
                    "risk.yolo",
                    tier=tier.value,
                    argv=list(prepared.argv)[:8],
                )
                return self.permissions.evaluate(
                    ActionCategory.SHELL,
                    "shell",
                    f"cmd:{prepared.fingerprint}",
                    metadata={
                        "fingerprint": prepared.fingerprint,
                        "argv": list(prepared.argv),
                        "cwd": prepared.cwd_relative,
                        "classification": prepared.classification.category.value,
                        "timeout": prepared.timeout_seconds,
                        "shell_policy": self.shell_policy.value,
                        "risk_tier": tier.value,
                        "hard_confirm": False,
                    },
                    risk_reason="yolo_hard_confirm_disabled",
                )
        elif tier is RiskTier.AUTO:
            # Inspection: force AUTO path via READ-like shell auto
            category = ActionCategory.SHELL
            risk_reason = "risk_tier_auto"
        else:
            # EXPLAIN_EXECUTE — operator AUTO; coding CONFIRM via SHELL policy
            category = ActionCategory.SHELL
            risk_reason = "risk_tier_explain_execute"

        # Target binds the exact command fingerprint for narrow grants.
        return self.permissions.evaluate(
            category,
            "shell",
            f"cmd:{prepared.fingerprint}",
            metadata={
                "fingerprint": prepared.fingerprint,
                "argv": list(prepared.argv),
                "cwd": prepared.cwd_relative,
                "classification": prepared.classification.category.value,
                "timeout": prepared.timeout_seconds,
                "shell_policy": self.shell_policy.value,
                "risk_tier": tier.value,
                "hard_confirm": self.hard_confirm,
            },
            risk_reason=risk_reason,
        )

    def register_pending(
        self, prepared: PreparedCommand, *, confirmation_id: str | None
    ) -> PendingCommand:
        pending = PendingCommand(prepared=prepared, confirmation_id=confirmation_id)
        self._pending[prepared.tool_call_id] = pending
        return pending

    def run_prepared(
        self,
        prepared: PreparedCommand,
        *,
        cancel_flag: list[bool] | None = None,
        stream_out: TextIO | None = None,
        on_stdout: Callable[[str], Any] | None = None,
        on_stderr: Callable[[str], Any] | None = None,
    ) -> CommandResult:
        """Execute exact stored prepared command.

        Live output is forwarded via ``on_stdout`` / ``on_stderr`` callbacks
        (preferred) or a legacy ``stream_out`` text stream for stdout only.
        Core never writes to the process terminal directly.
        """
        cancel_flag = cancel_flag if cancel_flag is not None else [False]

        # Stale / identity checks
        if prepared.workspace_identity != self.workspace.identity:
            return self._fail_result(
                prepared,
                status="STALE",
                error_code="STALE_COMMAND",
                summary="Workspace identity mismatch",
                termination=ProcessTermination.FAILED_TO_START,
            )
        # Host-policy classes are allowed even if they share naming with blocked strict classes.
        if (
            not self.is_host_policy
            and prepared.classification.category in BLOCKED_CLASSES
        ) or (
            self.is_host_policy and not prepared.classification.allowed
        ):
            return self._fail_result(
                prepared,
                status="DENIED",
                error_code=prepared.classification.category.value,
                summary="Command is blocked",
                termination=ProcessTermination.FAILED_TO_START,
            )

        try:
            cwd_res = self.workspace.resolve(prepared.cwd_relative, expect_dir=True)
        except WorkspaceError as exc:
            return self._fail_result(
                prepared,
                status="STALE",
                error_code="STALE_COMMAND",
                summary=exc.message,
                termination=ProcessTermination.FAILED_TO_START,
            )
        if str(cwd_res.absolute) != prepared.cwd_absolute:
            # allow resolve path differences only if same realpath
            try:
                if Path(cwd_res.absolute).resolve() != Path(prepared.cwd_absolute).resolve():
                    return self._fail_result(
                        prepared,
                        status="STALE",
                        error_code="STALE_COMMAND",
                        summary="cwd changed since preview",
                        termination=ProcessTermination.FAILED_TO_START,
                    )
            except OSError:
                return self._fail_result(
                    prepared,
                    status="STALE",
                    error_code="STALE_COMMAND",
                    summary="cwd changed since preview",
                    termination=ProcessTermination.FAILED_TO_START,
                )

        exe_now = resolve_executable(prepared.argv[0])
        if not exe_now or _exec_identity(exe_now) != prepared.executable_identity:
            # path may differ if PATH order same binary — compare realpath inode
            if not exe_now:
                return self._fail_result(
                    prepared,
                    status="STALE",
                    error_code="STALE_COMMAND",
                    summary="Executable no longer found",
                    termination=ProcessTermination.FAILED_TO_START,
                )
            if Path(exe_now).resolve() != Path(prepared.executable_path).resolve():
                return self._fail_result(
                    prepared,
                    status="STALE",
                    error_code="STALE_COMMAND",
                    summary="Executable identity changed",
                    termination=ProcessTermination.FAILED_TO_START,
                )

        tmp_home = Path(tempfile.mkdtemp(prefix="xsimon-cmd-home-"))
        active_plan: SandboxPlan | None = None
        try:
            for sub in ("config", "cache", "data"):
                (tmp_home / sub).mkdir(parents=True, exist_ok=True)
            env = self._build_env(tmp_home)
            argv_exec = [exe_now, *prepared.argv[1:]]

            # Rebuild sandbox launch with the real private HOME; re-check policy.
            run_plan, run_caps, run_sbx_err = build_sandbox_plan(
                mode=self.sandbox.mode,
                backend_pref=self.sandbox.backend,
                argv_exec=argv_exec,
                workspace_root=self.workspace.root,
                cwd=Path(cwd_res.absolute),
                tmp_home=tmp_home,
                env=env,
                workspace_access=self.sandbox.workspace_access,
                image=getattr(self.sandbox, "image", "alpine:latest"),
                pids_limit=int(getattr(self.sandbox, "pids_limit", 256)),
                memory_mb=int(getattr(self.sandbox, "memory_mb", 2048)),
                cpus=float(getattr(self.sandbox, "cpus", 2.0)),
                nofile=int(getattr(self.sandbox, "nofile", 1024)),
            )
            if run_sbx_err in {"SANDBOX_UNAVAILABLE", "SANDBOX_REMOTE_DAEMON_DENIED"}:
                self.ledger.append(
                    "sandbox.unavailable",
                    mode=self.sandbox.mode,
                    reason=(
                        run_caps.reason_unavailable if run_caps else "unavailable"
                    ),
                    error_code=run_sbx_err,
                )
                summary = (
                    "Sandbox required but remote Docker daemon is denied"
                    if run_sbx_err == "SANDBOX_REMOTE_DAEMON_DENIED"
                    else (
                        "Sandbox required but no hardened backend is available: "
                        f"{(run_caps.reason_unavailable if run_caps else 'unavailable')}"
                    )
                )
                return self._fail_result(
                    prepared,
                    status="FAILED",
                    error_code=run_sbx_err,
                    summary=summary,
                    termination=ProcessTermination.FAILED_TO_START,
                    sandbox_exit_status="unavailable",
                    sandbox_failure_reason=(
                        run_caps.reason_unavailable if run_caps else "unavailable"
                    ),
                )
            if not run_plan.policy_matches(prepared.sandbox_plan):
                self.ledger.append(
                    "sandbox.failed",
                    reason="policy_changed",
                    approved=prepared.sandbox_plan.to_safe_dict(),
                    current=run_plan.to_safe_dict(),
                )
                return self._fail_result(
                    prepared,
                    status="STALE",
                    error_code="STALE_COMMAND",
                    summary="Sandbox policy or backend changed since approval",
                    termination=ProcessTermination.FAILED_TO_START,
                    sandbox_exit_status="stale",
                    sandbox_failure_reason="sandbox_policy_changed",
                )
            active_plan = run_plan
            launch_argv = list(run_plan.launch_argv)
            # Host runner uses child env; docker/bwrap inject env via wrapper.
            child_env = env if not run_plan.sandboxed else self._supervisor_env()
            child_cwd = (
                str(cwd_res.absolute)
                if not run_plan.sandboxed
                else str(self.workspace.root)
            )

            self.ledger.append(
                "command.started",
                argv=list(prepared.argv),
                cwd=prepared.cwd_relative,
                timeout_seconds=prepared.timeout_seconds,
                sandboxed=run_plan.sandboxed,
                sandbox_backend=run_plan.backend,
            )
            if run_plan.sandboxed:
                self.ledger.append(
                    "sandbox.started",
                    backend=run_plan.backend,
                    network_isolation=run_plan.network_isolation,
                    filesystem_isolation=run_plan.filesystem_isolation,
                )
            started = time.perf_counter()
            termination = ProcessTermination.EXITED
            exit_code: int | None = None
            stdout_data = b""
            stderr_data = b""
            stdout_total = 0
            stderr_total = 0
            truncated = False

            try:
                popen_kwargs: dict[str, Any] = {
                    "args": launch_argv,
                    "cwd": child_cwd,
                    "env": child_env,
                    "stdin": subprocess.DEVNULL,
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.PIPE,
                    "shell": False,
                }
                # Process group for tree kill
                if os.name == "posix":
                    popen_kwargs["start_new_session"] = True

                proc = subprocess.Popen(**popen_kwargs)  # noqa: S603 — argv list, shell=False
            except OSError as exc:
                if active_plan is not None:
                    cleanup_sandbox(active_plan)
                    self.ledger.append(
                        "sandbox.failed",
                        reason="spawn_failed",
                        error=str(exc),
                    )
                return self._fail_result(
                    prepared,
                    status="FAILED",
                    error_code="SPAWN_FAILED",
                    summary=f"Failed to start process: {exc}",
                    termination=ProcessTermination.FAILED_TO_START,
                    sandbox_exit_status="setup_failed" if run_plan.sandboxed else None,
                    sandbox_failure_reason=str(exc) if run_plan.sandboxed else None,
                )

            out_chunks: list[bytes] = []
            err_chunks: list[bytes] = []
            out_total = [0]
            err_total = [0]
            out_trunc = [False]
            err_trunc = [False]

            def _reader(
                stream, store: list[bytes], total: list[int], trunc: list[bool], is_err: bool
            ):
                half = MAX_STDOUT_RETAIN // 2 if not is_err else MAX_STDERR_RETAIN // 2
                head = bytearray()
                tail = bytearray()
                while True:
                    try:
                        chunk = stream.read(4096)
                    except Exception:
                        break
                    if not chunk:
                        break
                    total[0] += len(chunk)
                    try:
                        text = chunk.decode("utf-8", errors="replace")
                    except Exception:
                        text = ""
                    if text:
                        if is_err:
                            if on_stderr is not None:
                                try:
                                    on_stderr(text)
                                except Exception:
                                    pass
                        else:
                            if on_stdout is not None:
                                try:
                                    on_stdout(text)
                                except Exception:
                                    pass
                            elif stream_out is not None:
                                try:
                                    stream_out.write(text)
                                    stream_out.flush()
                                except Exception:
                                    pass
                    if len(head) < half:
                        need = half - len(head)
                        head.extend(chunk[:need])
                        rest = chunk[need:]
                    else:
                        rest = chunk
                        trunc[0] = True
                    if rest:
                        tail.extend(rest)
                        if len(tail) > half:
                            trunc[0] = True
                            del tail[: len(tail) - half]
                if trunc[0]:
                    store.append(bytes(head) + b"\n...[omitted]...\n" + bytes(tail))
                else:
                    store.append(bytes(head) + bytes(tail))

            t_out = threading.Thread(
                target=_reader,
                args=(proc.stdout, out_chunks, out_total, out_trunc, False),
                daemon=True,
            )
            t_err = threading.Thread(
                target=_reader,
                args=(proc.stderr, err_chunks, err_total, err_trunc, True),
                daemon=True,
            )
            t_out.start()
            t_err.start()

            deadline = started + prepared.timeout_seconds
            timed_out = False
            cancelled = False
            while True:
                if cancel_flag[0]:
                    cancelled = True
                    self._terminate_tree(proc, plan=active_plan)
                    break
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    timed_out = True
                    self._terminate_tree(proc, plan=active_plan)
                    break
                try:
                    exit_code = proc.wait(timeout=min(0.1, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue

            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)
            try:
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
            except Exception:
                pass
            # Ensure reaped
            try:
                if proc.poll() is None:
                    self._terminate_tree(proc, escalate=True, plan=active_plan)
                    proc.wait(timeout=2)
            except Exception:
                pass
            if exit_code is None:
                exit_code = proc.poll()

            # Always clean sandbox supervisor state after exit
            if active_plan is not None and active_plan.sandboxed:
                if timed_out or cancelled:
                    cleanup_sandbox(active_plan)
                    self.ledger.append(
                        "sandbox.terminated",
                        backend=active_plan.backend,
                        reason="timed_out" if timed_out else "cancelled",
                    )
                else:
                    cleanup_sandbox(active_plan)
                    self.ledger.append(
                        "sandbox.completed",
                        backend=active_plan.backend,
                        exit_code=exit_code,
                    )

            duration = time.perf_counter() - started
            stdout_data = out_chunks[0] if out_chunks else b""
            stderr_data = err_chunks[0] if err_chunks else b""
            stdout_total = out_total[0]
            stderr_total = err_total[0]
            truncated = out_trunc[0] or err_trunc[0]

            if timed_out:
                termination = ProcessTermination.TIMED_OUT
            elif cancelled:
                termination = ProcessTermination.CANCELLED
            else:
                termination = ProcessTermination.EXITED

            stdout_text = redact_content_text(
                stdout_data.decode("utf-8", errors="replace")
            )
            stderr_text = redact_content_text(
                stderr_data.decode("utf-8", errors="replace")
            )
            # Bound model-visible combined
            model_stdout, model_stderr = _bound_model_output(stdout_text, stderr_text)
            if len(stdout_text) + len(stderr_text) > MAX_MODEL_OUTPUT:
                truncated = True

            validation = self._validation_receipt(prepared, exit_code, termination)
            sandbox_exit_status: str | None = None
            if run_plan.sandboxed:
                if timed_out or cancelled:
                    sandbox_exit_status = "terminated"
                elif exit_code == 0:
                    sandbox_exit_status = "ok"
                else:
                    sandbox_exit_status = "command_failed"

            if termination is ProcessTermination.TIMED_OUT:
                status = "TIMED_OUT"
                summary = f"Timed out after {prepared.timeout_seconds}s"
                error_code = "TIMED_OUT"
                self.ledger.append(
                    "command.timed_out",
                    argv=list(prepared.argv),
                    duration_seconds=duration,
                    stdout_total_bytes=stdout_total,
                    stderr_total_bytes=stderr_total,
                )
            elif termination is ProcessTermination.CANCELLED:
                status = "CANCELLED"
                summary = "Command cancelled by user"
                error_code = "cancelled"
                self.ledger.append(
                    "command.cancelled",
                    argv=list(prepared.argv),
                    duration_seconds=duration,
                )
            elif exit_code == 0:
                status = "SUCCESS"
                summary = f"Command exited 0 ({prepared.classification.category.value})"
                error_code = None
                self.ledger.append(
                    "command.completed",
                    argv=list(prepared.argv),
                    exit_code=exit_code,
                    duration_seconds=duration,
                    truncated=truncated,
                    classification=prepared.classification.category.value,
                    sandboxed=run_plan.sandboxed,
                )
            else:
                status = "FAILED"
                summary = f"Command exited {exit_code}"
                error_code = "NONZERO_EXIT"
                self.ledger.append(
                    "command.failed",
                    argv=list(prepared.argv),
                    exit_code=exit_code,
                    duration_seconds=duration,
                    truncated=truncated,
                    sandboxed=run_plan.sandboxed,
                )

            if truncated:
                self.ledger.append(
                    "command.output_truncated",
                    stdout_total_bytes=stdout_total,
                    stderr_total_bytes=stderr_total,
                )

            if validation.kind == "validation":
                self.ledger.append(
                    "validation.completed",
                    result=validation.result,
                    command=validation.command,
                    exit_code=exit_code,
                    classification=prepared.classification.category.value,
                )

            self.ledger.append(
                "command.terminated",
                termination=termination.value,
                exit_code=exit_code,
            )

            result = CommandResult(
                status=status,
                summary=summary,
                argv=prepared.argv,
                cwd=prepared.cwd_relative,
                classification=prepared.classification.category.value,
                exit_code=exit_code,
                duration_seconds=duration,
                stdout=model_stdout,
                stderr=model_stderr,
                stdout_total_bytes=stdout_total,
                stderr_total_bytes=stderr_total,
                truncated=truncated,
                termination=termination,
                validation=validation,
                error_code=error_code,
                retryable=False,
                sandbox_mode=run_plan.mode,
                sandbox_backend=run_plan.backend,
                sandboxed=run_plan.sandboxed,
                filesystem_isolation=run_plan.filesystem_isolation,
                network_isolation=run_plan.network_isolation,
                process_isolation=run_plan.process_isolation,
                workspace_access=run_plan.workspace_access,
                sandbox_exit_status=sandbox_exit_status,
                daemon_trust=run_plan.daemon_trust,
                daemon_locality=run_plan.daemon_locality,
                image_reference=run_plan.image_reference,
                image_id=run_plan.image_id,
                container_user=run_plan.container_user,
                rootfs_readonly=run_plan.rootfs_readonly,
                seccomp=run_plan.seccomp,
                pids_limit=run_plan.pids_limit,
                memory_mb=run_plan.memory_mb,
                cpus=run_plan.cpus,
                nofile=run_plan.nofile,
                host_etc_bound=run_plan.host_etc_bound,
                mount_categories=run_plan.mount_categories,
            )
            self._last_result = result
            return result
        finally:
            if active_plan is not None:
                try:
                    cleanup_sandbox(active_plan)
                except Exception:
                    pass
            # Clean isolated home
            try:
                import shutil

                shutil.rmtree(tmp_home, ignore_errors=True)
            except Exception:
                pass

    def tool_result_from_command(
        self, call: ToolCall, result: CommandResult
    ) -> ToolResult:
        receipt = result.to_model_receipt()
        full = result.to_payload()
        status_map = {
            "SUCCESS": ToolStatus.SUCCESS,
            "FAILED": ToolStatus.FAILED,
            "DENIED": ToolStatus.DENIED,
            "CANCELLED": ToolStatus.CANCELLED,
            "TIMED_OUT": ToolStatus.FAILED,
            "STALE": ToolStatus.FAILED,
        }
        st = status_map.get(result.status, ToolStatus.FAILED)
        # SUCCESS with truncated still SUCCESS but truncated flag set
        if result.truncated and st is ToolStatus.SUCCESS:
            st = ToolStatus.TRUNCATED
        code = result.exit_code
        dur = round(result.duration_seconds, 3)
        summary = f"exit={code} duration_s={dur} — {result.summary}"
        return ToolResult(
            tool_call_id=call.id,
            name=call.name,
            status=st,
            summary=summary,
            model_content=json.dumps(redact(receipt), ensure_ascii=False),
            metadata=redact(full) if isinstance(redact(full), dict) else {},
            error_code=result.error_code,
            retryable=result.retryable,
            truncated=result.truncated,
        )

    def _build_env(self, tmp_home: Path) -> dict[str, str]:
        path = os.environ.get("PATH", "/usr/bin:/bin")
        env: dict[str, str] = {
            "PATH": path,
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "LC_ALL": os.environ.get("LC_ALL", os.environ.get("LANG", "C.UTF-8")),
            "TERM": os.environ.get("TERM", "dumb"),
            "TMPDIR": str(tmp_home),
            "HOME": str(tmp_home),
            "XDG_CONFIG_HOME": str(tmp_home / "config"),
            "XDG_CACHE_HOME": str(tmp_home / "cache"),
            "XDG_DATA_HOME": str(tmp_home / "data"),
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "PAGER": "cat",
            "GIT_PAGER": "cat",
        }
        return env

    def _supervisor_env(self) -> dict[str, str]:
        """Minimal env for sandbox supervisor processes (docker/bwrap clients).

        The sandboxed command receives its own env via wrapper flags, not this map.
        """
        path = os.environ.get("PATH", "/usr/bin:/bin")
        env: dict[str, str] = {
            "PATH": path,
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "LC_ALL": os.environ.get("LC_ALL", os.environ.get("LANG", "C.UTF-8")),
            "HOME": os.environ.get("HOME", "/tmp"),
            "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        }
        # Docker client may need DOCKER_HOST when non-default; do not pass secrets.
        if os.environ.get("DOCKER_HOST"):
            env["DOCKER_HOST"] = os.environ["DOCKER_HOST"]
        return env

    def _terminate_tree(
        self,
        proc: subprocess.Popen,
        *,
        escalate: bool = False,
        plan: SandboxPlan | None = None,
    ) -> None:
        # Tear down sandbox supervisor resources first (e.g. docker container).
        if plan is not None and plan.sandboxed:
            cleanup_sandbox(plan)
        if proc.poll() is not None:
            return
        try:
            if os.name == "posix":
                pgid = os.getpgid(proc.pid)
                if not escalate:
                    os.killpg(pgid, signal.SIGINT)
                    try:
                        proc.wait(timeout=1.0)
                        return
                    except subprocess.TimeoutExpired:
                        pass
                    os.killpg(pgid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=2.0)
                        return
                    except subprocess.TimeoutExpired:
                        pass
                    os.killpg(pgid, signal.SIGKILL)
                else:
                    os.killpg(pgid, signal.SIGKILL)
            else:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except ProcessLookupError:
            pass
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _validation_receipt(
        self,
        prepared: PreparedCommand,
        exit_code: int | None,
        termination: ProcessTermination,
    ) -> ValidationReceipt:
        cat = prepared.classification.category
        cmd = prepared.display_command
        if cat is CommandClass.READ_ONLY_INSPECTION:
            return ValidationReceipt("inspection", "NOT_APPLICABLE", cmd, exit_code)
        if cat is CommandClass.BUILD:
            if termination is ProcessTermination.TIMED_OUT:
                return ValidationReceipt("build", "FAILED", cmd, exit_code)
            if termination is ProcessTermination.CANCELLED:
                return ValidationReceipt("build", "NOT_COMPLETED", cmd, exit_code)
            return ValidationReceipt(
                "build",
                "PASSED" if exit_code == 0 else "FAILED",
                cmd,
                exit_code,
            )
        # VALIDATION
        if termination is ProcessTermination.TIMED_OUT:
            return ValidationReceipt("validation", "FAILED", cmd, exit_code)
        if termination is ProcessTermination.CANCELLED:
            return ValidationReceipt("validation", "NOT_COMPLETED", cmd, exit_code)
        if termination is ProcessTermination.FAILED_TO_START:
            return ValidationReceipt("validation", "NOT_RUN", cmd, exit_code)
        return ValidationReceipt(
            "validation",
            "PASSED" if exit_code == 0 else "FAILED",
            cmd,
            exit_code,
        )

    def _fail_result(
        self,
        prepared: PreparedCommand,
        *,
        status: str,
        error_code: str,
        summary: str,
        termination: ProcessTermination,
        sandbox_exit_status: str | None = None,
        sandbox_failure_reason: str | None = None,
    ) -> CommandResult:
        validation = ValidationReceipt(
            "validation"
            if prepared.classification.category is CommandClass.VALIDATION
            else "inspection"
            if prepared.classification.category is CommandClass.READ_ONLY_INSPECTION
            else "build"
            if prepared.classification.category is CommandClass.BUILD
            else "not_run",
            "NOT_RUN",
            prepared.display_command,
            None,
        )
        plan = prepared.sandbox_plan
        not_sandboxed_codes = {
            "SANDBOX_UNAVAILABLE",
            "SANDBOX_REMOTE_DAEMON_DENIED",
            "STALE_COMMAND",
        }
        result = CommandResult(
            status=status,
            summary=summary,
            argv=prepared.argv,
            cwd=prepared.cwd_relative,
            classification=prepared.classification.category.value,
            exit_code=None,
            duration_seconds=0.0,
            stdout="",
            stderr="",
            stdout_total_bytes=0,
            stderr_total_bytes=0,
            truncated=False,
            termination=termination,
            validation=validation,
            error_code=error_code,
            sandbox_mode=plan.mode,
            sandbox_backend=plan.backend,
            sandboxed=False if error_code in not_sandboxed_codes else plan.sandboxed,
            filesystem_isolation=plan.filesystem_isolation if plan.sandboxed else False,
            network_isolation=plan.network_isolation if plan.sandboxed else False,
            process_isolation=plan.process_isolation if plan.sandboxed else False,
            workspace_access=plan.workspace_access,
            sandbox_exit_status=sandbox_exit_status,
            sandbox_failure_reason=sandbox_failure_reason,
            daemon_trust=plan.daemon_trust,
            daemon_locality=plan.daemon_locality,
            image_reference=plan.image_reference,
            image_id=plan.image_id,
            container_user=plan.container_user,
            rootfs_readonly=plan.rootfs_readonly,
            seccomp=plan.seccomp,
            pids_limit=plan.pids_limit,
            memory_mb=plan.memory_mb,
            cpus=plan.cpus,
            nofile=plan.nofile,
            host_etc_bound=plan.host_etc_bound,
            mount_categories=plan.mount_categories,
        )
        self._last_result = result
        self.ledger.append(
            "command.failed",
            argv=list(prepared.argv),
            error_code=error_code,
            summary=summary,
        )
        return result


def _bound_model_output(stdout: str, stderr: str) -> tuple[str, str]:
    total = len(stdout) + len(stderr)
    if total <= MAX_MODEL_OUTPUT:
        return stdout, stderr
    # Prefer keeping more stdout
    budget = MAX_MODEL_OUTPUT
    if len(stdout) > budget // 2:
        half = budget // 2
        stdout = stdout[: half // 2] + "\n...[truncated]...\n" + stdout[-(half // 2) :]
    budget_left = MAX_MODEL_OUTPUT - len(stdout)
    if len(stderr) > budget_left:
        half = max(budget_left // 2, 1)
        stderr = stderr[:half] + "\n...[truncated]...\n" + stderr[-half:]
    return stdout, stderr
