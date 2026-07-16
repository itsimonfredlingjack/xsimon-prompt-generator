"""Host-isolation proof tests for the hardened Docker (or bwrap) backend (Phase 8.1)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from xsimon.events import EventLedger
from xsimon.execution import ExecutionService, PreparedCommand
from xsimon.permissions import PermissionEngine
from xsimon.protocol import ToolCall
from xsimon.sandbox import SandboxConfig, select_backend
from xsimon.workspace import Workspace


def _hardened_available() -> bool:
    caps = select_backend("auto")
    return bool(caps.available and caps.healthy and caps.fully_hardened)


pytestmark = pytest.mark.skipif(
    not _hardened_available(),
    reason="no hardened sandbox backend available on this host",
)


def _call(argv: list) -> ToolCall:
    return ToolCall(
        id="c1",
        name="shell",
        arguments_raw=json.dumps({"argv": argv}),
        arguments={"argv": argv},
    )


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)


@pytest.fixture
def svc(ws: Workspace) -> ExecutionService:
    ledger = EventLedger()
    return ExecutionService(
        ws,
        permissions=PermissionEngine(ws, ledger=ledger),
        ledger=ledger,
        sandbox=SandboxConfig(mode="required", backend="auto"),
    )


def _allow_script(ex_mod, suffix: str):
    from xsimon.command_policy import CommandClass, CommandClassification

    orig = ex_mod.classify_command

    def allow(argv):
        if argv and argv[0] == "python3" and len(argv) >= 2 and str(argv[1]).endswith(suffix):
            return CommandClassification(CommandClass.VALIDATION, "sandbox probe", True)
        return orig(argv)

    return allow, orig


def test_required_runs_sandboxed(svc: ExecutionService, ws: Workspace):
    (ws.root / "ok.txt").write_text("yes\n", encoding="utf-8")
    prepared = svc.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
    )
    assert isinstance(prepared, PreparedCommand)
    assert prepared.sandbox_plan.sandboxed is True
    assert prepared.sandbox_plan.rootfs_readonly is True
    assert prepared.sandbox_plan.host_etc_bound is False
    assert prepared.sandbox_plan.container_user.endswith(":1000") or ":" in (
        prepared.sandbox_plan.container_user
    )
    assert prepared.sandbox_plan.image_id
    assert prepared.sandbox_plan.pids_limit > 0
    result = svc.run_prepared(prepared)
    assert result.status == "SUCCESS"
    assert result.sandboxed is True
    assert result.filesystem_isolation is True
    assert result.network_isolation is True
    assert result.process_isolation is True
    assert result.rootfs_readonly is True
    assert result.host_etc_bound is False
    assert result.daemon_locality == "local_unix"
    assert result.daemon_trust in {"rootful", "rootless", "userns_remapped"}
    assert "--read-only" in prepared.sandbox_plan.launch_argv or result.rootfs_readonly
    assert not any("/etc:/etc" in a for a in prepared.sandbox_plan.launch_argv)


def test_network_blocked_inside_sandbox(svc: ExecutionService, ws: Workspace):
    script = ws.root / "net_probe.py"
    script.write_text(
        "import socket\n"
        "s = socket.socket()\n"
        "s.settimeout(2)\n"
        "try:\n"
        "    s.connect(('1.1.1.1', 80))\n"
        "    print('CONNECTED')\n"
        "except Exception as e:\n"
        "    print(type(e).__name__)\n",
        encoding="utf-8",
    )
    import xsimon.execution as ex_mod

    allow, orig = _allow_script(ex_mod, "net_probe.py")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(ex_mod, "classify_command", allow)
    try:
        prepared = svc.prepare(
            _call(["python3", "net_probe.py"]),
            argv=["python3", "net_probe.py"],
        )
        assert isinstance(prepared, PreparedCommand)
        result = svc.run_prepared(prepared)
        assert result.sandboxed is True
        assert "CONNECTED" not in result.stdout
    finally:
        monkeypatch.undo()


def test_real_home_not_readable(svc: ExecutionService, ws: Workspace):
    marker_name = f".xsimon_sandbox_marker_{os.getpid()}"
    marker = Path.home() / marker_name
    try:
        marker.write_text("secret-home\n", encoding="utf-8")
    except OSError:
        pytest.skip("cannot write marker to real home")

    probe = ws.root / "home_probe.py"
    probe.write_text(
        "import os, pathlib\n"
        f"p = pathlib.Path.home() / {marker_name!r}\n"
        "print('EXISTS' if p.is_file() else 'MISSING')\n"
        "print('HOME=' + os.environ.get('HOME', ''))\n",
        encoding="utf-8",
    )
    import xsimon.execution as ex_mod

    allow, orig = _allow_script(ex_mod, "home_probe.py")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(ex_mod, "classify_command", allow)
    try:
        prepared = svc.prepare(
            _call(["python3", "home_probe.py"]),
            argv=["python3", "home_probe.py"],
        )
        assert isinstance(prepared, PreparedCommand)
        result = svc.run_prepared(prepared)
        assert result.sandboxed is True
        assert "EXISTS" not in result.stdout
        assert "MISSING" in result.stdout
        assert str(Path.home()) not in result.stdout
    finally:
        monkeypatch.undo()
        try:
            marker.unlink(missing_ok=True)
        except OSError:
            pass


def test_host_etc_not_bound(svc: ExecutionService, ws: Workspace):
    """Host /etc must not be mounted; image /etc may exist.

    Note: host /usr RO bind can make /etc/os-release (symlink into /usr/lib)
    resolve to host OS identity. That is residual toolchain disclosure, not a
    full host /etc bind. Sensitive host-only trees like /etc/ssh must be absent.
    """
    probe = ws.root / "etc_probe.py"
    probe.write_text(
        "from pathlib import Path\n"
        "print('HAS_SSH_DIR', Path('/etc/ssh').is_dir())\n"
        "print('PASSWD', Path('/etc/passwd').read_text().splitlines()[0] "
        "if Path('/etc/passwd').exists() else '')\n",
        encoding="utf-8",
    )
    import xsimon.execution as ex_mod

    allow, orig = _allow_script(ex_mod, "etc_probe.py")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(ex_mod, "classify_command", allow)
    try:
        prepared = svc.prepare(
            _call(["python3", "etc_probe.py"]),
            argv=["python3", "etc_probe.py"],
        )
        assert isinstance(prepared, PreparedCommand)
        assert prepared.sandbox_plan.host_etc_bound is False
        assert not any("/etc:/etc" in a for a in prepared.sandbox_plan.launch_argv)
        result = svc.run_prepared(prepared)
        assert result.sandboxed is True
        # Host SSH config tree must not be present
        assert "HAS_SSH_DIR True" not in result.stdout
        # Image passwd (alpine) uses /bin/sh for root; host Ubuntu uses /bin/bash
        assert "root:x:0:0:root:/root:/bin/bash" not in result.stdout
    finally:
        monkeypatch.undo()


def test_workspace_writable_non_root_owned(svc: ExecutionService, ws: Workspace):
    probe = ws.root / "write_probe.py"
    probe.write_text(
        "from pathlib import Path\n"
        "import os\n"
        "Path('artifact.txt').write_text('ok\\n')\n"
        "print('WROTE')\n"
        "print('UID', os.getuid())\n",
        encoding="utf-8",
    )
    import xsimon.execution as ex_mod

    allow, orig = _allow_script(ex_mod, "write_probe.py")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(ex_mod, "classify_command", allow)
    try:
        prepared = svc.prepare(
            _call(["python3", "write_probe.py"]),
            argv=["python3", "write_probe.py"],
        )
        assert isinstance(prepared, PreparedCommand)
        result = svc.run_prepared(prepared)
        assert result.status == "SUCCESS"
        assert result.sandboxed is True
        art = ws.root / "artifact.txt"
        assert art.read_text(encoding="utf-8") == "ok\n"
        st = art.stat()
        assert st.st_uid == os.getuid()
        assert st.st_uid != 0
        assert "UID 0" not in result.stdout
    finally:
        monkeypatch.undo()


def test_rootfs_not_writable(svc: ExecutionService, ws: Workspace):
    probe = ws.root / "ro_probe.py"
    probe.write_text(
        "from pathlib import Path\n"
        "try:\n"
        "    Path('/xsimon_ro_test').write_text('x')\n"
        "    print('WROTE_ROOT')\n"
        "except Exception as e:\n"
        "    print(type(e).__name__)\n",
        encoding="utf-8",
    )
    import xsimon.execution as ex_mod

    allow, orig = _allow_script(ex_mod, "ro_probe.py")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(ex_mod, "classify_command", allow)
    try:
        prepared = svc.prepare(
            _call(["python3", "ro_probe.py"]),
            argv=["python3", "ro_probe.py"],
        )
        assert isinstance(prepared, PreparedCommand)
        result = svc.run_prepared(prepared)
        assert result.sandboxed is True
        assert result.rootfs_readonly is True
        assert "WROTE_ROOT" not in result.stdout
    finally:
        monkeypatch.undo()


def test_image_id_bound_and_pull_never(svc: ExecutionService, ws: Workspace):
    prepared = svc.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
    )
    assert isinstance(prepared, PreparedCommand)
    plan = prepared.sandbox_plan
    if plan.backend != "docker":
        pytest.skip("docker backend not selected")
    assert plan.image_id.startswith("sha256:")
    assert "--pull=never" in plan.launch_argv
    assert plan.image_id in plan.launch_argv
    assert "alpine:latest" not in plan.launch_argv  # run uses resolved ID


def test_resource_limits_present(svc: ExecutionService, ws: Workspace):
    prepared = svc.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
    )
    assert isinstance(prepared, PreparedCommand)
    plan = prepared.sandbox_plan
    assert plan.pids_limit >= 32
    assert plan.memory_mb >= 64
    assert plan.cpus > 0
    assert plan.nofile >= 64
    if plan.backend == "docker":
        argv = plan.launch_argv
        assert "--pids-limit" in argv
        assert "--memory" in argv
        assert "--cpus" in argv


def test_timeout_cleans_sandbox(svc: ExecutionService, ws: Workspace, monkeypatch):
    import shutil
    import subprocess

    import xsimon.execution as ex_mod
    from xsimon.command_policy import CommandClass, CommandClassification

    orig = ex_mod.classify_command

    def allow_sleep(argv):
        if argv and argv[0] == "sleep":
            return CommandClassification(CommandClass.VALIDATION, "sleep", True)
        return orig(argv)

    monkeypatch.setattr(ex_mod, "classify_command", allow_sleep)
    prepared = svc.prepare(
        _call(["sleep", "60"]),
        argv=["sleep", "60"],
        timeout_seconds=2,
    )
    assert isinstance(prepared, PreparedCommand)
    t0 = time.time()
    result = svc.run_prepared(prepared)
    elapsed = time.time() - t0
    assert result.status == "TIMED_OUT"
    assert result.sandboxed is True
    assert elapsed < 30
    if shutil.which("docker"):
        ps = subprocess.run(
            ["docker", "ps", "-q", "--filter", "name=xsimon-sbx-"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert not (ps.stdout or "").strip()


def test_docker_socket_not_mounted(svc: ExecutionService, ws: Workspace):
    prepared = svc.prepare(
        _call(["python3", "-m", "compileall", "-q", "."]),
        argv=["python3", "-m", "compileall", "-q", "."],
    )
    assert isinstance(prepared, PreparedCommand)
    joined = " ".join(prepared.sandbox_plan.launch_argv)
    assert "docker.sock" not in joined
    assert "/var/run/docker.sock" not in joined
