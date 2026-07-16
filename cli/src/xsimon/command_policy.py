"""Deterministic command classification for Phase 5 (not model-supplied)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath


class CommandClass(StrEnum):
    VALIDATION = "VALIDATION"
    READ_ONLY_INSPECTION = "READ_ONLY_INSPECTION"
    BUILD = "BUILD"
    BLOCKED_NETWORK = "BLOCKED_NETWORK"
    BLOCKED_INSTALL = "BLOCKED_INSTALL"
    BLOCKED_PRIVILEGE = "BLOCKED_PRIVILEGE"
    BLOCKED_DOCKER = "BLOCKED_DOCKER"
    BLOCKED_GIT_MUTATION = "BLOCKED_GIT_MUTATION"
    BLOCKED_FILESYSTEM_MUTATION = "BLOCKED_FILESYSTEM_MUTATION"
    BLOCKED_SHELL = "BLOCKED_SHELL"
    BLOCKED_INTERPRETER = "BLOCKED_INTERPRETER"
    BLOCKED_UNKNOWN = "BLOCKED_UNKNOWN"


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
DEFAULT_TIMEOUT = 60
MAX_PREVIEW_CHARS = 4000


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


def validate_argv_shape(argv: list[str]) -> str | None:
    """Return error code or None if shape is OK."""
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
        if len(a) > MAX_ARG_LEN:
            return "ARG_TOO_LONG"
        combined += len(a)
    if combined > MAX_COMBINED_ARGV:
        return "ARGV_TOO_LONG"
    exe = argv[0]
    if not exe:
        return "EMPTY_EXECUTABLE"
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


def classify_command(argv: list[str]) -> CommandClassification:
    """Classify argv independently of the model. Unknown → BLOCK."""
    shape_err = validate_argv_shape(argv)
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
