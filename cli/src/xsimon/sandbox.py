"""Optional OS isolation for approved shell commands (Phase 8 / 8.1).

Backends (probed, never installed by xsimon):
  - bwrap (preferred when present)
  - docker with local-daemon-only hardened profile

The model cannot choose sandbox mode. User config/CLI only.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class SandboxMode(StrEnum):
    AUTO = "auto"
    REQUIRED = "required"
    OFF = "off"


class SandboxBackendName(StrEnum):
    AUTO = "auto"
    BWRAP = "bwrap"
    DOCKER = "docker"
    NONE = "none"


class WorkspaceAccess(StrEnum):
    READ_WRITE = "read_write"
    READ_ONLY = "read_only"


class DaemonTrust(StrEnum):
    ROOTLESS = "rootless"
    USERNS_REMAPPED = "userns_remapped"
    ROOTFUL = "rootful"
    UNKNOWN = "unknown"


class DaemonLocality(StrEnum):
    LOCAL_UNIX = "local_unix"
    REMOTE = "remote"
    UNKNOWN = "unknown"


# Default resource bounds for focused validation (user-config may raise within limits).
DEFAULT_IMAGE = "alpine:latest"
DEFAULT_PIDS_LIMIT = 256
DEFAULT_MEMORY_MB = 2048
DEFAULT_CPUS = 2.0
DEFAULT_NOFILE = 1024
MAX_PIDS_LIMIT = 4096
MAX_MEMORY_MB = 16384
MAX_CPUS = 16.0
MAX_NOFILE = 65536


@dataclass(frozen=True, slots=True)
class DockerDaemonInfo:
    """Safe Docker daemon facts (no credentials)."""

    client_version: str
    server_version: str
    context_name: str
    endpoint: str  # e.g. unix:///var/run/docker.sock
    locality: str
    trust: str
    seccomp: str  # builtin | unknown | unconfined | unavailable
    apparmor: bool
    selinux: bool
    cgroup_version: str
    os_type: str
    rootless: bool
    userns_remap: bool
    reason_denied: str = ""

    def identity(self) -> str:
        """Stable identity for fingerprint binding (no secrets)."""
        return (
            f"{self.context_name}|{self.locality}|{self.trust}|"
            f"{self.endpoint_class()}|srv={self.server_version}"
        )

    def endpoint_class(self) -> str:
        ep = self.endpoint.lower()
        if ep.startswith("unix://"):
            return "unix"
        if ep.startswith("tcp://"):
            return "tcp"
        if ep.startswith("ssh://"):
            return "ssh"
        if ep.startswith("npipe:"):
            return "npipe"
        return "other"

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "client_version": self.client_version,
            "server_version": self.server_version,
            "context_name": self.context_name,
            "endpoint_class": self.endpoint_class(),
            "locality": self.locality,
            "trust": self.trust,
            "seccomp": self.seccomp,
            "apparmor": self.apparmor,
            "selinux": self.selinux,
            "cgroup_version": self.cgroup_version,
            "os_type": self.os_type,
            "rootless": self.rootless,
            "userns_remap": self.userns_remap,
            "reason_denied": self.reason_denied,
            # endpoint path is local-only classification aid; omit absolute if remote
            "endpoint": (
                self.endpoint
                if self.locality == DaemonLocality.LOCAL_UNIX.value
                else self.endpoint_class()
            ),
        }


@dataclass(frozen=True, slots=True)
class DockerImageInfo:
    reference: str
    image_id: str
    digest: str
    architecture: str
    created: str = ""

    def identity(self) -> str:
        dig = self.digest or self.image_id
        return f"{self.reference}|{self.image_id}|{dig}|{self.architecture}"

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "reference": self.reference,
            "image_id": self.image_id,
            "digest": self.digest,
            "architecture": self.architecture,
        }


@dataclass(frozen=True, slots=True)
class SandboxCapabilities:
    backend_name: str
    backend_version: str
    available: bool
    healthy: bool
    filesystem_isolation: bool
    network_isolation: bool
    process_isolation: bool
    workspace_write_mode: str
    temporary_home: bool
    reason_unavailable: str = ""
    fully_hardened: bool = False
    # Phase 8.1 daemon / profile metadata
    daemon_trust: str = DaemonTrust.UNKNOWN.value
    daemon_locality: str = DaemonLocality.UNKNOWN.value
    daemon_identity: str = ""
    seccomp: str = "unknown"
    apparmor: bool = False
    rootfs_readonly: bool = False
    non_root_user: bool = False
    image_reference: str = ""
    image_id: str = ""
    image_digest: str = ""
    pids_limit: int = 0
    memory_mb: int = 0
    cpus: float = 0.0
    nofile: int = 0
    host_etc_bound: bool = False
    remote_daemon_denied: bool = False

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "backend_name": self.backend_name,
            "backend_version": self.backend_version,
            "available": self.available,
            "healthy": self.healthy,
            "filesystem_isolation": self.filesystem_isolation,
            "network_isolation": self.network_isolation,
            "process_isolation": self.process_isolation,
            "workspace_write_mode": self.workspace_write_mode,
            "temporary_home": self.temporary_home,
            "reason_unavailable": self.reason_unavailable,
            "fully_hardened": self.fully_hardened,
            "daemon_trust": self.daemon_trust,
            "daemon_locality": self.daemon_locality,
            "daemon_identity": self.daemon_identity,
            "seccomp": self.seccomp,
            "apparmor": self.apparmor,
            "rootfs_readonly": self.rootfs_readonly,
            "non_root_user": self.non_root_user,
            "image_reference": self.image_reference,
            "image_id": (self.image_id[:19] + "…") if len(self.image_id) > 20 else self.image_id,
            "image_digest": (
                (self.image_digest[:19] + "…")
                if len(self.image_digest) > 20
                else self.image_digest
            ),
            "pids_limit": self.pids_limit,
            "memory_mb": self.memory_mb,
            "cpus": self.cpus,
            "nofile": self.nofile,
            "host_etc_bound": self.host_etc_bound,
            "remote_daemon_denied": self.remote_daemon_denied,
        }


@dataclass(frozen=True, slots=True)
class SandboxPlan:
    """Immutable launch plan; policy fields bind into prepared-command fingerprint.

    ``launch_argv`` is host-side only and rebuilt at execution with a fresh private HOME.
    """

    mode: str
    backend: str
    sandboxed: bool
    filesystem_isolation: bool
    network_isolation: bool
    process_isolation: bool
    workspace_access: str
    backend_identity: str
    launch_argv: tuple[str, ...]
    policy_summary: dict[str, str] = field(default_factory=dict)
    cleanup_kind: str = ""
    cleanup_id: str = ""
    # Phase 8.1 profile (safe for receipts / fingerprint)
    daemon_trust: str = ""
    daemon_locality: str = ""
    daemon_identity: str = ""
    image_reference: str = ""
    image_id: str = ""
    image_digest: str = ""
    container_user: str = ""
    rootfs_readonly: bool = False
    seccomp: str = ""
    apparmor: bool = False
    network_mode: str = "host"
    cap_drop: str = ""
    security_opts: tuple[str, ...] = ()
    mount_categories: tuple[str, ...] = ()
    pids_limit: int = 0
    memory_mb: int = 0
    cpus: float = 0.0
    nofile: int = 0
    host_etc_bound: bool = False

    def policy_fingerprint_payload(self) -> dict[str, Any]:
        """Stable policy fields bound into command fingerprints."""
        return {
            "sandbox_mode": self.mode,
            "sandbox_backend": self.backend,
            "sandboxed": self.sandboxed,
            "backend_identity": self.backend_identity,
            "filesystem_isolation": self.filesystem_isolation,
            "network_isolation": self.network_isolation,
            "process_isolation": self.process_isolation,
            "workspace_access": self.workspace_access,
            "daemon_identity": self.daemon_identity,
            "daemon_trust": self.daemon_trust,
            "image_id": self.image_id,
            "image_digest": self.image_digest,
            "image_reference": self.image_reference,
            "container_user": self.container_user,
            "rootfs_readonly": self.rootfs_readonly,
            "network_mode": self.network_mode,
            "cap_drop": self.cap_drop,
            "security_opts": list(self.security_opts),
            "mount_categories": list(self.mount_categories),
            "seccomp": self.seccomp,
            "pids_limit": self.pids_limit,
            "memory_mb": self.memory_mb,
            "cpus": self.cpus,
            "nofile": self.nofile,
            "host_etc_bound": self.host_etc_bound,
        }

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "backend": self.backend,
            "sandboxed": self.sandboxed,
            "filesystem_isolation": self.filesystem_isolation,
            "network_isolation": self.network_isolation,
            "process_isolation": self.process_isolation,
            "workspace_access": self.workspace_access,
            "backend_identity": self.backend_identity,
            "policy_summary": dict(self.policy_summary),
            "daemon_trust": self.daemon_trust,
            "daemon_locality": self.daemon_locality,
            "image_reference": self.image_reference,
            "image_id": (self.image_id[:19] + "…") if len(self.image_id) > 20 else self.image_id,
            "container_user": self.container_user,
            "rootfs_readonly": self.rootfs_readonly,
            "network_mode": self.network_mode,
            "seccomp": self.seccomp,
            "mount_categories": list(self.mount_categories),
            "pids_limit": self.pids_limit,
            "memory_mb": self.memory_mb,
            "cpus": self.cpus,
            "nofile": self.nofile,
            "host_etc_bound": self.host_etc_bound,
        }

    def receipt_fields(self) -> dict[str, Any]:
        return {
            "sandbox_mode": self.mode,
            "sandbox_backend": self.backend,
            "sandboxed": self.sandboxed,
            "filesystem_isolation": self.filesystem_isolation,
            "network_isolation": self.network_isolation,
            "process_isolation": self.process_isolation,
            "workspace_access": self.workspace_access,
            "daemon_trust": self.daemon_trust,
            "daemon_locality": self.daemon_locality,
            "image_reference": self.image_reference,
            "image_id": self.image_id,
            "image_digest": self.image_digest,
            "container_user": self.container_user,
            "rootfs_readonly": self.rootfs_readonly,
            "seccomp": self.seccomp,
            "apparmor": self.apparmor,
            "network_mode": self.network_mode,
            "mount_categories": list(self.mount_categories),
            "pids_limit": self.pids_limit,
            "memory_mb": self.memory_mb,
            "cpus": self.cpus,
            "nofile": self.nofile,
            "host_etc_bound": self.host_etc_bound,
        }

    def preview_lines(self) -> list[str]:
        if not self.sandboxed:
            if self.mode == SandboxMode.OFF.value:
                return [
                    f"Sandbox: {self.mode} · host",
                    "Workspace: host process (policy classification only)",
                    "Network: host network available to child",
                ]
            return [
                f"Sandbox: {self.mode} · host fallback",
                "Workspace: host process (policy classification only)",
                "Network: host network available to child",
                "Home: isolated temp (policy only; not kernel sandbox)",
            ]
        if len(self.image_id) > 20:
            img = self.image_id[:19] + "…"
        else:
            img = self.image_id or self.image_reference
        return [
            f"Sandbox: {self.mode} · {self.backend}",
            f"Daemon:  {self.daemon_trust or 'unknown'} · {self.daemon_locality or 'unknown'}",
            f"Image:   {self.image_reference} ({img})",
            f"User:    {self.container_user or 'n/a'} (non-root)",
            f"Rootfs:  {'read-only' if self.rootfs_readonly else 'writable'}",
            f"Workspace: {self.workspace_access.replace('_', '/')}",
            f"Network: {'isolated' if self.network_isolation else 'not isolated'}",
            f"Seccomp: {self.seccomp or 'unknown'}",
            (
                f"Limits:  pids={self.pids_limit} mem={self.memory_mb}MiB "
                f"cpus={self.cpus} nofile={self.nofile}"
            ),
            "Home: private",
            (
                f"Mounts:  {', '.join(self.mount_categories)}"
                if self.mount_categories
                else "Mounts:  n/a"
            ),
        ]

    def policy_matches(self, other: SandboxPlan) -> bool:
        return self.policy_fingerprint_payload() == other.policy_fingerprint_payload()


@dataclass
class SandboxConfig:
    mode: str = SandboxMode.AUTO.value
    backend: str = SandboxBackendName.AUTO.value
    workspace_access: str = WorkspaceAccess.READ_WRITE.value
    image: str = DEFAULT_IMAGE
    pids_limit: int = DEFAULT_PIDS_LIMIT
    memory_mb: int = DEFAULT_MEMORY_MB
    cpus: float = DEFAULT_CPUS
    nofile: int = DEFAULT_NOFILE


def _which(name: str) -> str | None:
    return shutil.which(name)


def _run_json(argv: list[str], *, timeout: float = 15.0) -> Any | None:
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception:  # noqa: BLE001
        return None
    if proc.returncode != 0:
        return None
    text = (proc.stdout or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _is_local_unix_endpoint(endpoint: str) -> bool:
    """Allow only demonstrably local Unix-domain Docker endpoints."""
    ep = (endpoint or "").strip()
    if not ep.startswith("unix://"):
        return False
    path = ep[len("unix://") :]
    if not path.startswith("/"):
        return False
    # Common local sockets
    if path in {"/var/run/docker.sock", "/run/docker.sock"}:
        return True
    # Rootless user socket: /run/user/<uid>/docker.sock
    if re.fullmatch(r"/run/user/\d+/docker\.sock", path):
        return True
    if re.fullmatch(r"/var/run/user/\d+/docker\.sock", path):
        return True
    # Reject relative / non-absolute edge cases already handled
    # Other unix paths under /run or /var/run may be local — require sock name docker.sock
    if path.endswith("/docker.sock") and (
        path.startswith("/run/") or path.startswith("/var/run/")
    ):
        return True
    return False


def discover_docker_daemon(docker_bin: str | None = None) -> DockerDaemonInfo:
    """Inspect active Docker context/daemon. Never follows remote contexts for hardening."""
    docker = docker_bin or _which("docker") or "docker"
    client_version = ""
    server_version = ""
    context_name = "default"
    endpoint = ""
    locality = DaemonLocality.UNKNOWN.value
    trust = DaemonTrust.UNKNOWN.value
    seccomp = "unknown"
    apparmor = False
    selinux = False
    cgroup_version = ""
    os_type = ""
    rootless = False
    userns_remap = False
    reason_denied = ""

    try:
        ver = subprocess.run(
            [docker, "version", "--format", "{{json .}}"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if ver.returncode == 0 and ver.stdout.strip():
            vj = json.loads(ver.stdout)
            client_version = str((vj.get("Client") or {}).get("Version") or "")
            server_version = str((vj.get("Server") or {}).get("Version") or "")
            context_name = str((vj.get("Client") or {}).get("Context") or context_name)
    except Exception:  # noqa: BLE001
        pass

    # Context endpoint
    try:
        ctx_show = subprocess.run(
            [docker, "context", "show"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if ctx_show.returncode == 0 and ctx_show.stdout.strip():
            context_name = ctx_show.stdout.strip()
        ctx = _run_json([docker, "context", "inspect", context_name], timeout=8)
        if isinstance(ctx, list) and ctx:
            endpoints = (ctx[0].get("Endpoints") or {}).get("docker") or {}
            endpoint = str(endpoints.get("Host") or "")
        elif isinstance(ctx, dict):
            endpoints = (ctx.get("Endpoints") or {}).get("docker") or {}
            endpoint = str(endpoints.get("Host") or "")
    except Exception:  # noqa: BLE001
        pass

    # Fallback: DOCKER_HOST only for classification (must still be local unix)
    if not endpoint and os.environ.get("DOCKER_HOST"):
        endpoint = os.environ["DOCKER_HOST"].strip()

    if not endpoint:
        # Engine default
        for candidate in (
            f"unix:///run/user/{os.getuid()}/docker.sock",
            "unix:///var/run/docker.sock",
            "unix:///run/docker.sock",
        ):
            path = candidate[len("unix://") :]
            if Path(path).exists():
                endpoint = candidate
                break

    if _is_local_unix_endpoint(endpoint):
        locality = DaemonLocality.LOCAL_UNIX.value
    elif endpoint.lower().startswith(("tcp://", "ssh://", "npipe:")):
        locality = DaemonLocality.REMOTE.value
        reason_denied = f"remote Docker endpoint denied ({endpoint.split('://', 1)[0]})"
    elif endpoint:
        locality = DaemonLocality.REMOTE.value
        reason_denied = "Docker endpoint locality cannot be established as local unix"
    else:
        reason_denied = "Docker endpoint not found"

    # info for trust / LSM
    try:
        info = _run_json([docker, "info", "--format", "{{json .}}"], timeout=12)
        if isinstance(info, dict):
            security = info.get("SecurityOptions") or []
            sec_joined = " ".join(str(s) for s in security).lower()
            rootless = any("rootless" in str(s).lower() for s in security) or bool(
                info.get("Rootless")
            )
            # userns remap
            userns_remap = bool(info.get("SecurityOptions") and any(
                "userns" in str(s).lower() or "name=userns" in str(s).lower()
                for s in security
            ))
            if not userns_remap:
                # Alternative field
                userns_remap = bool(info.get("ID") and info.get("Username"))
            # SecurityOptions examples: name=apparmor, name=seccomp,profile=builtin
            apparmor = any("apparmor" in str(s).lower() for s in security)
            selinux = any("selinux" in str(s).lower() for s in security)
            if "seccomp=unconfined" in sec_joined or "profile=unconfined" in sec_joined:
                seccomp = "unconfined"
            elif "seccomp" in sec_joined:
                if "profile=builtin" in sec_joined or "profile=default" in sec_joined:
                    seccomp = "builtin"
                else:
                    seccomp = "enabled"
            else:
                seccomp = "unknown"
            cgroup_version = str(info.get("CgroupVersion") or "")
            os_type = str(info.get("OperatingSystem") or info.get("OSType") or "")
            if not server_version:
                server_version = str(info.get("ServerVersion") or "")
            if rootless:
                trust = DaemonTrust.ROOTLESS.value
            elif userns_remap:
                trust = DaemonTrust.USERNS_REMAPPED.value
            else:
                # Rootful when Docker Root Dir is system path and socket is root-owned
                trust = DaemonTrust.ROOTFUL.value
    except Exception:  # noqa: BLE001
        pass

    if locality != DaemonLocality.LOCAL_UNIX.value and not reason_denied:
        reason_denied = "non-local Docker daemon"

    return DockerDaemonInfo(
        client_version=client_version,
        server_version=server_version,
        context_name=context_name,
        endpoint=endpoint,
        locality=locality,
        trust=trust,
        seccomp=seccomp,
        apparmor=apparmor,
        selinux=selinux,
        cgroup_version=cgroup_version,
        os_type=os_type,
        rootless=rootless,
        userns_remap=userns_remap,
        reason_denied=reason_denied,
    )


def resolve_docker_image(
    reference: str,
    *,
    docker_bin: str | None = None,
) -> DockerImageInfo | None:
    """Resolve a local image only (never pull)."""
    docker = docker_bin or _which("docker") or "docker"
    ref = (reference or DEFAULT_IMAGE).strip()
    try:
        proc = subprocess.run(
            [
                docker,
                "image",
                "inspect",
                ref,
                "--format",
                "{{json .}}",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except Exception:  # noqa: BLE001
        return None
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return None
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    if isinstance(data, list):
        data = data[0] if data else {}
    image_id = str(data.get("Id") or "")
    digests = data.get("RepoDigests") or []
    digest = ""
    if digests:
        # prefer sha256 digest form repo@sha256:...
        digest = str(digests[0])
        if "@" in digest:
            digest = digest.split("@", 1)[1]
    arch = str(data.get("Architecture") or "")
    created = str(data.get("Created") or "")
    if not image_id:
        return None
    return DockerImageInfo(
        reference=ref,
        image_id=image_id,
        digest=digest,
        architecture=arch,
        created=created,
    )


def probe_bwrap() -> SandboxCapabilities:
    path = _which("bwrap")
    if not path:
        return SandboxCapabilities(
            backend_name="bwrap",
            backend_version="",
            available=False,
            healthy=False,
            filesystem_isolation=False,
            network_isolation=False,
            process_isolation=False,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable="bwrap not found on PATH",
            fully_hardened=False,
        )
    try:
        proc = subprocess.run(
            [path, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        ver = (proc.stdout or proc.stderr or "").strip().splitlines()[:1]
        version = ver[0] if ver else "bwrap"
        smoke_args = [
            path,
            "--ro-bind",
            "/usr",
            "/usr",
            "--ro-bind",
            "/bin",
            "/bin",
            "--ro-bind",
            "/lib",
            "/lib",
        ]
        if Path("/lib64").exists():
            smoke_args.extend(["--ro-bind", "/lib64", "/lib64"])
        smoke_args.extend(
            [
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--unshare-net",
                "--unshare-pid",
                "--die-with-parent",
                "--",
                "/bin/true",
            ]
        )
        smoke = subprocess.run(smoke_args, capture_output=True, timeout=10, check=False)
        healthy = smoke.returncode == 0
        return SandboxCapabilities(
            backend_name="bwrap",
            backend_version=version,
            available=True,
            healthy=healthy,
            filesystem_isolation=True,
            network_isolation=True,
            process_isolation=True,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable="" if healthy else f"bwrap smoke failed rc={smoke.returncode}",
            fully_hardened=healthy,
            rootfs_readonly=True,
            non_root_user=True,
            seccomp="n/a",
        )
    except Exception as exc:  # noqa: BLE001
        return SandboxCapabilities(
            backend_name="bwrap",
            backend_version="",
            available=False,
            healthy=False,
            filesystem_isolation=False,
            network_isolation=False,
            process_isolation=False,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable=str(exc),
            fully_hardened=False,
        )


def probe_docker(
    *,
    image_ref: str = DEFAULT_IMAGE,
    pids_limit: int = DEFAULT_PIDS_LIMIT,
    memory_mb: int = DEFAULT_MEMORY_MB,
    cpus: float = DEFAULT_CPUS,
    nofile: int = DEFAULT_NOFILE,
) -> SandboxCapabilities:
    path = _which("docker")
    if not path:
        return SandboxCapabilities(
            backend_name="docker",
            backend_version="",
            available=False,
            healthy=False,
            filesystem_isolation=False,
            network_isolation=False,
            process_isolation=False,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable="docker not found on PATH",
            fully_hardened=False,
        )

    daemon = discover_docker_daemon(path)
    if daemon.locality != DaemonLocality.LOCAL_UNIX.value:
        return SandboxCapabilities(
            backend_name="docker",
            backend_version=daemon.client_version or daemon.server_version,
            available=False,
            healthy=False,
            filesystem_isolation=False,
            network_isolation=False,
            process_isolation=False,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable=daemon.reason_denied or "remote Docker daemon denied",
            fully_hardened=False,
            daemon_trust=daemon.trust,
            daemon_locality=daemon.locality,
            daemon_identity=daemon.identity(),
            remote_daemon_denied=True,
            seccomp=daemon.seccomp,
            apparmor=daemon.apparmor,
        )

    if daemon.seccomp == "unconfined":
        return SandboxCapabilities(
            backend_name="docker",
            backend_version=daemon.server_version or daemon.client_version,
            available=False,
            healthy=False,
            filesystem_isolation=False,
            network_isolation=False,
            process_isolation=False,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable="Docker seccomp is unconfined",
            fully_hardened=False,
            daemon_trust=daemon.trust,
            daemon_locality=daemon.locality,
            daemon_identity=daemon.identity(),
            seccomp=daemon.seccomp,
            apparmor=daemon.apparmor,
        )

    image = resolve_docker_image(image_ref, docker_bin=path)
    if image is None:
        return SandboxCapabilities(
            backend_name="docker",
            backend_version=daemon.server_version or daemon.client_version,
            available=False,
            healthy=False,
            filesystem_isolation=False,
            network_isolation=False,
            process_isolation=False,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable=(
                f"local image {image_ref!r} not found (will not pull)"
            ),
            fully_hardened=False,
            daemon_trust=daemon.trust,
            daemon_locality=daemon.locality,
            daemon_identity=daemon.identity(),
            seccomp=daemon.seccomp,
            apparmor=daemon.apparmor,
            image_reference=image_ref,
        )

    uid = os.getuid()
    gid = os.getgid()
    # Hardened smoke: local image by ID, non-root, read-only rootfs, network none,
    # resource limits, no host /etc, pull never.
    smoke_cmd = [
        path,
        "run",
        "--rm",
        "--pull=never",
        "--network=none",
        "--user",
        f"{uid}:{gid}",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=16m",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        str(max(32, min(pids_limit, MAX_PIDS_LIMIT))),
        "--memory",
        f"{max(64, min(memory_mb, MAX_MEMORY_MB))}m",
        "--cpus",
        str(max(0.1, min(cpus, MAX_CPUS))),
        "--ulimit",
        f"nofile={max(64, min(nofile, MAX_NOFILE))}:{max(64, min(nofile, MAX_NOFILE))}",
        image.image_id,
        "/bin/sh",
        "-c",
        "test $(id -u) -ne 0 && test ! -w / && true",
    ]
    try:
        smoke = subprocess.run(
            smoke_cmd,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        return SandboxCapabilities(
            backend_name="docker",
            backend_version=daemon.server_version or daemon.client_version,
            available=False,
            healthy=False,
            filesystem_isolation=False,
            network_isolation=False,
            process_isolation=False,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable=f"docker smoke failed: {exc}",
            fully_hardened=False,
            daemon_trust=daemon.trust,
            daemon_locality=daemon.locality,
            daemon_identity=daemon.identity(),
            seccomp=daemon.seccomp,
            apparmor=daemon.apparmor,
            image_reference=image.reference,
            image_id=image.image_id,
            image_digest=image.digest,
        )

    healthy = smoke.returncode == 0
    reason = ""
    if not healthy:
        err = (smoke.stderr or smoke.stdout or "").strip()[:200]
        reason = f"docker hardened smoke failed rc={smoke.returncode}: {err}"

    return SandboxCapabilities(
        backend_name="docker",
        backend_version=daemon.server_version or daemon.client_version,
        available=True,
        healthy=healthy,
        filesystem_isolation=True,
        network_isolation=True,
        process_isolation=True,
        workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
        temporary_home=True,
        reason_unavailable=reason,
        fully_hardened=healthy,
        daemon_trust=daemon.trust,
        daemon_locality=daemon.locality,
        daemon_identity=daemon.identity(),
        seccomp=daemon.seccomp,
        apparmor=daemon.apparmor,
        rootfs_readonly=True,
        non_root_user=True,
        image_reference=image.reference,
        image_id=image.image_id,
        image_digest=image.digest,
        pids_limit=pids_limit,
        memory_mb=memory_mb,
        cpus=cpus,
        nofile=nofile,
        host_etc_bound=False,
    )


_PROBE_CACHE: dict[str, tuple[float, SandboxCapabilities]] = {}
_PROBE_TTL = 30.0
_DAEMON_CACHE: tuple[float, DockerDaemonInfo] | None = None


def probe_backend(
    name: str,
    *,
    force: bool = False,
    image_ref: str = DEFAULT_IMAGE,
    pids_limit: int = DEFAULT_PIDS_LIMIT,
    memory_mb: int = DEFAULT_MEMORY_MB,
    cpus: float = DEFAULT_CPUS,
    nofile: int = DEFAULT_NOFILE,
) -> SandboxCapabilities:
    now = time.time()
    cache_key = f"{name}|{image_ref}|{pids_limit}|{memory_mb}|{cpus}|{nofile}"
    if not force and cache_key in _PROBE_CACHE:
        ts, cap = _PROBE_CACHE[cache_key]
        if now - ts < _PROBE_TTL:
            return cap
    if name == "bwrap":
        cap = probe_bwrap()
    elif name == "docker":
        cap = probe_docker(
            image_ref=image_ref,
            pids_limit=pids_limit,
            memory_mb=memory_mb,
            cpus=cpus,
            nofile=nofile,
        )
    else:
        cap = SandboxCapabilities(
            backend_name=name,
            backend_version="",
            available=False,
            healthy=False,
            filesystem_isolation=False,
            network_isolation=False,
            process_isolation=False,
            workspace_write_mode=WorkspaceAccess.READ_WRITE.value,
            temporary_home=True,
            reason_unavailable=f"unknown backend {name}",
            fully_hardened=False,
        )
    _PROBE_CACHE[cache_key] = (now, cap)
    return cap


def select_backend(
    preferred: str = "auto",
    *,
    image_ref: str = DEFAULT_IMAGE,
    pids_limit: int = DEFAULT_PIDS_LIMIT,
    memory_mb: int = DEFAULT_MEMORY_MB,
    cpus: float = DEFAULT_CPUS,
    nofile: int = DEFAULT_NOFILE,
) -> SandboxCapabilities:
    """Pick the best fully-hardened backend."""
    order: list[str]
    if preferred and preferred not in {"auto", "none"}:
        order = [preferred]
    else:
        order = ["bwrap", "docker"]
    best_unavailable: SandboxCapabilities | None = None
    for name in order:
        cap = probe_backend(
            name,
            image_ref=image_ref,
            pids_limit=pids_limit,
            memory_mb=memory_mb,
            cpus=cpus,
            nofile=nofile,
        )
        if cap.available and cap.healthy and cap.fully_hardened:
            return cap
        if best_unavailable is None or (cap.available and not best_unavailable.available):
            best_unavailable = cap
    if best_unavailable is not None:
        return best_unavailable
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
        reason_unavailable="no hardened sandbox backend available",
        fully_hardened=False,
    )


def _host_toolchain_ro_binds() -> list[str]:
    """Host paths required to execute host toolchains (read-only).

    Deliberately excludes /etc (host identity/credentials), /home, /root, /run,
    /var/run, Docker sockets, and session stores.
    """
    candidates = [
        "/usr",
        "/bin",
        "/sbin",
        "/lib",
        "/lib64",
        "/lib32",
    ]
    return [p for p in candidates if Path(p).exists()]


def _path_covered(path: str, roots: list[str]) -> bool:
    try:
        p = str(Path(path).resolve())
    except OSError:
        p = path
    for root in roots:
        try:
            r = str(Path(root).resolve())
        except OSError:
            r = root
        if p == r or p.startswith(r + os.sep):
            return True
    return False


def _extra_ro_binds_for_executable(
    exe: str, *, workspace_root: Path
) -> list[str]:
    """Bind minimal host paths for executables outside system/workspace trees."""
    try:
        real = Path(exe).resolve()
    except OSError:
        return []
    if not real.exists():
        return []
    system = _host_toolchain_ro_binds()
    ws = str(workspace_root.resolve())
    if _path_covered(str(real), system) or _path_covered(str(real), [ws]):
        return []
    for parent in [real.parent, *real.parents]:
        if (parent / "pyvenv.cfg").is_file():
            if not _path_covered(str(parent), system + [ws]):
                return [str(parent)]
            return []
    parent = str(real.parent)
    if not _path_covered(parent, system + [ws]):
        return [parent]
    return []


def plan_host(
    *,
    mode: str,
    argv_exec: list[str],
    reason: str = "sandbox off or unavailable",
) -> SandboxPlan:
    return SandboxPlan(
        mode=mode,
        backend="host",
        sandboxed=False,
        filesystem_isolation=False,
        network_isolation=False,
        process_isolation=False,
        workspace_access=WorkspaceAccess.READ_WRITE.value,
        backend_identity=f"host:{reason}",
        launch_argv=tuple(argv_exec),
        policy_summary={
            "sandbox": "off",
            "network": "host",
            "filesystem": "host",
        },
        network_mode="host",
        rootfs_readonly=False,
    )


def plan_bwrap(
    *,
    mode: str,
    argv_exec: list[str],
    workspace_root: Path,
    cwd: Path,
    tmp_home: Path,
    workspace_access: str,
    caps: SandboxCapabilities,
) -> SandboxPlan:
    bwrap = _which("bwrap") or "bwrap"
    launch: list[str] = [bwrap]
    categories: list[str] = []
    for p in _host_toolchain_ro_binds():
        launch.extend(["--ro-bind", p, p])
        categories.append(f"toolchain_ro:{Path(p).name}")
    if argv_exec:
        for extra in _extra_ro_binds_for_executable(
            argv_exec[0], workspace_root=workspace_root
        ):
            launch.extend(["--ro-bind", extra, extra])
            categories.append("extra_toolchain_ro")
    ws = str(workspace_root.resolve())
    if workspace_access == WorkspaceAccess.READ_ONLY.value:
        launch.extend(["--ro-bind", ws, ws])
        categories.append("workspace_ro")
    else:
        launch.extend(["--bind", ws, ws])
        categories.append("workspace_rw")
    launch.extend(["--bind", str(tmp_home.resolve()), str(tmp_home.resolve())])
    categories.append("private_home")
    launch.extend(["--tmpfs", "/tmp"])
    categories.append("tmpfs_tmp")
    real_home = str(Path.home().resolve())
    if real_home != ws and not ws.startswith(real_home + os.sep):
        if Path(real_home).exists():
            launch.extend(["--tmpfs", real_home])
            categories.append("hide_real_home")
    launch.extend(["--proc", "/proc", "--dev", "/dev"])
    launch.extend(["--unshare-net", "--unshare-pid", "--die-with-parent"])
    launch.extend(["--chdir", str(cwd.resolve())])
    launch.extend(["--setenv", "HOME", str(tmp_home.resolve())])
    launch.append("--")
    launch.extend(argv_exec)
    return SandboxPlan(
        mode=mode,
        backend="bwrap",
        sandboxed=True,
        filesystem_isolation=True,
        network_isolation=True,
        process_isolation=True,
        workspace_access=workspace_access,
        backend_identity=f"bwrap:{caps.backend_version}",
        launch_argv=tuple(launch),
        policy_summary={
            "sandbox": "bwrap",
            "network": "isolated",
            "filesystem": "isolated",
            "workspace": workspace_access,
            "home": "private",
            "rootfs": "namespace",
        },
        network_mode="none",
        rootfs_readonly=True,
        container_user=f"{os.getuid()}:{os.getgid()}",
        mount_categories=tuple(dict.fromkeys(categories)),
        host_etc_bound=False,
        seccomp="n/a",
    )


def plan_docker(
    *,
    mode: str,
    argv_exec: list[str],
    workspace_root: Path,
    cwd: Path,
    tmp_home: Path,
    workspace_access: str,
    caps: SandboxCapabilities,
    env: dict[str, str],
    image_ref: str = DEFAULT_IMAGE,
    pids_limit: int = DEFAULT_PIDS_LIMIT,
    memory_mb: int = DEFAULT_MEMORY_MB,
    cpus: float = DEFAULT_CPUS,
    nofile: int = DEFAULT_NOFILE,
) -> tuple[SandboxPlan | None, str | None]:
    """Build a hardened Docker launch plan.

    Returns (plan, error_code). error_code may be SANDBOX_REMOTE_DAEMON_DENIED,
    SANDBOX_UNAVAILABLE, etc.
    """
    docker = _which("docker") or "docker"
    daemon = discover_docker_daemon(docker)
    if daemon.locality != DaemonLocality.LOCAL_UNIX.value:
        return None, "SANDBOX_REMOTE_DAEMON_DENIED"

    ref = image_ref or caps.image_reference or DEFAULT_IMAGE
    image = resolve_docker_image(ref, docker_bin=docker)
    if image is None:
        return None, "SANDBOX_UNAVAILABLE"

    # Re-check identity against probe if present
    if caps.image_id and caps.image_id != image.image_id:
        # Still usable if just re-resolved; identity goes into plan
        pass

    uid = os.getuid()
    gid = os.getgid()
    if uid == 0:
        # Refuse to run repository-controlled code as root in container
        return None, "SANDBOX_UNAVAILABLE"

    pids = max(32, min(int(pids_limit), MAX_PIDS_LIMIT))
    mem = max(64, min(int(memory_mb), MAX_MEMORY_MB))
    cpu = max(0.1, min(float(cpus), MAX_CPUS))
    nfile = max(64, min(int(nofile), MAX_NOFILE))

    ws = str(workspace_root.resolve())
    cwd_s = str(cwd.resolve())
    home_s = str(tmp_home.resolve())
    container_name = f"xsimon-sbx-{os.getpid()}-{time.time_ns() % 1_000_000_000}"
    security_opts = ("no-new-privileges",)
    categories: list[str] = []

    launch: list[str] = [
        docker,
        "run",
        "--rm",
        "--pull=never",
        "--network=none",
        "--user",
        f"{uid}:{gid}",
        "--read-only",
        "--tmpfs",
        f"/tmp:rw,nosuid,nodev,size={min(256, max(32, mem // 8))}m",
        "--name",
        container_name,
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--ipc",
        "private",
        "--pids-limit",
        str(pids),
        "--memory",
        f"{mem}m",
        "--memory-swap",
        f"{mem}m",
        "--cpus",
        str(cpu),
        "--ulimit",
        f"nofile={nfile}:{nfile}",
    ]
    categories.append("tmpfs_tmp")

    for p in _host_toolchain_ro_binds():
        launch.extend(["-v", f"{p}:{p}:ro"])
        categories.append(f"toolchain_ro:{Path(p).name}")

    if argv_exec:
        for extra in _extra_ro_binds_for_executable(
            argv_exec[0], workspace_root=workspace_root
        ):
            # Never bind home, run, or docker sockets even if exe lives oddly
            extra_path = Path(extra)
            banned_prefixes = (
                "/home",
                "/root",
                "/run",
                "/var/run",
                "/var/lib/docker",
            )
            sp = str(extra_path)
            if any(sp == b or sp.startswith(b + os.sep) for b in banned_prefixes):
                continue
            if "docker.sock" in sp:
                continue
            launch.extend(["-v", f"{sp}:{sp}:ro"])
            categories.append("extra_toolchain_ro")

    mode_flag = "ro" if workspace_access == WorkspaceAccess.READ_ONLY.value else "rw"
    launch.extend(["-v", f"{ws}:{ws}:{mode_flag}"])
    categories.append(f"workspace_{mode_flag}")
    launch.extend(["-v", f"{home_s}:{home_s}:rw"])
    categories.append("private_home")
    launch.extend(["-w", cwd_s])

    # Sanitize env for container: never pass Docker/socket/proxy/credential vars
    blocked_env = {
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "DOCKER_CONFIG",
        "DOCKER_TLS_VERIFY",
        "DOCKER_CERT_PATH",
        "SSH_AUTH_SOCK",
        "SSH_AGENT_PID",
        "DBUS_SESSION_BUS_ADDRESS",
        "XDG_RUNTIME_DIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "http_proxy",
        "https_proxy",
        "ALL_PROXY",
        "all_proxy",
        "NO_PROXY",
        "no_proxy",
        "GPG_AGENT_INFO",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ACCESS_KEY_ID",
        "AWS_SESSION_TOKEN",
    }
    for k, v in env.items():
        if k in blocked_env or k.startswith("DOCKER_"):
            continue
        launch.extend(["-e", f"{k}={v}"])

    # Immutable image identity (ID), never mutable tag alone
    launch.append(image.image_id)
    launch.extend(argv_exec)

    backend_identity = (
        f"docker:{daemon.server_version}:{daemon.identity()}:"
        f"{image.identity()}:ro-root:user={uid}:{gid}:pids={pids}:mem={mem}"
    )

    plan = SandboxPlan(
        mode=mode,
        backend="docker",
        sandboxed=True,
        filesystem_isolation=True,
        network_isolation=True,
        process_isolation=True,
        workspace_access=workspace_access,
        backend_identity=backend_identity,
        launch_argv=tuple(launch),
        policy_summary={
            "sandbox": "docker",
            "network": "isolated (--network=none)",
            "filesystem": "isolated (toolchain + workspace; no host /etc)",
            "workspace": workspace_access,
            "home": "private",
            "rootfs": "read-only",
            "user": f"{uid}:{gid}",
            "daemon_trust": daemon.trust,
            "seccomp": daemon.seccomp,
            "image": image.reference,
        },
        cleanup_kind="docker",
        cleanup_id=container_name,
        daemon_trust=daemon.trust,
        daemon_locality=daemon.locality,
        daemon_identity=daemon.identity(),
        image_reference=image.reference,
        image_id=image.image_id,
        image_digest=image.digest,
        container_user=f"{uid}:{gid}",
        rootfs_readonly=True,
        seccomp=daemon.seccomp,
        apparmor=daemon.apparmor,
        network_mode="none",
        cap_drop="ALL",
        security_opts=security_opts,
        mount_categories=tuple(dict.fromkeys(categories)),
        pids_limit=pids,
        memory_mb=mem,
        cpus=cpu,
        nofile=nfile,
        host_etc_bound=False,
    )
    return plan, None


def cleanup_sandbox(plan: SandboxPlan) -> None:
    """Best-effort teardown of sandbox supervisor state (containers, etc.)."""
    if plan.cleanup_kind == "docker" and plan.cleanup_id:
        docker = _which("docker")
        if not docker:
            return
        try:
            subprocess.run(
                [docker, "kill", plan.cleanup_id],
                capture_output=True,
                timeout=5,
                check=False,
            )
        except Exception:  # noqa: BLE001
            pass
        try:
            subprocess.run(
                [docker, "rm", "-f", plan.cleanup_id],
                capture_output=True,
                timeout=5,
                check=False,
            )
        except Exception:  # noqa: BLE001
            pass


def validate_sandbox_mode(value: str) -> str:
    v = (value or "").strip().lower()
    if v not in {m.value for m in SandboxMode}:
        raise ValueError(f"sandbox mode must be auto|required|off, got {value!r}")
    return v


def validate_sandbox_backend(value: str) -> str:
    v = (value or "").strip().lower()
    allowed = {b.value for b in SandboxBackendName}
    if v not in allowed:
        raise ValueError(
            f"sandbox backend must be one of {sorted(allowed)}, got {value!r}"
        )
    return v


def clamp_resource_limits(
    *,
    pids_limit: int = DEFAULT_PIDS_LIMIT,
    memory_mb: int = DEFAULT_MEMORY_MB,
    cpus: float = DEFAULT_CPUS,
    nofile: int = DEFAULT_NOFILE,
) -> tuple[int, int, float, int]:
    pids = max(32, min(int(pids_limit), MAX_PIDS_LIMIT))
    mem = max(64, min(int(memory_mb), MAX_MEMORY_MB))
    cpu = max(0.1, min(float(cpus), MAX_CPUS))
    nfile = max(64, min(int(nofile), MAX_NOFILE))
    return pids, mem, cpu, nfile


def build_sandbox_plan(
    *,
    mode: str,
    backend_pref: str,
    argv_exec: list[str],
    workspace_root: Path,
    cwd: Path,
    tmp_home: Path,
    env: dict[str, str],
    workspace_access: str = WorkspaceAccess.READ_WRITE.value,
    image: str = DEFAULT_IMAGE,
    pids_limit: int = DEFAULT_PIDS_LIMIT,
    memory_mb: int = DEFAULT_MEMORY_MB,
    cpus: float = DEFAULT_CPUS,
    nofile: int = DEFAULT_NOFILE,
) -> tuple[SandboxPlan, SandboxCapabilities | None, str | None]:
    """Return (plan, caps_or_none, error_code_or_none).

    error codes:
      SANDBOX_UNAVAILABLE
      SANDBOX_REMOTE_DAEMON_DENIED
    """
    mode = (mode or SandboxMode.AUTO.value).lower()
    backend_pref = (backend_pref or SandboxBackendName.AUTO.value).lower()
    pids, mem, cpu, nfile = clamp_resource_limits(
        pids_limit=pids_limit,
        memory_mb=memory_mb,
        cpus=cpus,
        nofile=nofile,
    )
    image_ref = (image or DEFAULT_IMAGE).strip() or DEFAULT_IMAGE

    if mode == SandboxMode.OFF.value:
        return plan_host(mode=mode, argv_exec=argv_exec, reason="mode=off"), None, None

    caps = select_backend(
        backend_pref,
        image_ref=image_ref,
        pids_limit=pids,
        memory_mb=mem,
        cpus=cpu,
        nofile=nfile,
    )

    if caps.remote_daemon_denied:
        if mode == SandboxMode.REQUIRED.value:
            return (
                plan_host(mode=mode, argv_exec=argv_exec, reason="remote_daemon"),
                caps,
                "SANDBOX_REMOTE_DAEMON_DENIED",
            )
        return (
            plan_host(
                mode=mode,
                argv_exec=argv_exec,
                reason=caps.reason_unavailable or "remote_daemon",
            ),
            caps,
            None,
        )

    if not (caps.available and caps.healthy and caps.fully_hardened):
        if mode == SandboxMode.REQUIRED.value:
            return (
                plan_host(mode=mode, argv_exec=argv_exec, reason="unavailable"),
                caps,
                "SANDBOX_UNAVAILABLE",
            )
        return (
            plan_host(
                mode=mode,
                argv_exec=argv_exec,
                reason=caps.reason_unavailable or "backend unavailable",
            ),
            caps,
            None,
        )

    if caps.backend_name == "bwrap":
        return (
            plan_bwrap(
                mode=mode,
                argv_exec=argv_exec,
                workspace_root=workspace_root,
                cwd=cwd,
                tmp_home=tmp_home,
                workspace_access=workspace_access,
                caps=caps,
            ),
            caps,
            None,
        )
    if caps.backend_name == "docker":
        plan, err = plan_docker(
            mode=mode,
            argv_exec=argv_exec,
            workspace_root=workspace_root,
            cwd=cwd,
            tmp_home=tmp_home,
            workspace_access=workspace_access,
            caps=caps,
            env=env,
            image_ref=image_ref,
            pids_limit=pids,
            memory_mb=mem,
            cpus=cpu,
            nofile=nfile,
        )
        if err or plan is None:
            if mode == SandboxMode.REQUIRED.value:
                return (
                    plan_host(mode=mode, argv_exec=argv_exec, reason=err or "plan"),
                    caps,
                    err or "SANDBOX_UNAVAILABLE",
                )
            return (
                plan_host(
                    mode=mode,
                    argv_exec=argv_exec,
                    reason=err or "docker plan failed",
                ),
                caps,
                None,
            )
        return plan, caps, None

    if mode == SandboxMode.REQUIRED.value:
        return plan_host(mode=mode, argv_exec=argv_exec), caps, "SANDBOX_UNAVAILABLE"
    return plan_host(mode=mode, argv_exec=argv_exec, reason="no backend"), caps, None


def format_sandbox_status(
    *,
    mode: str,
    backend_pref: str = "auto",
    image: str = DEFAULT_IMAGE,
) -> list[str]:
    mode = (mode or "auto").lower()
    if mode == SandboxMode.OFF.value:
        return [
            "Sandbox mode:       off",
            "Sandbox backend:    host",
            "Sandbox available:  n/a",
        ]
    caps = select_backend(backend_pref, image_ref=image)
    lines = [
        f"Sandbox mode:       {mode}",
        f"Sandbox backend:    {caps.backend_name if caps.available else 'unavailable'}",
        f"Sandbox available:  {'yes' if caps.available and caps.healthy else 'no'}",
    ]
    if caps.available and caps.healthy:
        lines.append(
            f"Filesystem:         {'isolated' if caps.filesystem_isolation else 'host'}"
        )
        lines.append(
            f"Network:            {'isolated' if caps.network_isolation else 'host'}"
        )
        lines.append(
            f"Process:            {'isolated' if caps.process_isolation else 'host'}"
        )
        if caps.daemon_trust:
            lines.append(f"Daemon trust:       {caps.daemon_trust}")
        if caps.daemon_locality:
            lines.append(f"Daemon locality:    {caps.daemon_locality}")
        if caps.image_reference:
            lines.append(f"Image:              {caps.image_reference}")
        if caps.image_id:
            short = caps.image_id[:19] + "…" if len(caps.image_id) > 20 else caps.image_id
            lines.append(f"Image ID:           {short}")
        lines.append(f"Rootfs:             {'read-only' if caps.rootfs_readonly else 'writable'}")
        lines.append(f"Non-root user:      {'yes' if caps.non_root_user else 'no'}")
        lines.append(f"Host /etc bound:    {'yes' if caps.host_etc_bound else 'no'}")
        lines.append(f"Seccomp:            {caps.seccomp}")
        if caps.apparmor:
            lines.append("AppArmor:           yes")
        if caps.pids_limit:
            lines.append(
                f"Limits:             pids={caps.pids_limit} "
                f"mem={caps.memory_mb}MiB cpus={caps.cpus} nofile={caps.nofile}"
            )
    else:
        lines.append(f"Reason:             {caps.reason_unavailable or 'unavailable'}")
        if caps.remote_daemon_denied:
            lines.append("Remote daemon:      denied")
        if mode == SandboxMode.AUTO.value:
            lines.append("Host fallback:      enabled in auto mode")
        elif mode == SandboxMode.REQUIRED.value:
            lines.append("Host fallback:      disabled (required mode)")
    return lines
