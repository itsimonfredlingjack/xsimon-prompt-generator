"""Deterministic command classification for Phase 5 (not model-supplied)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath  # Path used for exe basename / host abs paths


class CommandClass(StrEnum):
    VALIDATION = "VALIDATION"
    READ_ONLY_INSPECTION = "READ_ONLY_INSPECTION"
    BUILD = "BUILD"
    # Host-policy (operator) advisory classes — allowed unless high-risk confirm.
    HOST_GENERAL = "HOST_GENERAL"
    HOST_NETWORK = "HOST_NETWORK"
    HOST_INSTALL = "HOST_INSTALL"
    HOST_DOCKER = "HOST_DOCKER"
    HOST_PRIVILEGE = "HOST_PRIVILEGE"
    HOST_SHELL = "HOST_SHELL"
    HOST_FS_MUTATION = "HOST_FS_MUTATION"
    HOST_GIT = "HOST_GIT"
    HOST_INSPECTION = "HOST_INSPECTION"
    HOST_HIGH_RISK = "HOST_HIGH_RISK"
    BLOCKED_NETWORK = "BLOCKED_NETWORK"
    BLOCKED_INSTALL = "BLOCKED_INSTALL"
    BLOCKED_PRIVILEGE = "BLOCKED_PRIVILEGE"
    BLOCKED_DOCKER = "BLOCKED_DOCKER"
    BLOCKED_GIT_MUTATION = "BLOCKED_GIT_MUTATION"
    BLOCKED_FILESYSTEM_MUTATION = "BLOCKED_FILESYSTEM_MUTATION"
    BLOCKED_SHELL = "BLOCKED_SHELL"
    BLOCKED_INTERPRETER = "BLOCKED_INTERPRETER"
    BLOCKED_UNKNOWN = "BLOCKED_UNKNOWN"


class ShellPolicyMode(StrEnum):
    """strict = coding allowlist; host = unrestricted (operator profile)."""

    STRICT = "strict"
    HOST = "host"


BLOCKED_CLASSES = frozenset(
    {
        CommandClass.BLOCKED_NETWORK,
        CommandClass.BLOCKED_INSTALL,
        CommandClass.BLOCKED_PRIVILEGE,
        CommandClass.BLOCKED_DOCKER,
        CommandClass.BLOCKED_GIT_MUTATION,
        CommandClass.BLOCKED_FILESYSTEM_MUTATION,
        CommandClass.BLOCKED_SHELL,
        CommandClass.BLOCKED_INTERPRETER,
        CommandClass.BLOCKED_UNKNOWN,
    }
)

# Bare executable names that are always blocked.
ALWAYS_BLOCKED_EXECS = frozenset(
    {
        "sh",
        "bash",
        "dash",
        "zsh",
        "fish",
        "csh",
        "tcsh",
        "ksh",
        "pwsh",
        "powershell",
        "cmd",
        "command",
        "eval",
        "env",
        "xargs",
        "sudo",
        "doas",
        "pkexec",
        "su",
        "ssh",
        "scp",
        "sftp",
        "curl",
        "wget",
        "nc",
        "netcat",
        "socat",
        "telnet",
        "ftp",
        "docker",
        "podman",
        "docker-compose",
        "kubectl",
        "helm",
        "terraform",
        "ansible",
        "pip",
        "pip3",
        "uv",
        "poetry",
        "apt",
        "apt-get",
        "dnf",
        "yum",
        "pacman",
        "brew",
        "snap",
        "flatpak",
        "rm",
        "rmdir",
        "mv",
        "cp",
        "install",
        "tee",
        "truncate",
        "dd",
        "chmod",
        "chown",
        "chgrp",
        "ln",
        "unlink",
        "touch",
        "mkfifo",
        "mount",
        "umount",
        "kill",
        "killall",
        "pkill",
        "reboot",
        "shutdown",
        "systemctl",
        "service",
        "crontab",
        "at",
    }
)

NETWORK_EXECS = frozenset(
    {
        "curl",
        "wget",
        "nc",
        "netcat",
        "socat",
        "telnet",
        "ftp",
        "ssh",
        "scp",
        "sftp",
    }
)

PRIVILEGE_EXECS = frozenset({"sudo", "doas", "pkexec", "su"})

DOCKER_EXECS = frozenset({"docker", "podman", "docker-compose", "kubectl", "helm"})

FS_MUTATION_EXECS = frozenset(
    {
        "rm",
        "rmdir",
        "mv",
        "cp",
        "install",
        "tee",
        "truncate",
        "dd",
        "chmod",
        "chown",
        "chgrp",
        "ln",
        "unlink",
        "touch",
        "mkfifo",
        "mount",
        "umount",
    }
)

SHELL_EXECS = frozenset(
    {
        "sh",
        "bash",
        "dash",
        "zsh",
        "fish",
        "csh",
        "tcsh",
        "ksh",
        "pwsh",
        "powershell",
        "cmd",
        "command",
        "eval",
        "env",
        "xargs",
    }
)

INSTALL_EXECS = frozenset(
    {
        "pip",
        "pip3",
        "uv",
        "poetry",
        "apt",
        "apt-get",
        "dnf",
        "yum",
        "pacman",
        "brew",
        "snap",
        "flatpak",
    }
)

PYTHON_EXECS = frozenset({"python", "python3", "python3.12", "python3.11", "python3.13"})
ALLOWED_PYTHON_MODULES = frozenset({"pytest", "unittest", "compileall"})

GIT_READONLY_SUBCOMMANDS = frozenset(
    {
        "status",
        "diff",
        "show",
        "log",
        "rev-parse",
        "ls-files",
        "branch",
    }
)

GIT_MUTATION_SUBCOMMANDS = frozenset(
    {
        "add",
        "commit",
        "push",
        "pull",
        "fetch",
        "merge",
        "rebase",
        "reset",
        "clean",
        "checkout",
        "switch",
        "restore",
        "stash",
        "tag",
        "config",
        "remote",
        "submodule",
        "worktree",
        "apply",
        "am",
        "init",
        "clone",
        "rm",
        "mv",
        "cherry-pick",
        "revert",
        "bisect",
    }
)

# npm/pnpm/yarn install-like first args
PACKAGE_MANAGER_INSTALL_ARGS = frozenset(
    {"install", "add", "i", "ci", "update", "upgrade", "remove", "uninstall"}
)

VALIDATION_EXECS = frozenset({"pytest", "ruff", "mypy", "pyright"})
BUILD_EXECS = frozenset({"cargo", "go", "make", "cmake", "ninja", "npm", "pnpm", "yarn"})

MAX_ARGV = 64
MAX_ARG_LEN = 4096
MAX_COMBINED_ARGV = 16384
MIN_TIMEOUT = 1
MAX_TIMEOUT = 300
MAX_TIMEOUT_HOST = 1800
DEFAULT_TIMEOUT = 60
MAX_PREVIEW_CHARS = 4000

# High-risk under host policy: still executable but CONFIRM required.
HIGH_RISK_EXECS = frozenset(
    {
        "sudo",
        "doas",
        "pkexec",
        "su",
        "mkfs",
        "mkfs.ext4",
        "mkfs.xfs",
        "mkfs.btrfs",
        "mkfs.vfat",
        "wipefs",
        "reboot",
        "shutdown",
        "poweroff",
        "halt",
        "init",
    }
)

_HIGH_RISK_CMD_RE = re.compile(
    r"(?:^|[;&|`]|\b)"
    r"(?:"
    r"sudo\b|doas\b|pkexec\b|"
    r"mkfs(?:\.\w+)?\b|wipefs\b|"
    r"(?:reboot|shutdown|poweroff|halt)\b|"
    r"dd\s+.*\bof=/dev/|"
    r"rm\s+(-[a-zA-Z]*r[a-zA-Z]*f|-rf|-fr)\s+/(?:\s|$)|"
    r"mkfs\b"
    r")",
    re.IGNORECASE,
)

_HOST_INSPECT_EXECS = frozenset(
    {
        "ls",
        "pwd",
        "whoami",
        "id",
        "uname",
        "hostname",
        "df",
        "du",
        "free",
        "ps",
        "top",
        "cat",
        "head",
        "tail",
        "wc",
        "which",
        "type",
        "echo",
        "printenv",
        "env",
        "git",
        "systemctl",
        "docker",
        "podman",
        "ip",
        "ss",
        "true",
        "false",
        "test",
        "stat",
        "file",
        "find",
        "grep",
        "rg",
        "tree",
    }
)


@dataclass(frozen=True, slots=True)
class CommandClassification:
    category: CommandClass
    reason: str
    allowed: bool

    @property
    def is_blocked(self) -> bool:
        return not self.allowed


def _is_python_exec(name: str) -> bool:
    if name in PYTHON_EXECS:
        return True
    return bool(re.fullmatch(r"python3(\.\d+)?", name))


def _arg_has_external_path(arg: str) -> bool:
    """Detect explicit external filesystem references in an argument."""
    if "\x00" in arg:
        return True
    # Split option=value
    candidates = [arg]
    if "=" in arg and not arg.startswith("="):
        candidates.append(arg.split("=", 1)[1])
    for c in candidates:
        if not c:
            continue
        if c.startswith("file:"):
            return True
        if c.startswith("~") or c.startswith("~/") or c.startswith("~\\"):
            return True
        if c.startswith("/") or (len(c) >= 2 and c[1] == ":"):
            return True
        # parent traversal as path component
        parts = PurePosixPath(c.replace("\\", "/")).parts
        if ".." in parts:
            return True
        # sensitive absolute-ish markers
        lowered = c.lower()
        for marker in (
            "/.ssh/",
            "/.aws/",
            "/.gnupg/",
            "/etc/passwd",
            "/etc/shadow",
            "id_rsa",
            "id_ed25519",
        ):
            if marker in lowered:
                return True
    return False


def validate_argv_shape(
    argv: list[str], *, policy_mode: str | ShellPolicyMode = ShellPolicyMode.STRICT
) -> str | None:
    """Return error code or None if shape is OK."""
    host = str(policy_mode) in {ShellPolicyMode.HOST.value, "host"}
    if not argv:
        return "EMPTY_ARGV"
    if len(argv) > MAX_ARGV:
        return "ARGV_TOO_LONG"
    combined = 0
    for a in argv:
        if not isinstance(a, str):
            return "ARGV_NOT_STRINGS"
        if "\x00" in a:
            return "NUL_BYTE"
        # Host shell strings (bash -lc) may be long; still cap combined size.
        limit = MAX_ARG_LEN * 4 if host else MAX_ARG_LEN
        if len(a) > limit:
            return "ARG_TOO_LONG"
        combined += len(a)
    combined_limit = MAX_COMBINED_ARGV * 4 if host else MAX_COMBINED_ARGV
    if combined > combined_limit:
        return "ARGV_TOO_LONG"
    exe = argv[0]
    if not exe:
        return "EMPTY_EXECUTABLE"
    if host:
        # Allow bare names or absolute paths under common bin dirs.
        if "/" in exe or "\\" in exe:
            p = PurePosixPath(exe.replace("\\", "/"))
            if ".." in p.parts:
                return "EXECUTABLE_PATH_NOT_ALLOWED"
            # absolute path executables OK in host mode
            if not str(p).startswith("/"):
                return "EXECUTABLE_PATH_NOT_ALLOWED"
        elif exe in {".", ".."} or exe.startswith("."):
            return "EXECUTABLE_PATH_NOT_ALLOWED"
        return None
    if "/" in exe or "\\" in exe:
        return "EXECUTABLE_PATH_NOT_ALLOWED"
    if exe in {".", ".."} or exe.startswith("."):
        return "EXECUTABLE_PATH_NOT_ALLOWED"
    return None


def validate_args_paths(argv: list[str]) -> str | None:
    for a in argv[1:]:
        if _arg_has_external_path(a):
            return "EXTERNAL_PATH_ARGUMENT"
    return None


def max_timeout_for_policy(policy_mode: str | ShellPolicyMode) -> int:
    if str(policy_mode) in {ShellPolicyMode.HOST.value, "host"}:
        return MAX_TIMEOUT_HOST
    return MAX_TIMEOUT


def is_high_risk_command(argv: list[str]) -> tuple[bool, str]:
    """Return (high_risk, reason) for host-policy confirmation gate."""
    if not argv:
        return False, ""
    exe = Path(argv[0]).name if ("/" in argv[0] or "\\" in argv[0]) else argv[0]
    exe_l = exe.lower()
    if exe_l in HIGH_RISK_EXECS or exe_l.startswith("mkfs"):
        return True, f"high-risk executable: {exe}"
    if exe_l == "dd":
        joined = " ".join(argv)
        if re.search(r"\bof=/dev/", joined, re.IGNORECASE):
            return True, "dd write to block device"
    # bash/sh -c / -lc payloads
    if exe_l in SHELL_EXECS or exe_l in {"bash", "sh", "dash", "zsh"}:
        cmd = _shell_payload(argv)
        if cmd and _HIGH_RISK_CMD_RE.search(cmd):
            return True, "high-risk shell payload"
    # Scan full argv join as fallback
    joined = " ".join(argv)
    if _HIGH_RISK_CMD_RE.search(joined):
        return True, "high-risk command pattern"
    return False, ""


def _shell_payload(argv: list[str]) -> str:
    """Extract command string from bash -lc / sh -c style argv."""
    if len(argv) < 2:
        return ""
    flags_with_arg = {"-c", "-lc", "-cl"}
    i = 1
    while i < len(argv):
        a = argv[i]
        if a in flags_with_arg:
            return argv[i + 1] if i + 1 < len(argv) else ""
        if a.startswith("-") and "c" in a[1:] and a not in {"--"}:
            # e.g. -lc already handled; -cFoo unlikely
            if i + 1 < len(argv):
                return argv[i + 1]
        if a == "--":
            return " ".join(argv[i + 1 :])
        if not a.startswith("-"):
            break
        i += 1
    return ""


def classify_command(
    argv: list[str],
    *,
    policy_mode: str | ShellPolicyMode = ShellPolicyMode.STRICT,
) -> CommandClassification:
    """Classify argv independently of the model.

    strict (default/coding): unknown → BLOCK.
    host (operator): almost everything allowed; high-risk tagged for CONFIRM.
    """
    mode = (
        policy_mode
        if isinstance(policy_mode, ShellPolicyMode)
        else ShellPolicyMode(str(policy_mode))
    )
    if mode is ShellPolicyMode.HOST:
        return _classify_command_host(argv)
    return _classify_command_strict(argv)


def _classify_command_host(argv: list[str]) -> CommandClassification:
    shape_err = validate_argv_shape(argv, policy_mode=ShellPolicyMode.HOST)
    if shape_err:
        return CommandClassification(
            CommandClass.BLOCKED_UNKNOWN, shape_err, allowed=False
        )

    high, high_reason = is_high_risk_command(argv)
    if high:
        return CommandClassification(
            CommandClass.HOST_HIGH_RISK, high_reason, allowed=True
        )

    exe_raw = argv[0]
    exe = Path(exe_raw).name if ("/" in exe_raw or "\\" in exe_raw) else exe_raw
    exe_l = exe.lower()
    args = argv[1:]

    if exe_l in PRIVILEGE_EXECS:
        return CommandClassification(
            CommandClass.HOST_PRIVILEGE, f"privilege executable: {exe}", True
        )
    # Inspection-first for common read-only host probes
    if exe_l in {"systemctl", "docker", "podman"} and args:
        sub = args[0]
        if sub in {
            "status",
            "is-active",
            "is-enabled",
            "show",
            "list-units",
            "ps",
            "images",
            "inspect",
            "logs",
            "version",
            "info",
        }:
            return CommandClassification(
                CommandClass.HOST_INSPECTION, f"{exe} {sub}", True
            )
    if exe_l in NETWORK_EXECS:
        return CommandClassification(
            CommandClass.HOST_NETWORK, f"network executable: {exe}", True
        )
    if exe_l in INSTALL_EXECS:
        return CommandClassification(
            CommandClass.HOST_INSTALL, f"install executable: {exe}", True
        )
    if exe_l in DOCKER_EXECS:
        return CommandClassification(
            CommandClass.HOST_DOCKER, f"container executable: {exe}", True
        )
    if exe_l in FS_MUTATION_EXECS:
        return CommandClassification(
            CommandClass.HOST_FS_MUTATION, f"filesystem mutation: {exe}", True
        )
    if exe_l in SHELL_EXECS or exe_l in {"bash", "sh", "dash", "zsh", "fish"}:
        return CommandClassification(
            CommandClass.HOST_SHELL, f"host shell: {exe}", True
        )
    if exe_l == "git":
        if args and args[0] in GIT_READONLY_SUBCOMMANDS:
            return CommandClassification(
                CommandClass.HOST_INSPECTION, f"git {args[0]}", True
            )
        return CommandClassification(CommandClass.HOST_GIT, "git mutation/other", True)
    if exe_l in VALIDATION_EXECS:
        return CommandClassification(CommandClass.VALIDATION, f"validation: {exe}", True)
    if exe_l in _HOST_INSPECT_EXECS and exe_l not in {
        "systemctl",
        "docker",
        "podman",
        "env",
    }:
        return CommandClassification(
            CommandClass.HOST_INSPECTION, f"inspection: {exe}", True
        )
    if exe_l in {"true", "false", "echo", "pwd", "whoami", "id", "uname"}:
        return CommandClassification(
            CommandClass.HOST_INSPECTION, f"inspection: {exe}", True
        )
    return CommandClassification(
        CommandClass.HOST_GENERAL, f"host command: {exe}", True
    )


def _classify_command_strict(argv: list[str]) -> CommandClassification:
    """Classify argv independently of the model. Unknown → BLOCK."""
    shape_err = validate_argv_shape(argv, policy_mode=ShellPolicyMode.STRICT)
    if shape_err:
        return CommandClassification(
            CommandClass.BLOCKED_UNKNOWN, shape_err, allowed=False
        )

    exe = argv[0]
    args = argv[1:]

    # Always-blocked families
    if exe in ALWAYS_BLOCKED_EXECS or exe in SHELL_EXECS:
        if exe in NETWORK_EXECS:
            return CommandClassification(
                CommandClass.BLOCKED_NETWORK, f"blocked network executable: {exe}", False
            )
        if exe in PRIVILEGE_EXECS:
            return CommandClassification(
                CommandClass.BLOCKED_PRIVILEGE, f"blocked privilege executable: {exe}", False
            )
        if exe in DOCKER_EXECS:
            return CommandClassification(
                CommandClass.BLOCKED_DOCKER, f"blocked docker/container executable: {exe}", False
            )
        if exe in FS_MUTATION_EXECS:
            return CommandClassification(
                CommandClass.BLOCKED_FILESYSTEM_MUTATION,
                f"blocked filesystem mutation executable: {exe}",
                False,
            )
        if exe in INSTALL_EXECS:
            return CommandClassification(
                CommandClass.BLOCKED_INSTALL, f"blocked install executable: {exe}", False
            )
        if exe in SHELL_EXECS:
            return CommandClassification(
                CommandClass.BLOCKED_SHELL, f"blocked shell executable: {exe}", False
            )
        return CommandClassification(
            CommandClass.BLOCKED_UNKNOWN, f"blocked executable: {exe}", False
        )

    path_err = validate_args_paths(argv)
    if path_err:
        return CommandClassification(CommandClass.BLOCKED_UNKNOWN, path_err, False)

    # Python family
    if _is_python_exec(exe):
        return _classify_python(args)

    # Git
    if exe == "git":
        return _classify_git(args)

    # Direct validation tools
    if exe in VALIDATION_EXECS:
        return CommandClassification(
            CommandClass.VALIDATION, f"validation executable: {exe}", True
        )

    # npm/pnpm/yarn — test only
    if exe in {"npm", "pnpm", "yarn"}:
        if not args:
            return CommandClassification(
                CommandClass.BLOCKED_UNKNOWN, f"{exe} requires subcommand", False
            )
        sub = args[0]
        if sub in PACKAGE_MANAGER_INSTALL_ARGS:
            return CommandClassification(
                CommandClass.BLOCKED_INSTALL, f"{exe} {sub} is package installation", False
            )
        known_scripts = {"test", "lint", "typecheck"}
        if sub == "test" or (sub == "run" and len(args) >= 2 and args[1] in known_scripts):
            return CommandClassification(
                CommandClass.VALIDATION, f"{exe} validation script", True
            )
        return CommandClassification(
            CommandClass.BLOCKED_UNKNOWN, f"unsupported {exe} subcommand: {sub}", False
        )

    # cargo
    if exe == "cargo":
        if args and args[0] in {"test", "check"}:
            return CommandClassification(
                CommandClass.VALIDATION if args[0] == "test" else CommandClass.BUILD,
                f"cargo {args[0]}",
                True,
            )
        return CommandClassification(
            CommandClass.BLOCKED_UNKNOWN, "unsupported cargo subcommand", False
        )

    # go
    if exe == "go":
        if args and args[0] == "test":
            return CommandClassification(CommandClass.VALIDATION, "go test", True)
        return CommandClassification(
            CommandClass.BLOCKED_UNKNOWN, "unsupported go subcommand", False
        )

    # node / ruby / perl / php arbitrary execution
    if exe in {"node", "nodejs", "ruby", "perl", "php"}:
        if any(a in {"-e", "-r", "-c"} for a in args) or any(
            a.endswith((".js", ".rb", ".pl", ".php")) for a in args
        ):
            return CommandClassification(
                CommandClass.BLOCKED_INTERPRETER,
                f"arbitrary interpreter execution blocked: {exe}",
                False,
            )
        return CommandClassification(
            CommandClass.BLOCKED_INTERPRETER, f"interpreter not allowed: {exe}", False
        )

    # make / cmake / ninja — limited
    if exe == "make":
        # allow only known validation targets if present, else block unknown
        if not args or args[0] in {"test", "check", "lint"}:
            return CommandClassification(CommandClass.VALIDATION, "make validation target", True)
        return CommandClassification(
            CommandClass.BLOCKED_UNKNOWN, "unsupported make target", False
        )
    if exe == "cmake":
        if args and args[0] == "--build":
            return CommandClassification(CommandClass.BUILD, "cmake --build", True)
        return CommandClassification(
            CommandClass.BLOCKED_UNKNOWN, "unsupported cmake form", False
        )
    if exe == "ninja":
        return CommandClassification(CommandClass.BUILD, "ninja", True)

    return CommandClassification(
        CommandClass.BLOCKED_UNKNOWN, f"unknown executable: {exe}", False
    )


def _classify_python(args: list[str]) -> CommandClassification:
    if not args:
        return CommandClassification(
            CommandClass.BLOCKED_INTERPRETER, "python requires -m module form", False
        )
    if args[0] in {"-c", "-"} or args[0].endswith(".py"):
        return CommandClassification(
            CommandClass.BLOCKED_INTERPRETER, "python -c/- /script.py blocked", False
        )
    if args[0] != "-m":
        return CommandClassification(
            CommandClass.BLOCKED_INTERPRETER, "python only allowed with -m", False
        )
    if len(args) < 2:
        return CommandClassification(
            CommandClass.BLOCKED_INTERPRETER, "python -m requires module name", False
        )
    mod = args[1]
    if mod in {"pip", "http.server", "ensurepip", "venv", "pip._internal"}:
        return CommandClassification(
            CommandClass.BLOCKED_INSTALL
            if mod in {"pip", "ensurepip"}
            else CommandClass.BLOCKED_NETWORK
            if mod == "http.server"
            else CommandClass.BLOCKED_INTERPRETER,
            f"python -m {mod} blocked",
            False,
        )
    if mod not in ALLOWED_PYTHON_MODULES:
        return CommandClassification(
            CommandClass.BLOCKED_INTERPRETER, f"python -m {mod} not allowed", False
        )
    if mod in {"pytest", "unittest"}:
        return CommandClassification(
            CommandClass.VALIDATION, f"python -m {mod}", True
        )
    # compileall
    return CommandClassification(CommandClass.VALIDATION, "python -m compileall", True)


def _classify_git(args: list[str]) -> CommandClassification:
    if not args:
        return CommandClassification(
            CommandClass.BLOCKED_UNKNOWN, "git requires a subcommand", False
        )
    # skip global options before subcommand
    i = 0
    while i < len(args) and args[i].startswith("-"):
        # block -c config injection
        if args[i] in {"-c", "--exec-path", "--git-dir", "--work-tree"}:
            return CommandClassification(
                CommandClass.BLOCKED_GIT_MUTATION, "git global option blocked", False
            )
        i += 1
    if i >= len(args):
        return CommandClassification(
            CommandClass.BLOCKED_UNKNOWN, "git requires a subcommand", False
        )
    sub = args[i]
    rest = args[i + 1 :]
    if sub in GIT_MUTATION_SUBCOMMANDS:
        return CommandClassification(
            CommandClass.BLOCKED_GIT_MUTATION, f"git {sub} is a mutation", False
        )
    if sub not in GIT_READONLY_SUBCOMMANDS:
        return CommandClassification(
            CommandClass.BLOCKED_GIT_MUTATION, f"git {sub} not on allowlist", False
        )
    # branch: only --show-current (or bare branch listing is ok as read-only)
    if sub == "branch":
        if rest and rest[0] not in {"--show-current", "-v", "-vv", "--list", "-a", "-r"}:
            # any other branch args that look like create/delete
            if any(a in {"-d", "-D", "-m", "-c", "--delete", "--move", "--copy"} for a in rest):
                return CommandClassification(
                    CommandClass.BLOCKED_GIT_MUTATION, "git branch mutation", False
                )
            if rest and not rest[0].startswith("-"):
                return CommandClassification(
                    CommandClass.BLOCKED_GIT_MUTATION, "git branch create blocked", False
                )
    return CommandClassification(
        CommandClass.READ_ONLY_INSPECTION, f"git {sub}", True
    )


def resolve_executable(name: str, path_env: str | None = None) -> str | None:
    """Resolve bare executable name via PATH. Returns absolute path or None."""
    if "/" in name or "\\" in name or not name:
        return None
    path = path_env if path_env is not None else os.environ.get("PATH", "")
    for directory in path.split(os.pathsep):
        if not directory:
            continue
        candidate = Path(directory) / name
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate.resolve())
        except OSError:
            continue
    return None
