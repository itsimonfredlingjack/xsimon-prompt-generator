"""Harness-owned risk tiers (section 4).

Three tiers — never left to the model:

* AUTO — pure inspection; run without ceremony
* EXPLAIN_EXECUTE — state-changing work; harness states consequence then runs
* HARD_CONFIRM — nuclear / lockout risk; user confirm (can disable for YOLO)

Coding profile keeps its own hard blocks; this module primarily drives
operator host policy and consequence emission.
"""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import Path

from xsimon.command_policy import (
    CommandClass,
    CommandClassification,
    ShellPolicyMode,
    _shell_payload,
    is_high_risk_command,
)


class RiskTier(StrEnum):
    AUTO = "auto"
    EXPLAIN_EXECUTE = "explain_execute"
    HARD_CONFIRM = "hard_confirm"


# Pure inspection binaries (host)
_AUTO_EXECS = frozenset(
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
        "true",
        "false",
        "test",
        "stat",
        "file",
        "find",
        "grep",
        "rg",
        "tree",
        "ss",
        "ip",
        "journalctl",  # read logs; still auto unless --vacuum destructive
    }
)

_AUTO_SYSTEMCTL_SUBS = frozenset(
    {
        "status",
        "is-active",
        "is-enabled",
        "is-failed",
        "show",
        "list-units",
        "list-unit-files",
        "cat",
        "help",
        "show-environment",
    }
)

_AUTO_DOCKER_SUBS = frozenset(
    {
        "ps",
        "images",
        "inspect",
        "logs",
        "version",
        "info",
        "top",
        "stats",
        "port",
        "diff",
    }
)

_EXPLAIN_SYSTEMCTL_SUBS = frozenset(
    {
        "start",
        "stop",
        "restart",
        "reload",
        "try-restart",
        "reload-or-restart",
        "enable",
        "disable",
        "mask",
        "unmask",
        "daemon-reload",
        "reset-failed",
        "kill",
    }
)

# Payload patterns that look like pure inspection (bash -lc)
_AUTO_PAYLOAD_RE = re.compile(
    r"^\s*("
    r"ls|pwd|whoami|id|uname|hostname|df|du|free|ps|top|"
    r"cat|head|tail|wc|which|type|echo|printenv|env|true|false|"
    r"stat|file|find|grep|rg|tree|ss|ip\s+a|ip\s+addr|"
    r"journalctl|"
    r"systemctl\s+(status|is-active|is-enabled|is-failed|show|list-units|cat)|"
    r"docker\s+(ps|images|inspect|logs|version|info)|"
    r"podman\s+(ps|images|inspect|logs|version|info)|"
    r"git\s+(status|diff|log|show|branch|rev-parse|ls-files)|"
    r"pytest|ruff|mypy|python3?\s+-m\s+(pytest|compileall)"
    r")\b",
    re.IGNORECASE,
)

# Extra hard-confirm patterns beyond is_high_risk_command
_HARD_CONFIRM_PAYLOAD_RE = re.compile(
    r"(?:"
    r"\b(mkfs|wipefs|reboot|shutdown|poweroff|halt)\b|"
    r"\bdd\s+.*\bof=/dev/|"
    r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*f|-rf|-fr)\s+/(?:\s|$)|"
    r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*f|-rf|-fr)\s+~/?|"
    r"\b(ufw\s+disable|iptables\s+-P\s+INPUT\s+DROP|"
    r"iptables\s+-F|nft\s+flush\s+ruleset)\b|"
    r"\bsudo\b"
    r")",
    re.IGNORECASE,
)


def risk_tier_for_command(
    classification: CommandClassification,
    argv: list[str] | tuple[str, ...],
    *,
    shell_policy: str | ShellPolicyMode = ShellPolicyMode.STRICT,
) -> RiskTier:
    """Map a prepared command to a harness risk tier."""
    argv_l = [str(a) for a in argv]
    host = str(shell_policy) in {ShellPolicyMode.HOST.value, "host"}

    # Hard confirm always wins
    high, _ = is_high_risk_command(argv_l)
    if high or classification.category is CommandClass.HOST_HIGH_RISK:
        return RiskTier.HARD_CONFIRM
    if classification.category is CommandClass.HOST_PRIVILEGE:
        return RiskTier.HARD_CONFIRM

    cat = classification.category

    # Coding / strict: inspection-ish validation → AUTO; else EXPLAIN (confirm layer elsewhere)
    if not host:
        if cat in {
            CommandClass.VALIDATION,
            CommandClass.READ_ONLY_INSPECTION,
            CommandClass.BUILD,
        }:
            return RiskTier.AUTO
        if cat in {
            CommandClass.BLOCKED_NETWORK,
            CommandClass.BLOCKED_INSTALL,
            CommandClass.BLOCKED_PRIVILEGE,
            CommandClass.BLOCKED_DOCKER,
            CommandClass.BLOCKED_GIT_MUTATION,
            CommandClass.BLOCKED_FILESYSTEM_MUTATION,
            CommandClass.BLOCKED_SHELL,
            CommandClass.BLOCKED_INTERPRETER,
            CommandClass.BLOCKED_UNKNOWN,
        }:
            # Blocked path — still tag as explain for reporting; permission will BLOCK
            return RiskTier.EXPLAIN_EXECUTE
        return RiskTier.EXPLAIN_EXECUTE

    # Host policy
    if cat is CommandClass.HOST_INSPECTION:
        return RiskTier.AUTO
    if cat is CommandClass.VALIDATION:
        return RiskTier.AUTO
    if cat is CommandClass.READ_ONLY_INSPECTION:
        return RiskTier.AUTO
    if cat is CommandClass.BUILD:
        return RiskTier.AUTO

    if cat in {
        CommandClass.HOST_INSTALL,
        CommandClass.HOST_DOCKER,
        CommandClass.HOST_FS_MUTATION,
        CommandClass.HOST_GIT,
        CommandClass.HOST_NETWORK,
        CommandClass.HOST_GENERAL,
    }:
        return RiskTier.EXPLAIN_EXECUTE

    if cat is CommandClass.HOST_SHELL:
        return _tier_for_shell_argv(argv_l)

    # Fallback: finer argv inspection
    return _tier_for_host_argv(argv_l)


