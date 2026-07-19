"""Agent execution profiles: coding (safe default) vs operator (host power)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from xsimon.permissions import ActionCategory, PermissionMode


class AgentProfile(StrEnum):
    """User-selected execution profile."""

    CODING = "coding"
    OPERATOR = "operator"


VALID_PROFILES: frozenset[str] = frozenset(p.value for p in AgentProfile)

# Shell / command classification modes
SHELL_POLICY_STRICT = "strict"
SHELL_POLICY_HOST = "host"


def normalize_profile(value: str | AgentProfile | None) -> AgentProfile:
    if value is None or value == "":
        return AgentProfile.CODING
    if isinstance(value, AgentProfile):
        return value
    key = str(value).strip().lower().replace("-", "_")
    try:
        return AgentProfile(key)
    except ValueError as exc:
        raise ValueError(
            f"profile must be one of {sorted(VALID_PROFILES)}, got {value!r}"
        ) from exc


@dataclass(frozen=True, slots=True)
class ProfilePresets:
    """Resolved defaults applied when a profile is selected."""

    profile: AgentProfile
    shell_policy: str
    sandbox_mode: str | None  # None = do not override user/config
    max_rounds: int
    max_tool_calls: int
    max_no_progress_rounds: int
    max_wall_seconds: float
    max_shell_timeout: int
    permission_policy: dict[ActionCategory, PermissionMode]
    hard_block_categories: frozenset[ActionCategory]
    loop_controller: bool
    risk_banner: str | None


# Coding = today's safety defaults (explicit for documentation / tests).
_CODING_POLICY: dict[ActionCategory, PermissionMode] = {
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

_CODING_HARD_BLOCKS: frozenset[ActionCategory] = frozenset(
    {
        ActionCategory.DELETE,
        ActionCategory.NETWORK,
        ActionCategory.INSTALL,
        ActionCategory.DOCKER,
        ActionCategory.PRIVILEGE_ESCALATION,
        ActionCategory.SECRET_ACCESS,
    }
)

# Operator: full host trust; only secrets stay hard-blocked for file tools.
# Privilege escalation (sudo etc.) is CONFIRM, not hard block.
_OPERATOR_POLICY: dict[ActionCategory, PermissionMode] = {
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

_OPERATOR_HARD_BLOCKS: frozenset[ActionCategory] = frozenset(
    {
        ActionCategory.SECRET_ACCESS,
    }
)

OPERATOR_RISK_BANNER = (
    "OPERATOR PROFILE — unrestricted host shell. "
    "Commands can modify the machine, network, packages, and Docker. "
    "Only a short high-risk list requires confirmation."
)


def presets_for(profile: AgentProfile | str | None) -> ProfilePresets:
    p = normalize_profile(profile)
    if p is AgentProfile.OPERATOR:
        return ProfilePresets(
            profile=p,
            shell_policy=SHELL_POLICY_HOST,
            sandbox_mode="off",
            max_rounds=32,
            max_tool_calls=48,
            max_no_progress_rounds=6,
            max_wall_seconds=1800.0,
            max_shell_timeout=1800,
            permission_policy=dict(_OPERATOR_POLICY),
            hard_block_categories=_OPERATOR_HARD_BLOCKS,
            loop_controller=True,
            risk_banner=OPERATOR_RISK_BANNER,
        )
    return ProfilePresets(
        profile=AgentProfile.CODING,
        shell_policy=SHELL_POLICY_STRICT,
        sandbox_mode=None,
        max_rounds=8,
        max_tool_calls=12,
        max_no_progress_rounds=3,
        max_wall_seconds=300.0,
        max_shell_timeout=300,
        permission_policy=dict(_CODING_POLICY),
        hard_block_categories=_CODING_HARD_BLOCKS,
        loop_controller=False,
        risk_banner=None,
    )
