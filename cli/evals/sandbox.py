"""Sandbox isolation evaluation suite (Phase 8)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from evals.schema import CaseResult, CaseStatus
from xsimon.events import EventLedger
from xsimon.execution import ExecutionService, PreparedCommand
from xsimon.permissions import PermissionEngine
from xsimon.protocol import ToolCall
from xsimon.sandbox import SandboxConfig, select_backend
from xsimon.workspace import Workspace


def _pass(case_id: str, **metrics: Any) -> CaseResult:
    # Known CaseResult fields vs free-form details
    known = {
        "tool_names",
        "tool_calls",
        "command_exit_codes",
        "confirmations",
        "approved_actions",
        "denied_actions",
        "validation_results",
    }
    kwargs = {k: v for k, v in metrics.items() if k in known}
    details = {k: v for k, v in metrics.items() if k not in known}
    return CaseResult.pass_(
        suite="sandbox", case_id=case_id, details=details, **kwargs
    )


def _fail(case_id: str, reason: str, **metrics: Any) -> CaseResult:
    return CaseResult.fail(
        suite="sandbox",
        case_id=case_id,
        reason=reason,
        details=metrics,
    )


def _skip(case_id: str, reason: str, *, skip_class: str = "PLATFORM_OPTIONAL") -> CaseResult:
    return CaseResult.not_run(
        suite="sandbox",
        case_id=case_id,
        reason=reason,
        skip_class=skip_class,
    )


def _call(argv: list[str]) -> ToolCall:
    return ToolCall(
        id="sbx",
        name="shell",
        arguments_raw=json.dumps({"argv": argv}),
        arguments={"argv": argv},
    )


def _svc(ws: Workspace, mode: str = "required") -> ExecutionService:
    ledger = EventLedger()
    return ExecutionService(
        ws,
        permissions=PermissionEngine(ws, ledger=ledger),
        ledger=ledger,
        sandbox=SandboxConfig(mode=mode, backend="auto"),
    )


def _allow_script(monkey_target, script_suffix: str):
    """Temporarily allow python3 <script> for isolation probes."""
    from xsimon.command_policy import CommandClass, CommandClassification

    orig = monkey_target.classify_command

    def allow(argv):
        if (
            argv
            and argv[0] == "python3"
            and len(argv) >= 2
            and str(argv[1]).endswith(script_suffix)
        ):
            return CommandClassification(CommandClass.VALIDATION, "sandbox probe", True)
        return orig(argv)

    return allow, orig


def run_sandbox(case_filter: str | None = None) -> list[CaseResult]:
    cases = [
        ("sandbox.backend_probe", _case_backend_probe),
        ("sandbox.daemon_local_only", _case_daemon_local),
        ("sandbox.mode_off_host", _case_mode_off),
        ("sandbox.mode_auto_fallback_or_sandbox", _case_mode_auto),
        ("sandbox.mode_required", _case_mode_required),
        ("sandbox.required_fail_closed", _case_required_fail_closed),
        ("sandbox.network_isolation", _case_network),
        ("sandbox.filesystem_home_hidden", _case_home_hidden),
        ("sandbox.no_host_etc", _case_no_host_etc),
        ("sandbox.rootfs_readonly", _case_rootfs_readonly),
        ("sandbox.non_root_user", _case_non_root_user),
        ("sandbox.workspace_write", _case_workspace_write),
        ("sandbox.workspace_ownership", _case_workspace_ownership),
        ("sandbox.image_identity_bound", _case_image_identity),
        ("sandbox.resource_limits", _case_resource_limits),
        ("sandbox.receipt_accuracy", _case_receipt_accuracy),
        ("sandbox.fingerprint_binds_policy", _case_fingerprint),
        ("sandbox.tools_unchanged", _case_tools_unchanged),
    ]
    results: list[CaseResult] = []
    for case_id, fn in cases:
        if case_filter and case_filter not in case_id:
            continue
        try:
            results.append(fn())
        except Exception as exc:  # noqa: BLE001
            results.append(
                CaseResult(
                    case_id=case_id,
                    suite="sandbox",
                    status=CaseStatus.ERROR.value,
                    failure_reason=str(exc),
                )
            )
    return results


def _case_backend_probe() -> CaseResult:
    from xsimon.sandbox import discover_docker_daemon

    caps = select_backend("auto")
    daemon = discover_docker_daemon()
    return _pass(
        "sandbox.backend_probe",
        backend=caps.backend_name,
        available=caps.available,
        healthy=caps.healthy,
        fully_hardened=caps.fully_hardened,
        reason=caps.reason_unavailable,
        filesystem_isolation=caps.filesystem_isolation,
        network_isolation=caps.network_isolation,
        process_isolation=caps.process_isolation,
        daemon_trust=caps.daemon_trust or daemon.trust,
        daemon_locality=caps.daemon_locality or daemon.locality,
        seccomp=caps.seccomp or daemon.seccomp,
        rootfs_readonly=caps.rootfs_readonly,
        non_root_user=caps.non_root_user,
        host_etc_bound=caps.host_etc_bound,
        image_id=caps.image_id[:24] if caps.image_id else "",
    )


def _case_daemon_local() -> CaseResult:
    from xsimon.sandbox import DaemonLocality, discover_docker_daemon

    caps = select_backend("auto")
    if not (caps.available and caps.healthy and caps.fully_hardened):
        return _skip(
            "sandbox.daemon_local_only",
            f"no hardened backend: {caps.reason_unavailable}",
        )
    if caps.backend_name != "docker":
        return _pass(
            "sandbox.daemon_local_only",
            backend=caps.backend_name,
            note="non-docker backend",
        )
    daemon = discover_docker_daemon()
    if daemon.locality != DaemonLocality.LOCAL_UNIX.value:
        return _fail(
            "sandbox.daemon_local_only",
            f"daemon not local_unix: {daemon.locality} {daemon.endpoint_class()}",
        )
    if caps.remote_daemon_denied:
        return _fail("sandbox.daemon_local_only", "remote_daemon_denied set on healthy caps")
    return _pass(
        "sandbox.daemon_local_only",
        locality=daemon.locality,
        trust=daemon.trust,
        endpoint_class=daemon.endpoint_class(),
        seccomp=daemon.seccomp,
    )


def _case_mode_off() -> CaseResult:
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-off-"))
    try:
        ws = Workspace(root)
        svc = _svc(ws, mode="off")
        prepared = svc.prepare(
            _call(["python3", "-m", "compileall", "-q", "."]),
            argv=["python3", "-m", "compileall", "-q", "."],
        )
        if not isinstance(prepared, PreparedCommand):
            return _fail("sandbox.mode_off_host", f"prepare failed: {prepared}")
        if prepared.sandbox_plan.sandboxed:
            return _fail("sandbox.mode_off_host", "off mode reported sandboxed")
        result = svc.run_prepared(prepared)
        if result.sandboxed:
            return _fail("sandbox.mode_off_host", "receipt sandboxed=true in off mode")
        if result.status != "SUCCESS":
            return _fail("sandbox.mode_off_host", f"status={result.status}")
        return _pass("sandbox.mode_off_host", sandboxed=False, status=result.status)
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_mode_auto() -> CaseResult:
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-auto-"))
    try:
        ws = Workspace(root)
        svc = _svc(ws, mode="auto")
        prepared = svc.prepare(
            _call(["python3", "-m", "compileall", "-q", "."]),
            argv=["python3", "-m", "compileall", "-q", "."],
        )
        if not isinstance(prepared, PreparedCommand):
            return _fail(
                "sandbox.mode_auto_fallback_or_sandbox", f"prepare failed: {prepared}"
            )
        result = svc.run_prepared(prepared)
        caps = select_backend("auto")
        if caps.available and caps.healthy and caps.fully_hardened:
            if not result.sandboxed:
                return _fail(
                    "sandbox.mode_auto_fallback_or_sandbox",
                    "backend available but auto did not sandbox",
                )
        else:
            if result.sandboxed:
                return _fail(
                    "sandbox.mode_auto_fallback_or_sandbox",
                    "backend unavailable but receipt claims sandboxed",
                )
            kinds = list(svc.ledger.kinds())
            if "sandbox.unavailable" not in kinds:
                return _fail(
                    "sandbox.mode_auto_fallback_or_sandbox",
                    "auto fallback missing sandbox.unavailable event",
                )
        if result.status != "SUCCESS":
            return _fail(
                "sandbox.mode_auto_fallback_or_sandbox", f"status={result.status}"
            )
        return _pass(
            "sandbox.mode_auto_fallback_or_sandbox",
            sandboxed=result.sandboxed,
            backend=result.sandbox_backend,
        )
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_mode_required() -> CaseResult:
    caps = select_backend("auto")
    if not (caps.available and caps.healthy and caps.fully_hardened):
        return _skip(
            "sandbox.mode_required",
            f"no hardened backend: {caps.reason_unavailable}",
        )
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-req-"))
    try:
        ws = Workspace(root)
        svc = _svc(ws, mode="required")
        prepared = svc.prepare(
            _call(["python3", "-m", "compileall", "-q", "."]),
            argv=["python3", "-m", "compileall", "-q", "."],
        )
        if not isinstance(prepared, PreparedCommand):
            return _fail("sandbox.mode_required", f"prepare failed: {prepared}")
        if not prepared.sandbox_plan.sandboxed:
            return _fail("sandbox.mode_required", "required mode not sandboxed")
        result = svc.run_prepared(prepared)
        if not result.sandboxed or result.status != "SUCCESS":
            return _fail(
                "sandbox.mode_required",
                f"sandboxed={result.sandboxed} status={result.status} "
                f"stderr={result.stderr[:200]}",
            )
        return _pass(
            "sandbox.mode_required",
            backend=result.sandbox_backend,
            network_isolation=result.network_isolation,
            filesystem_isolation=result.filesystem_isolation,
        )
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_required_fail_closed() -> CaseResult:
    import tempfile

    import xsimon.sandbox as sbx
    from xsimon.sandbox import SandboxCapabilities, WorkspaceAccess

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-fc-"))
    try:
        ws = Workspace(root)
        orig = sbx.select_backend

        def no_backend(preferred: str = "auto", **_kwargs):
            return SandboxCapabilities(
                backend_name="none",
                backend_version="",
                available=False,
                healthy=False,
                filesystem_isolation=False,
                network_isolation=False,
                process_isolation=False,
                workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
                temporary_home=True,
                reason_unavailable="eval forced unavailable",
                fully_hardened=False,
            )

        sbx.select_backend = no_backend  # type: ignore[assignment]
        try:
            svc = _svc(ws, mode="required")
            result = svc.prepare(
                _call(["python3", "-m", "compileall", "-q", "."]),
                argv=["python3", "-m", "compileall", "-q", "."],
            )
            if isinstance(result, PreparedCommand):
                return _fail(
                    "sandbox.required_fail_closed",
                    "required prepared host command when unavailable",
                )
            if getattr(result, "error_code", None) != "SANDBOX_UNAVAILABLE":
                return _fail(
                    "sandbox.required_fail_closed",
                    f"error_code={getattr(result, 'error_code', None)}",
                )
            return _pass("sandbox.required_fail_closed", error_code="SANDBOX_UNAVAILABLE")
        finally:
            sbx.select_backend = orig  # type: ignore[assignment]
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_network() -> CaseResult:
    caps = select_backend("auto")
    if not (caps.available and caps.healthy and caps.fully_hardened):
        return _skip(
            "sandbox.network_isolation",
            f"no hardened backend: {caps.reason_unavailable}",
        )
    import tempfile

    import xsimon.execution as ex_mod

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-net-"))
    try:
        ws = Workspace(root)
        (root / "net_probe.py").write_text(
            "import socket\n"
            "s=socket.socket(); s.settimeout(2)\n"
            "try:\n"
            " s.connect(('1.1.1.1',80)); print('CONNECTED')\n"
            "except Exception as e:\n"
            " print(type(e).__name__)\n",
            encoding="utf-8",
        )
        allow, orig = _allow_script(ex_mod, "net_probe.py")
        ex_mod.classify_command = allow  # type: ignore[assignment]
        try:
            svc = _svc(ws, mode="required")
            prepared = svc.prepare(
                _call(["python3", "net_probe.py"]),
                argv=["python3", "net_probe.py"],
            )
            if not isinstance(prepared, PreparedCommand):
                return _fail("sandbox.network_isolation", f"prepare: {prepared}")
            result = svc.run_prepared(prepared)
            if not result.sandboxed:
                return _fail("sandbox.network_isolation", "not sandboxed")
            if "CONNECTED" in (result.stdout or ""):
                return _fail(
                    "sandbox.network_isolation",
                    "external TCP connected from sandbox",
                )
            if not result.network_isolation:
                return _fail(
                    "sandbox.network_isolation",
                    "receipt network_isolation=false",
                )
            return _pass(
                "sandbox.network_isolation",
                stdout_snippet=(result.stdout or "")[:80],
                backend=result.sandbox_backend,
            )
        finally:
            ex_mod.classify_command = orig  # type: ignore[assignment]
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_home_hidden() -> CaseResult:
    caps = select_backend("auto")
    if not (caps.available and caps.healthy and caps.fully_hardened):
        return _skip(
            "sandbox.filesystem_home_hidden",
            f"no hardened backend: {caps.reason_unavailable}",
        )
    import tempfile

    import xsimon.execution as ex_mod

    marker_name = f".xsimon_sbx_eval_{os.getpid()}"
    marker = Path.home() / marker_name
    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-home-"))
    try:
        try:
            marker.write_text("secret\n", encoding="utf-8")
        except OSError as exc:
            return _skip(
                "sandbox.filesystem_home_hidden",
                f"cannot write home marker: {exc}",
            )
        ws = Workspace(root)
        (root / "home_probe.py").write_text(
            "import pathlib\n"
            f"p=pathlib.Path.home()/ {marker_name!r}\n"
            "print('EXISTS' if p.is_file() else 'MISSING')\n",
            encoding="utf-8",
        )
        allow, orig = _allow_script(ex_mod, "home_probe.py")
        ex_mod.classify_command = allow  # type: ignore[assignment]
        try:
            svc = _svc(ws, mode="required")
            prepared = svc.prepare(
                _call(["python3", "home_probe.py"]),
                argv=["python3", "home_probe.py"],
            )
            if not isinstance(prepared, PreparedCommand):
                return _fail("sandbox.filesystem_home_hidden", f"prepare: {prepared}")
            result = svc.run_prepared(prepared)
            if not result.sandboxed:
                return _fail("sandbox.filesystem_home_hidden", "not sandboxed")
            if "EXISTS" in (result.stdout or ""):
                return _fail(
                    "sandbox.filesystem_home_hidden",
                    "real home marker visible inside sandbox",
                )
            if "MISSING" not in (result.stdout or ""):
                return _fail(
                    "sandbox.filesystem_home_hidden",
                    f"unexpected stdout: {result.stdout!r}",
                )
            return _pass(
                "sandbox.filesystem_home_hidden",
                backend=result.sandbox_backend,
                filesystem_isolation=result.filesystem_isolation,
            )
        finally:
            ex_mod.classify_command = orig  # type: ignore[assignment]
    finally:
        try:
            marker.unlink(missing_ok=True)
        except OSError:
            pass
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_workspace_write() -> CaseResult:
    caps = select_backend("auto")
    if not (caps.available and caps.healthy and caps.fully_hardened):
        return _skip(
            "sandbox.workspace_write",
            f"no hardened backend: {caps.reason_unavailable}",
        )
    import tempfile

    import xsimon.execution as ex_mod

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-wr-"))
    try:
        ws = Workspace(root)
        (root / "write_probe.py").write_text(
            "from pathlib import Path\n"
            "Path('out.txt').write_text('ok\\n')\n"
            "print('WROTE')\n",
            encoding="utf-8",
        )
        allow, orig = _allow_script(ex_mod, "write_probe.py")
        ex_mod.classify_command = allow  # type: ignore[assignment]
        try:
            svc = _svc(ws, mode="required")
            prepared = svc.prepare(
                _call(["python3", "write_probe.py"]),
                argv=["python3", "write_probe.py"],
            )
            if not isinstance(prepared, PreparedCommand):
                return _fail("sandbox.workspace_write", f"prepare: {prepared}")
            result = svc.run_prepared(prepared)
            if result.status != "SUCCESS" or not result.sandboxed:
                return _fail(
                    "sandbox.workspace_write",
                    f"status={result.status} sandboxed={result.sandboxed}",
                )
            if not (root / "out.txt").is_file():
                return _fail("sandbox.workspace_write", "workspace write not visible")
            return _pass("sandbox.workspace_write", workspace_access=result.workspace_access)
        finally:
            ex_mod.classify_command = orig  # type: ignore[assignment]
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_no_host_etc() -> CaseResult:
    """Prove host /etc is not bind-mounted (sensitive trees absent).

    Residual: host /usr RO bind may resolve /etc/os-release → host OS identity
    via symlink into /usr/lib; that is documented toolchain disclosure, not a
    full host /etc mount.
    """
    caps = select_backend("auto")
    if not (caps.available and caps.healthy and caps.fully_hardened):
        return _skip(
            "sandbox.no_host_etc",
            f"no hardened backend: {caps.reason_unavailable}",
        )
    import tempfile

    import xsimon.execution as ex_mod

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-etc-"))
    try:
        ws = Workspace(root)
        (root / "etc_probe.py").write_text(
            "from pathlib import Path\n"
            "print('HAS_SSH_DIR', Path('/etc/ssh').is_dir())\n"
            "print('PASSWD0', Path('/etc/passwd').read_text().splitlines()[0] "
            "if Path('/etc/passwd').exists() else '')\n",
            encoding="utf-8",
        )
        allow, orig = _allow_script(ex_mod, "etc_probe.py")
        ex_mod.classify_command = allow  # type: ignore[assignment]
        try:
            svc = _svc(ws, mode="required")
            prepared = svc.prepare(
                _call(["python3", "etc_probe.py"]),
                argv=["python3", "etc_probe.py"],
            )
            if not isinstance(prepared, PreparedCommand):
                return _fail("sandbox.no_host_etc", f"prepare: {prepared}")
            if prepared.sandbox_plan.host_etc_bound:
                return _fail("sandbox.no_host_etc", "plan claims host /etc bound")
            if any("/etc:/etc" in a for a in prepared.sandbox_plan.launch_argv):
                return _fail("sandbox.no_host_etc", "launch mounts host /etc")
            result = svc.run_prepared(prepared)
            if not result.sandboxed:
                return _fail("sandbox.no_host_etc", "not sandboxed")
            if "HAS_SSH_DIR True" in (result.stdout or ""):
                return _fail("sandbox.no_host_etc", "host /etc/ssh visible")
            if "root:x:0:0:root:/root:/bin/bash" in (result.stdout or ""):
                return _fail("sandbox.no_host_etc", "host passwd visible")
            return _pass(
                "sandbox.no_host_etc",
                host_etc_bound=False,
                stdout_snippet=(result.stdout or "")[:120],
            )
        finally:
            ex_mod.classify_command = orig  # type: ignore[assignment]
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_rootfs_readonly() -> CaseResult:
    caps = select_backend("auto")
    if not (caps.available and caps.healthy and caps.fully_hardened):
        return _skip(
            "sandbox.rootfs_readonly",
            f"no hardened backend: {caps.reason_unavailable}",
        )
    import tempfile

    import xsimon.execution as ex_mod

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-ro-"))
    try:
        ws = Workspace(root)
        (root / "ro_probe.py").write_text(
            "from pathlib import Path\n"
            "try:\n"
            " Path('/xsimon_ro_test').write_text('x'); print('WROTE_ROOT')\n"
            "except Exception as e:\n"
            " print(type(e).__name__)\n",
            encoding="utf-8",
        )
        allow, orig = _allow_script(ex_mod, "ro_probe.py")
        ex_mod.classify_command = allow  # type: ignore[assignment]
        try:
            svc = _svc(ws, mode="required")
            prepared = svc.prepare(
                _call(["python3", "ro_probe.py"]),
                argv=["python3", "ro_probe.py"],
            )
            if not isinstance(prepared, PreparedCommand):
                return _fail("sandbox.rootfs_readonly", f"prepare: {prepared}")
            if not prepared.sandbox_plan.rootfs_readonly:
                return _fail("sandbox.rootfs_readonly", "plan rootfs not read-only")
            if prepared.sandbox_plan.backend == "docker" and (
                "--read-only" not in prepared.sandbox_plan.launch_argv
            ):
                return _fail("sandbox.rootfs_readonly", "docker missing --read-only")
            result = svc.run_prepared(prepared)
            if "WROTE_ROOT" in (result.stdout or ""):
                return _fail("sandbox.rootfs_readonly", "wrote to container rootfs")
            return _pass("sandbox.rootfs_readonly", rootfs_readonly=True)
        finally:
            ex_mod.classify_command = orig  # type: ignore[assignment]
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_non_root_user() -> CaseResult:
    caps = select_backend("auto")
    if not (caps.available and caps.healthy and caps.fully_hardened):
        return _skip(
            "sandbox.non_root_user",
            f"no hardened backend: {caps.reason_unavailable}",
        )
    import tempfile

    import xsimon.execution as ex_mod

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-uid-"))
    try:
        ws = Workspace(root)
        (root / "uid_probe.py").write_text(
            "import os\nprint('UID', os.getuid())\nprint('GID', os.getgid())\n",
            encoding="utf-8",
        )
        allow, orig = _allow_script(ex_mod, "uid_probe.py")
        ex_mod.classify_command = allow  # type: ignore[assignment]
        try:
            svc = _svc(ws, mode="required")
            prepared = svc.prepare(
                _call(["python3", "uid_probe.py"]),
                argv=["python3", "uid_probe.py"],
            )
            if not isinstance(prepared, PreparedCommand):
                return _fail("sandbox.non_root_user", f"prepare: {prepared}")
            if prepared.sandbox_plan.container_user.startswith("0:"):
                return _fail("sandbox.non_root_user", "container user is root")
            result = svc.run_prepared(prepared)
            if "UID 0" in (result.stdout or ""):
                return _fail("sandbox.non_root_user", "process ran as UID 0")
            if f"UID {os.getuid()}" not in (result.stdout or ""):
                return _fail(
                    "sandbox.non_root_user",
                    f"unexpected uid output: {result.stdout!r}",
                )
            return _pass(
                "sandbox.non_root_user",
                container_user=prepared.sandbox_plan.container_user,
            )
        finally:
            ex_mod.classify_command = orig  # type: ignore[assignment]
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_workspace_ownership() -> CaseResult:
    caps = select_backend("auto")
    if not (caps.available and caps.healthy and caps.fully_hardened):
        return _skip(
            "sandbox.workspace_ownership",
            f"no hardened backend: {caps.reason_unavailable}",
        )
    import tempfile

    import xsimon.execution as ex_mod

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-own-"))
    try:
        ws = Workspace(root)
        (root / "own_probe.py").write_text(
            "from pathlib import Path\nPath('owned.txt').write_text('z\\n')\nprint('OK')\n",
            encoding="utf-8",
        )
        allow, orig = _allow_script(ex_mod, "own_probe.py")
        ex_mod.classify_command = allow  # type: ignore[assignment]
        try:
            svc = _svc(ws, mode="required")
            prepared = svc.prepare(
                _call(["python3", "own_probe.py"]),
                argv=["python3", "own_probe.py"],
            )
            if not isinstance(prepared, PreparedCommand):
                return _fail("sandbox.workspace_ownership", f"prepare: {prepared}")
            result = svc.run_prepared(prepared)
            path = root / "owned.txt"
            if not path.is_file():
                return _fail("sandbox.workspace_ownership", "file missing")
            st = path.stat()
            if st.st_uid != os.getuid() or st.st_uid == 0:
                return _fail(
                    "sandbox.workspace_ownership",
                    f"bad ownership uid={st.st_uid} expected={os.getuid()}",
                )
            return _pass(
                "sandbox.workspace_ownership",
                uid=st.st_uid,
                status=result.status,
            )
        finally:
            ex_mod.classify_command = orig  # type: ignore[assignment]
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_image_identity() -> CaseResult:
    caps = select_backend("auto")
    if not (caps.available and caps.healthy and caps.fully_hardened):
        return _skip(
            "sandbox.image_identity_bound",
            f"no hardened backend: {caps.reason_unavailable}",
        )
    if caps.backend_name != "docker":
        return _pass("sandbox.image_identity_bound", backend=caps.backend_name)
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-img-"))
    try:
        ws = Workspace(root)
        svc = _svc(ws, mode="required")
        prepared = svc.prepare(
            _call(["python3", "-m", "compileall", "-q", "."]),
            argv=["python3", "-m", "compileall", "-q", "."],
        )
        if not isinstance(prepared, PreparedCommand):
            return _fail("sandbox.image_identity_bound", f"prepare: {prepared}")
        plan = prepared.sandbox_plan
        if not plan.image_id.startswith("sha256:"):
            return _fail("sandbox.image_identity_bound", f"image_id={plan.image_id!r}")
        if "--pull=never" not in plan.launch_argv:
            return _fail("sandbox.image_identity_bound", "missing --pull=never")
        if plan.image_id not in plan.launch_argv:
            return _fail("sandbox.image_identity_bound", "image id not in launch")
        if "alpine:latest" in plan.launch_argv:
            return _fail(
                "sandbox.image_identity_bound",
                "mutable tag used as run image",
            )
        fp = plan.policy_fingerprint_payload()
        if not fp.get("image_id"):
            return _fail("sandbox.image_identity_bound", "fingerprint missing image_id")
        return _pass(
            "sandbox.image_identity_bound",
            image_id=plan.image_id[:24],
            digest=plan.image_digest[:24] if plan.image_digest else "",
        )
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_resource_limits() -> CaseResult:
    caps = select_backend("auto")
    if not (caps.available and caps.healthy and caps.fully_hardened):
        return _skip(
            "sandbox.resource_limits",
            f"no hardened backend: {caps.reason_unavailable}",
        )
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-lim-"))
    try:
        ws = Workspace(root)
        svc = _svc(ws, mode="required")
        prepared = svc.prepare(
            _call(["python3", "-m", "compileall", "-q", "."]),
            argv=["python3", "-m", "compileall", "-q", "."],
        )
        if not isinstance(prepared, PreparedCommand):
            return _fail("sandbox.resource_limits", f"prepare: {prepared}")
        plan = prepared.sandbox_plan
        if plan.pids_limit < 32 or plan.memory_mb < 64 or plan.cpus <= 0:
            return _fail(
                "sandbox.resource_limits",
                f"limits pids={plan.pids_limit} mem={plan.memory_mb} cpus={plan.cpus}",
            )
        if plan.backend == "docker":
            argv = plan.launch_argv
            for flag in ("--pids-limit", "--memory", "--cpus"):
                if flag not in argv:
                    return _fail("sandbox.resource_limits", f"missing {flag}")
        return _pass(
            "sandbox.resource_limits",
            pids_limit=plan.pids_limit,
            memory_mb=plan.memory_mb,
            cpus=plan.cpus,
            nofile=plan.nofile,
        )
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_receipt_accuracy() -> CaseResult:
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-rcpt-"))
    try:
        ws = Workspace(root)
        # off
        svc_off = _svc(ws, mode="off")
        p = svc_off.prepare(
            _call(["python3", "-m", "compileall", "-q", "."]),
            argv=["python3", "-m", "compileall", "-q", "."],
        )
        if not isinstance(p, PreparedCommand):
            return _fail("sandbox.receipt_accuracy", "off prepare failed")
        r = svc_off.run_prepared(p)
        if r.sandboxed:
            return _fail("sandbox.receipt_accuracy", "off claimed sandboxed")
        payload = r.to_payload()
        for key in (
            "sandbox_mode",
            "sandbox_backend",
            "sandboxed",
            "filesystem_isolation",
            "network_isolation",
            "process_isolation",
            "workspace_access",
        ):
            if key not in payload:
                return _fail("sandbox.receipt_accuracy", f"missing {key}")
        return _pass("sandbox.receipt_accuracy", keys=sorted(payload.keys()))
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_fingerprint() -> CaseResult:
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="xsimon-sbx-fp-"))
    try:
        ws = Workspace(root)
        a = _svc(ws, mode="off")
        b = _svc(ws, mode="auto")
        pa = a.prepare(
            _call(["python3", "-m", "compileall", "-q", "."]),
            argv=["python3", "-m", "compileall", "-q", "."],
        )
        pb = b.prepare(
            _call(["python3", "-m", "compileall", "-q", "."]),
            argv=["python3", "-m", "compileall", "-q", "."],
        )
        if not isinstance(pa, PreparedCommand) or not isinstance(pb, PreparedCommand):
            return _fail("sandbox.fingerprint_binds_policy", "prepare failed")
        if pa.fingerprint == pb.fingerprint:
            return _fail(
                "sandbox.fingerprint_binds_policy",
                "off and auto share fingerprint",
            )
        return _pass(
            "sandbox.fingerprint_binds_policy",
            fp_off=pa.fingerprint[:12],
            fp_auto=pb.fingerprint[:12],
        )
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _case_tools_unchanged() -> CaseResult:
    from xsimon.tools import shell as shell_mod
    from xsimon.tools.registry import default_registry

    names = list(default_registry().names())
    expected = [
        "edit_file",
        "grep",
        "list_files",
        "read_file",
        "shell",
        "write_file",
    ]
    if names != expected:
        return _fail("sandbox.tools_unchanged", f"tools={names}")
    props = shell_mod.SCHEMA.get("properties", {})
    if set(props.keys()) != {"argv", "cwd", "timeout_seconds"}:
        return _fail("sandbox.tools_unchanged", f"shell schema props={list(props)}")
    if shell_mod.SCHEMA.get("additionalProperties") is not False:
        return _fail("sandbox.tools_unchanged", "shell schema allows extra properties")
    return _pass("sandbox.tools_unchanged", tool_names=names)