def _tier_for_host_argv(argv: list[str]) -> RiskTier:
    if not argv:
        return RiskTier.EXPLAIN_EXECUTE
    exe = Path(argv[0]).name.lower()
    args = argv[1:]

    if _HARD_CONFIRM_PAYLOAD_RE.search(" ".join(argv)):
        return RiskTier.HARD_CONFIRM

    if exe in _AUTO_EXECS:
        # journalctl --vacuum is destructive
        if exe == "journalctl" and any(
            a.startswith("--vacuum") or a in {"--rotate"} for a in args
        ):
            return RiskTier.EXPLAIN_EXECUTE
        return RiskTier.AUTO

    if exe in {"systemctl"}:
        sub = args[0] if args else ""
        if sub in _AUTO_SYSTEMCTL_SUBS:
            return RiskTier.AUTO
        if sub in _EXPLAIN_SYSTEMCTL_SUBS:
            return RiskTier.EXPLAIN_EXECUTE
        return RiskTier.EXPLAIN_EXECUTE

    if exe in {"docker", "podman"}:
        sub = args[0] if args else ""
        if sub in _AUTO_DOCKER_SUBS:
            return RiskTier.AUTO
        if sub == "compose" and len(args) > 1 and args[1] in {
            "ps",
            "logs",
            "config",
            "version",
        }:
            return RiskTier.AUTO
        return RiskTier.EXPLAIN_EXECUTE

    if exe == "git":
        from xsimon.command_policy import GIT_READONLY_SUBCOMMANDS

        if args and args[0] in GIT_READONLY_SUBCOMMANDS:
            return RiskTier.AUTO
        return RiskTier.EXPLAIN_EXECUTE

    if exe in {"bash", "sh", "dash", "zsh", "fish"}:
        return _tier_for_shell_argv(argv)

    return RiskTier.EXPLAIN_EXECUTE


def _tier_for_shell_argv(argv: list[str]) -> RiskTier:
    payload = _shell_payload(argv) or " ".join(argv[1:])
    if not payload.strip():
        return RiskTier.EXPLAIN_EXECUTE
    if _HARD_CONFIRM_PAYLOAD_RE.search(payload) or is_high_risk_command(argv)[0]:
        return RiskTier.HARD_CONFIRM
    # Single simple inspect command (optional chaining with && of inspect-only is rare)
    first = payload.strip().split("&&")[0].split("|")[0].strip()
    if _AUTO_PAYLOAD_RE.match(first) and not re.search(
        r"\b(rm|mv|cp|chmod|chown|install|apt|pip|npm|systemctl\s+(start|stop|restart)|"
        r"docker\s+(run|rm|stop|start|compose\s+up|compose\s+down))\b",
        first,
        re.I,
    ):
        return RiskTier.AUTO
    return RiskTier.EXPLAIN_EXECUTE


def risk_tier_for_mutation(operation: str) -> RiskTier:
    """File mutations always explain-and-execute (never silent)."""
    _ = operation
    return RiskTier.EXPLAIN_EXECUTE


def permission_mode_for_tier(
    tier: RiskTier,
    *,
    hard_confirm: bool = True,
    profile_operator: bool = False,
) -> str:
    """Return PermissionMode value string for this tier.

    hard_confirm=False (YOLO) → HARD_CONFIRM becomes AUTO.
    Coding profile uses its own policy; this is for operator host path.
    """
    if tier is RiskTier.AUTO:
        return "AUTO"
    if tier is RiskTier.EXPLAIN_EXECUTE:
        return "AUTO" if profile_operator else "CONFIRM"
    # HARD_CONFIRM
    if not hard_confirm:
        return "AUTO"
    return "CONFIRM"


def tier_label(tier: RiskTier) -> str:
    return {
        RiskTier.AUTO: "auto (inspection)",
        RiskTier.EXPLAIN_EXECUTE: "explain-and-execute",
        RiskTier.HARD_CONFIRM: "hard-confirm",
    }[tier]
