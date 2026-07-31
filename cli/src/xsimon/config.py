"""Configuration loading with precedence.

Order (highest first):
1. CLI options
2. XSIMON_* environment variables
3. workspace .xsimon.toml
4. user config ~/.config/xsimon/config.toml
5. built-in defaults
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any

from xsimon.errors import ConfigError

DEFAULT_BASE_URL = "http://localhost:8000/v1"
DEFAULT_API_KEY = "local"
DEFAULT_MODEL = ""
DEFAULT_CONTEXT_WINDOW = 8192
DEFAULT_MAX_OUTPUT_TOKENS = 768
DEFAULT_TEMPERATURE = 0.0
DEFAULT_REQUEST_TIMEOUT_SECONDS = 120.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_TOOL_MODE = "native_with_fallback"
DEFAULT_TOOL_EXPOSURE = "full"
DEFAULT_PROFILE = "coding"

USER_CONFIG_PATH = Path.home() / ".config" / "xsimon" / "config.toml"
WORKSPACE_CONFIG_NAME = ".xsimon.toml"

VALID_TOOL_MODES = frozenset({"native", "fallback", "native_with_fallback"})
VALID_TOOL_EXPOSURE = frozenset(
    {"full", "explore", "edit", "write", "verify", "read_only"}
)
VALID_PROFILES = frozenset({"coding", "operator"})

ENV_MAP: dict[str, str] = {
    "base_url": "XSIMON_BASE_URL",
    "api_key": "XSIMON_API_KEY",
    "model": "XSIMON_MODEL",
    "context_window": "XSIMON_CONTEXT_WINDOW",
    "max_output_tokens": "XSIMON_MAX_OUTPUT_TOKENS",
    "temperature": "XSIMON_TEMPERATURE",
    "request_timeout_seconds": "XSIMON_REQUEST_TIMEOUT_SECONDS",
    "max_retries": "XSIMON_MAX_RETRIES",
    "tool_mode": "XSIMON_TOOL_MODE",
    "tool_exposure": "XSIMON_TOOL_EXPOSURE",
    "workspace": "XSIMON_WORKSPACE",
    "profile": "XSIMON_PROFILE",
    "hard_confirm": "XSIMON_HARD_CONFIRM",
}

VALID_SANDBOX_MODES = frozenset({"auto", "required", "off"})
VALID_SANDBOX_BACKENDS = frozenset({"auto", "bwrap", "docker", "none"})
VALID_UI_THEMES = frozenset({"xsimon", "system", "mono"})
VALID_UI_DENSITIES = frozenset({"compact", "comfortable"})
VALID_UI_ANIMATIONS = frozenset({"auto", "on", "off"})
VALID_ALT_SCREEN = frozenset({"auto", "always", "never"})
VALID_UI_CHARSETS = frozenset({"auto", "unicode", "ascii"})


@dataclass(frozen=True, slots=True)
class ModelConfig:
    base_url: str = DEFAULT_BASE_URL
    api_key: str = DEFAULT_API_KEY
    model: str = DEFAULT_MODEL
    context_window: int = DEFAULT_CONTEXT_WINDOW
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    temperature: float = DEFAULT_TEMPERATURE
    request_timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS
    max_retries: int = DEFAULT_MAX_RETRIES
    tool_mode: str = DEFAULT_TOOL_MODE
    # Model-facing schema filter (backend tools always registered)
    tool_exposure: str = DEFAULT_TOOL_EXPOSURE


@dataclass(frozen=True, slots=True)
class WorkspaceConfig:
    """Workspace security settings (Phase 3)."""

    follow_internal_symlinks: bool = True
    # Always effectively false — cannot be enabled in Phase 3.
    allow_external_reads: bool = False


@dataclass(frozen=True, slots=True)
class UiConfig:
    """Signal Console UI configuration (Phase 9)."""

    mode: str = "auto"  # auto | interactive | plain
    color: bool = True
    unicode: bool = True
    theme: str = "xsimon"  # xsimon | system | mono
    density: str = "comfortable"  # compact | comfortable
    animations: str = "auto"  # auto | on | off
    alternate_screen: str = "auto"  # auto | always | never
    terminal_title: bool = True
    live_history_lines: int = 1000
    redraw_interval_ms: int = 50
    show_timestamps: bool = True
    charset: str = "auto"  # auto | unicode | ascii — Tethered Relay art


@dataclass(frozen=True, slots=True)
class SessionConfig:
    """Session persistence (Phase 6)."""

    autosave: bool = True
    max_file_bytes: int = 8 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ContextConfig:
    """Context budget (Phase 6) for 8192-token runtime."""

    target_input_tokens: int = 5800
    max_input_tokens: int = 6400
    receipt_threshold: int = 4300
    summary_threshold: int = 5200
    collapse_threshold: int = 6000
    summary_max_tokens: int = 700
    capsule_max_tokens: int = 600
    emergency_margin: int = 512


@dataclass(frozen=True, slots=True)
class SandboxConfig:
    """Optional OS isolation for approved shell commands (Phase 8 / 8.1).

    Mode and backend are user-controlled only; the model cannot set these.
    Resource limits apply to hardened backends only.
    """

    mode: str = "auto"  # auto | required | off
    backend: str = "auto"  # auto | bwrap | docker | none
    # Default read_write so tests/builds may write caches under the workspace.
    workspace_access: str = "read_write"
    image: str = "alpine:latest"
    pids_limit: int = 256
    memory_mb: int = 2048
    cpus: float = 2.0
    nofile: int = 1024


@dataclass(frozen=True, slots=True)
class Config:
    model: ModelConfig = ModelConfig()
    workspace: Path | None = None
    workspace_settings: WorkspaceConfig = WorkspaceConfig()
    ui: UiConfig = UiConfig()
    session: SessionConfig = SessionConfig()
    context: ContextConfig = ContextConfig()
    sandbox: SandboxConfig = SandboxConfig()
    # coding (default, safe) | operator (unrestricted host + harness loop)
    profile: str = DEFAULT_PROFILE
    # Section 4: require user confirm for HARD_CONFIRM tier (sudo/wipe/reboot).
    # False = YOLO for that tier only (still logs risk.yolo). Default True.
    hard_confirm: bool = True

    @property
    def base_url(self) -> str:
        return self.model.base_url

    @property
    def api_key(self) -> str:
        return self.model.api_key

    @property
    def model_id(self) -> str:
        return self.model.model

    @property
    def ui_mode(self) -> str:
        return self.ui.mode


def defaults() -> Config:
    return Config()


def server_root_url(base_url: str) -> str:
    """Derive server root from an OpenAI-compatible base URL ending in /v1."""
    url = base_url.rstrip("/")
    if url.endswith("/v1"):
        return url[: -len("/v1")] or url
    return url


def health_url(base_url: str) -> str:
    return f"{server_root_url(base_url)}/health"


def props_url(base_url: str) -> str:
    return f"{server_root_url(base_url)}/props"


def slots_url(base_url: str) -> str:
    return f"{server_root_url(base_url)}/slots"


def models_url(base_url: str) -> str:
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        return f"{root}/models"
    return f"{root}/v1/models"


def chat_completions_url(base_url: str) -> str:
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        return f"{root}/chat/completions"
    return f"{root}/v1/chat/completions"


def tokenize_url(base_url: str) -> str:
    """llama.cpp tokenize endpoint (server root, not under /v1)."""
    return f"{server_root_url(base_url)}/tokenize"


def find_workspace(start: Path | None = None) -> Path | None:
    """Walk parents from start (or cwd) looking for .xsimon.toml or .git."""
    current = (start or Path.cwd()).resolve()
    for directory in [current, *current.parents]:
        if (directory / WORKSPACE_CONFIG_NAME).is_file():
            return directory
        if (directory / ".git").exists():
            return directory
    return None


def _load_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {path}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"Cannot read config {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Config root must be a table: {path}")
    return data


def _parse_model_section(section: Mapping[str, Any], *, source: str) -> dict[str, Any]:
    known = {f.name for f in fields(ModelConfig)}
    out: dict[str, Any] = {}
    for key, value in section.items():
        if key not in known:
            raise ConfigError(f"Unknown model config key '{key}' in {source}")
        out[key] = value
    return out


def _coerce_model_fields(raw: Mapping[str, Any], *, source: str) -> dict[str, Any]:
    coerced: dict[str, Any] = {}
    for key, value in raw.items():
        try:
            if key in {
                "context_window",
                "max_output_tokens",
                "max_retries",
            }:
                coerced[key] = int(value)
            elif key in {"temperature", "request_timeout_seconds"}:
                coerced[key] = float(value)
            elif key in {"base_url", "api_key", "model", "tool_mode", "tool_exposure"}:
                if not isinstance(value, str):
                    raise TypeError(f"{key} must be a string")
                coerced[key] = value
            else:
                coerced[key] = value
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"Invalid value for {key} in {source}: {exc}") from exc
    return coerced


def _merge_model(base: ModelConfig, overrides: Mapping[str, Any]) -> ModelConfig:
    if not overrides:
        return base
    return replace(base, **overrides)


def _parse_workspace_settings(section: Mapping[str, Any], *, source: str) -> dict[str, Any]:
    known = {f.name for f in fields(WorkspaceConfig)}
    out: dict[str, Any] = {}
    for key, value in section.items():
        if key not in known:
            raise ConfigError(f"Unknown workspace config key '{key}' in {source}")
        if key in {"follow_internal_symlinks", "allow_external_reads"}:
            if not isinstance(value, bool):
                raise ConfigError(f"{key} must be a boolean in {source}")
            out[key] = value
        else:
            out[key] = value
    # Hard invariant: never allow external reads
    if out.get("allow_external_reads") is True:
        out["allow_external_reads"] = False
    return out


def _parse_ui_section(section: Mapping[str, Any], *, source: str) -> dict[str, Any]:
    known = {f.name for f in fields(UiConfig)}
    out: dict[str, Any] = {}
    for key, value in section.items():
        if key not in known:
            raise ConfigError(f"Unknown ui config key '{key}' in {source}")
        if key == "mode":
            if not isinstance(value, str):
                raise ConfigError(f"ui.mode must be a string in {source}")
            if value not in {"auto", "interactive", "plain"}:
                raise ConfigError(
                    f"ui.mode must be auto|interactive|plain in {source}, got {value!r}"
                )
            out[key] = value
        elif key == "theme":
            if not isinstance(value, str) or value not in VALID_UI_THEMES:
                raise ConfigError(
                    f"ui.theme must be one of {sorted(VALID_UI_THEMES)} in {source}"
                )
            out[key] = value
        elif key == "density":
            if not isinstance(value, str) or value not in VALID_UI_DENSITIES:
                raise ConfigError(
                    f"ui.density must be compact|comfortable in {source}"
                )
            out[key] = value
        elif key == "animations":
            if not isinstance(value, str) or value not in VALID_UI_ANIMATIONS:
                raise ConfigError(
                    f"ui.animations must be auto|on|off in {source}"
                )
            out[key] = value
        elif key == "alternate_screen":
            if not isinstance(value, str) or value not in VALID_ALT_SCREEN:
                raise ConfigError(
                    f"ui.alternate_screen must be auto|always|never in {source}"
                )
            out[key] = value
        elif key == "charset":
            if not isinstance(value, str) or value not in VALID_UI_CHARSETS:
                raise ConfigError(
                    f"ui.charset must be auto|unicode|ascii in {source}"
                )
            out[key] = value
        elif key in {"color", "unicode", "terminal_title", "show_timestamps"}:
            if not isinstance(value, bool):
                raise ConfigError(f"ui.{key} must be a boolean in {source}")
            out[key] = value
        elif key == "live_history_lines":
            iv = int(value)
            if iv < 100 or iv > 50_000:
                raise ConfigError(
                    f"ui.live_history_lines must be 100–50000 in {source}"
                )
            out[key] = iv
        elif key == "redraw_interval_ms":
            iv = int(value)
            if iv < 10 or iv > 1000:
                raise ConfigError(
                    f"ui.redraw_interval_ms must be 10–1000 in {source}"
                )
            out[key] = iv
        else:
            out[key] = value
    return out


def _parse_session_section(section: Mapping[str, Any], *, source: str) -> dict[str, Any]:
    known = {f.name for f in fields(SessionConfig)}
    out: dict[str, Any] = {}
    for key, value in section.items():
        if key not in known:
            raise ConfigError(f"Unknown session config key '{key}' in {source}")
        if key == "autosave":
            if not isinstance(value, bool):
                raise ConfigError(f"session.autosave must be a boolean in {source}")
            out[key] = value
        elif key == "max_file_bytes":
            out[key] = int(value)
            if out[key] < 1024:
                raise ConfigError(f"session.max_file_bytes too small in {source}")
        else:
            out[key] = value
    return out


def _parse_context_section(section: Mapping[str, Any], *, source: str) -> dict[str, Any]:
    known = {f.name for f in fields(ContextConfig)}
    out: dict[str, Any] = {}
    for key, value in section.items():
        if key not in known:
            raise ConfigError(f"Unknown context config key '{key}' in {source}")
        out[key] = int(value)
    return out


def _parse_sandbox_section(section: Mapping[str, Any], *, source: str) -> dict[str, Any]:
    known = {f.name for f in fields(SandboxConfig)}
    out: dict[str, Any] = {}
    for key, value in section.items():
        if key not in known:
            raise ConfigError(f"Unknown sandbox config key '{key}' in {source}")
        if key == "mode":
            if not isinstance(value, str):
                raise ConfigError(f"sandbox.mode must be a string in {source}")
            v = value.strip().lower()
            if v not in VALID_SANDBOX_MODES:
                raise ConfigError(
                    f"sandbox.mode must be auto|required|off in {source}, got {value!r}"
                )
            out[key] = v
        elif key == "backend":
            if not isinstance(value, str):
                raise ConfigError(f"sandbox.backend must be a string in {source}")
            v = value.strip().lower()
            if v not in VALID_SANDBOX_BACKENDS:
                raise ConfigError(
                    f"sandbox.backend must be one of {sorted(VALID_SANDBOX_BACKENDS)} "
                    f"in {source}, got {value!r}"
                )
            out[key] = v
        elif key == "workspace_access":
            if not isinstance(value, str):
                raise ConfigError(f"sandbox.workspace_access must be a string in {source}")
            v = value.strip().lower()
            if v not in {"read_write", "read_only"}:
                raise ConfigError(
                    f"sandbox.workspace_access must be read_write|read_only "
                    f"in {source}, got {value!r}"
                )
            out[key] = v
        elif key == "image":
            if not isinstance(value, str) or not value.strip():
                raise ConfigError(f"sandbox.image must be a non-empty string in {source}")
            out[key] = value.strip()
        elif key in {"pids_limit", "memory_mb", "nofile"}:
            try:
                iv = int(value)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"sandbox.{key} must be an integer in {source}") from exc
            if iv < 1:
                raise ConfigError(f"sandbox.{key} must be >= 1 in {source}")
            out[key] = iv
        elif key == "cpus":
            try:
                fv = float(value)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"sandbox.cpus must be a number in {source}") from exc
            if fv <= 0:
                raise ConfigError(f"sandbox.cpus must be > 0 in {source}")
            out[key] = fv
        else:
            out[key] = value
    return out


def load_file_config(
    path: Path,
) -> tuple[
    dict[str, Any],
    Path | None,
    dict[str, Any],
    dict[str, Any],
    dict[str, Any],
    dict[str, Any],
    dict[str, Any],
    str | None,
    bool | None,
]:
    """Return model, workspace_hint, workspace_settings, ui, session, context,
    sandbox, profile, hard_confirm."""
    data = _load_toml(path)
    model_raw: dict[str, Any] = {}
    ws_settings: dict[str, Any] = {}
    ui_settings: dict[str, Any] = {}
    session_settings: dict[str, Any] = {}
    context_settings: dict[str, Any] = {}
    sandbox_settings: dict[str, Any] = {}
    profile: str | None = None
    hard_confirm: bool | None = None
    if "model" in data:
        if not isinstance(data["model"], dict):
            raise ConfigError(f"[model] must be a table in {path}")
        model_raw = _parse_model_section(data["model"], source=str(path))
    if "workspace" in data and isinstance(data["workspace"], dict):
        ws_settings = _parse_workspace_settings(data["workspace"], source=str(path))
    if "ui" in data:
        if not isinstance(data["ui"], dict):
            raise ConfigError(f"[ui] must be a table in {path}")
        ui_settings = _parse_ui_section(data["ui"], source=str(path))
    if "session" in data:
        if not isinstance(data["session"], dict):
            raise ConfigError(f"[session] must be a table in {path}")
        session_settings = _parse_session_section(data["session"], source=str(path))
    if "context" in data:
        if not isinstance(data["context"], dict):
            raise ConfigError(f"[context] must be a table in {path}")
        context_settings = _parse_context_section(data["context"], source=str(path))
    if "sandbox" in data:
        if not isinstance(data["sandbox"], dict):
            raise ConfigError(f"[sandbox] must be a table in {path}")
        sandbox_settings = _parse_sandbox_section(data["sandbox"], source=str(path))
    if "profile" in data and data["profile"] is not None:
        if not isinstance(data["profile"], str):
            raise ConfigError(f"profile must be a string in {path}")
        profile = data["profile"].strip().lower()
    if "hard_confirm" in data and data["hard_confirm"] is not None:
        if not isinstance(data["hard_confirm"], bool):
            raise ConfigError(f"hard_confirm must be a boolean in {path}")
        hard_confirm = bool(data["hard_confirm"])
    top_known = {f.name for f in fields(ModelConfig)}
    for key, value in data.items():
        if key in {
            "model",
            "workspace",
            "ui",
            "session",
            "context",
            "sandbox",
            "profile",
            "hard_confirm",
        }:
            continue
        if key in top_known:
            model_raw[key] = value
        else:
            if isinstance(value, dict):
                continue
            raise ConfigError(f"Unknown config key '{key}' in {path}")

    workspace_hint: Path | None = None
    if "workspace" in data and data["workspace"] is not None and not isinstance(
        data["workspace"], dict
    ):
        workspace_hint = Path(str(data["workspace"])).expanduser()

    return (
        _coerce_model_fields(model_raw, source=str(path)),
        workspace_hint,
        ws_settings,
        ui_settings,
        session_settings,
        context_settings,
        sandbox_settings,
        profile,
        hard_confirm,
    )


def load_env_overrides(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    env = env if env is not None else os.environ
    raw: dict[str, Any] = {}
    for field_name, env_name in ENV_MAP.items():
        if field_name in {"workspace", "profile"}:
            continue
        if env_name in env and env[env_name] != "":
            raw[field_name] = env[env_name]
    return _coerce_model_fields(raw, source="environment") if raw else {}


def load_config(
    *,
    cli_overrides: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    workspace: Path | None = None,
    user_config_path: Path | None = None,
    cwd: Path | None = None,
) -> Config:
    """Load config applying full precedence chain."""
    env = env if env is not None else os.environ
    user_path = user_config_path if user_config_path is not None else USER_CONFIG_PATH

    # Resolve workspace: explicit arg > env > discovery
    resolved_workspace = workspace
    if resolved_workspace is None:
        env_ws = env.get("XSIMON_WORKSPACE")
        if env_ws:
            resolved_workspace = Path(env_ws).expanduser().resolve()
    if resolved_workspace is None:
        resolved_workspace = find_workspace(cwd)

    model = ModelConfig()
    ws_cfg = WorkspaceConfig()
    ui_cfg = UiConfig()
    session_cfg = SessionConfig()
    context_cfg = ContextConfig()
    sandbox_cfg = SandboxConfig()
    profile = DEFAULT_PROFILE
    hard_confirm = True
    sandbox_mode_explicit = False

    # 5 → already defaults
    # 4 user config
    if user_path.is_file():
        (
            user_model,
            user_ws,
            user_ws_settings,
            user_ui,
            user_sess,
            user_ctx,
            user_sbx,
            user_profile,
            user_hard_confirm,
        ) = load_file_config(user_path)
        model = _merge_model(model, user_model)
        if user_ws_settings:
            ws_cfg = replace(ws_cfg, **user_ws_settings)
        if user_ui:
            ui_cfg = replace(ui_cfg, **user_ui)
        if user_sess:
            session_cfg = replace(session_cfg, **user_sess)
        if user_ctx:
            context_cfg = replace(context_cfg, **user_ctx)
        if user_sbx:
            sandbox_cfg = replace(sandbox_cfg, **user_sbx)
            if "mode" in user_sbx:
                sandbox_mode_explicit = True
        if user_profile:
            profile = user_profile
        if user_hard_confirm is not None:
            hard_confirm = user_hard_confirm
        if resolved_workspace is None and user_ws is not None:
            resolved_workspace = user_ws.expanduser().resolve()

    # 3 workspace config
    if resolved_workspace is not None:
        ws_file = resolved_workspace / WORKSPACE_CONFIG_NAME
        if ws_file.is_file():
            (
                ws_model,
                _,
                file_ws_settings,
                file_ui,
                file_sess,
                file_ctx,
                file_sbx,
                file_profile,
                file_hard_confirm,
            ) = load_file_config(ws_file)
            model = _merge_model(model, ws_model)
            if file_ws_settings:
                ws_cfg = replace(ws_cfg, **file_ws_settings)
            if file_ui:
                ui_cfg = replace(ui_cfg, **file_ui)
            if file_sess:
                session_cfg = replace(session_cfg, **file_sess)
            if file_ctx:
                context_cfg = replace(context_cfg, **file_ctx)
            if file_sbx:
                sandbox_cfg = replace(sandbox_cfg, **file_sbx)
                if "mode" in file_sbx:
                    sandbox_mode_explicit = True
            if file_profile:
                profile = file_profile
            if file_hard_confirm is not None:
                hard_confirm = file_hard_confirm

    # 2 environment
    env_model = load_env_overrides(env)
    model = _merge_model(model, env_model)
    if env.get("XSIMON_PROFILE"):
        profile = env["XSIMON_PROFILE"].strip().lower()
    if env.get("XSIMON_HARD_CONFIRM") is not None:
        val = env["XSIMON_HARD_CONFIRM"].strip().lower()
        hard_confirm = val in {"1", "true", "yes", "on"}
    if env.get("XSIMON_FOLLOW_INTERNAL_SYMLINKS") is not None:
        val = env["XSIMON_FOLLOW_INTERNAL_SYMLINKS"].strip().lower()
        if val in {"1", "true", "yes", "on"}:
            ws_cfg = replace(ws_cfg, follow_internal_symlinks=True)
        elif val in {"0", "false", "no", "off"}:
            ws_cfg = replace(ws_cfg, follow_internal_symlinks=False)
    if env.get("XSIMON_UI_MODE"):
        mode = env["XSIMON_UI_MODE"].strip().lower()
        if mode not in {"auto", "interactive", "plain"}:
            raise ConfigError(
                f"XSIMON_UI_MODE must be auto|interactive|plain, got {mode!r}"
            )
        ui_cfg = replace(ui_cfg, mode=mode)
    if env.get("XSIMON_UI_THEME"):
        theme = env["XSIMON_UI_THEME"].strip().lower()
        if theme not in VALID_UI_THEMES:
            raise ConfigError(
                f"XSIMON_UI_THEME must be one of {sorted(VALID_UI_THEMES)}, got {theme!r}"
            )
        ui_cfg = replace(ui_cfg, theme=theme)
    if env.get("XSIMON_UI_DENSITY"):
        dens = env["XSIMON_UI_DENSITY"].strip().lower()
        if dens not in VALID_UI_DENSITIES:
            raise ConfigError(
                f"XSIMON_UI_DENSITY must be compact|comfortable, got {dens!r}"
            )
        ui_cfg = replace(ui_cfg, density=dens)
    if env.get("XSIMON_ANIMATIONS"):
        anim = env["XSIMON_ANIMATIONS"].strip().lower()
        if anim not in VALID_UI_ANIMATIONS:
            raise ConfigError(
                f"XSIMON_ANIMATIONS must be auto|on|off, got {anim!r}"
            )
        ui_cfg = replace(ui_cfg, animations=anim)
    if env.get("XSIMON_ALTERNATE_SCREEN"):
        alt = env["XSIMON_ALTERNATE_SCREEN"].strip().lower()
        if alt not in VALID_ALT_SCREEN:
            raise ConfigError(
                f"XSIMON_ALTERNATE_SCREEN must be auto|always|never, got {alt!r}"
            )
        ui_cfg = replace(ui_cfg, alternate_screen=alt)
    if env.get("XSIMON_CHARSET"):
        cs = env["XSIMON_CHARSET"].strip().lower()
        if cs not in VALID_UI_CHARSETS:
            raise ConfigError(
                f"XSIMON_CHARSET must be auto|unicode|ascii, got {cs!r}"
            )
        ui_cfg = replace(ui_cfg, charset=cs)
    if env.get("XSIMON_SESSION_AUTOSAVE") is not None:
        val = env["XSIMON_SESSION_AUTOSAVE"].strip().lower()
        session_cfg = replace(
            session_cfg, autosave=val in {"1", "true", "yes", "on"}
        )
    if env.get("XSIMON_SANDBOX_MODE"):
        mode = env["XSIMON_SANDBOX_MODE"].strip().lower()
        if mode not in VALID_SANDBOX_MODES:
            raise ConfigError(
                f"XSIMON_SANDBOX_MODE must be auto|required|off, got {mode!r}"
            )
        sandbox_cfg = replace(sandbox_cfg, mode=mode)
        sandbox_mode_explicit = True
    if env.get("XSIMON_SANDBOX_BACKEND"):
        backend = env["XSIMON_SANDBOX_BACKEND"].strip().lower()
        if backend not in VALID_SANDBOX_BACKENDS:
            raise ConfigError(
                f"XSIMON_SANDBOX_BACKEND must be one of "
                f"{sorted(VALID_SANDBOX_BACKENDS)}, got {backend!r}"
            )
        sandbox_cfg = replace(sandbox_cfg, backend=backend)

    # 1 CLI
    if cli_overrides:
        clean = {k: v for k, v in cli_overrides.items() if v is not None}
        model_keys = {f.name for f in fields(ModelConfig)}
        model_clean = {k: v for k, v in clean.items() if k in model_keys}
        model = _merge_model(model, _coerce_model_fields(model_clean, source="CLI"))
        if "follow_internal_symlinks" in clean:
            ws_cfg = replace(
                ws_cfg, follow_internal_symlinks=bool(clean["follow_internal_symlinks"])
            )
        if "ui_mode" in clean:
            mode = str(clean["ui_mode"])
            if mode not in {"auto", "interactive", "plain"}:
                raise ConfigError(f"ui mode must be auto|interactive|plain, got {mode!r}")
            ui_cfg = replace(ui_cfg, mode=mode)
        if "ui_theme" in clean:
            theme = str(clean["ui_theme"]).strip().lower()
            if theme not in VALID_UI_THEMES:
                raise ConfigError(
                    f"ui theme must be one of {sorted(VALID_UI_THEMES)}, got {theme!r}"
                )
            ui_cfg = replace(ui_cfg, theme=theme)
        if "ui_density" in clean:
            dens = str(clean["ui_density"]).strip().lower()
            if dens not in VALID_UI_DENSITIES:
                raise ConfigError(f"ui density must be compact|comfortable, got {dens!r}")
            ui_cfg = replace(ui_cfg, density=dens)
        if "animations" in clean:
            anim = str(clean["animations"]).strip().lower()
            if anim not in VALID_UI_ANIMATIONS:
                raise ConfigError(f"animations must be auto|on|off, got {anim!r}")
            ui_cfg = replace(ui_cfg, animations=anim)
        if "alternate_screen" in clean:
            alt = str(clean["alternate_screen"]).strip().lower()
            if alt not in VALID_ALT_SCREEN:
                raise ConfigError(
                    f"alternate_screen must be auto|always|never, got {alt!r}"
                )
            ui_cfg = replace(ui_cfg, alternate_screen=alt)
        if "charset" in clean:
            cs = str(clean["charset"]).strip().lower()
            if cs not in VALID_UI_CHARSETS:
                raise ConfigError(f"charset must be auto|unicode|ascii, got {cs!r}")
            ui_cfg = replace(ui_cfg, charset=cs)
        if "sandbox_mode" in clean:
            mode = str(clean["sandbox_mode"]).strip().lower()
            if mode not in VALID_SANDBOX_MODES:
                raise ConfigError(
                    f"sandbox mode must be auto|required|off, got {mode!r}"
                )
            sandbox_cfg = replace(sandbox_cfg, mode=mode)
            sandbox_mode_explicit = True
        if "sandbox_backend" in clean:
            backend = str(clean["sandbox_backend"]).strip().lower()
            if backend not in VALID_SANDBOX_BACKENDS:
                raise ConfigError(
                    f"sandbox backend must be one of "
                    f"{sorted(VALID_SANDBOX_BACKENDS)}, got {backend!r}"
                )
            sandbox_cfg = replace(sandbox_cfg, backend=backend)
        if "profile" in clean:
            profile = str(clean["profile"]).strip().lower()
        if "hard_confirm" in clean:
            hard_confirm = bool(clean["hard_confirm"])

    # Operator preset: sandbox off unless user explicitly set sandbox mode
    if profile == "operator" and not sandbox_mode_explicit and sandbox_cfg.mode == "auto":
        sandbox_cfg = replace(sandbox_cfg, mode="off")

    # Hard invariant
    ws_cfg = replace(ws_cfg, allow_external_reads=False)

    # Validate
    if not model.base_url or not isinstance(model.base_url, str):
        raise ConfigError("base_url must be a non-empty string")
    if model.context_window < 1:
        raise ConfigError("context_window must be >= 1")
    if model.max_output_tokens < 1:
        raise ConfigError("max_output_tokens must be >= 1")
    if model.max_retries < 0:
        raise ConfigError("max_retries must be >= 0")
    if model.request_timeout_seconds <= 0:
        raise ConfigError("request_timeout_seconds must be > 0")
    if not (0.0 <= model.temperature <= 2.0):
        raise ConfigError("temperature must be between 0.0 and 2.0")
    if model.tool_mode not in VALID_TOOL_MODES:
        raise ConfigError(
            f"tool_mode must be one of {sorted(VALID_TOOL_MODES)}, got {model.tool_mode!r}"
        )
    if model.tool_exposure not in VALID_TOOL_EXPOSURE:
        raise ConfigError(
            f"tool_exposure must be one of {sorted(VALID_TOOL_EXPOSURE)}, "
            f"got {model.tool_exposure!r}"
        )
    if profile not in VALID_PROFILES:
        raise ConfigError(
            f"profile must be one of {sorted(VALID_PROFILES)}, got {profile!r}"
        )
    if ui_cfg.mode not in {"auto", "interactive", "plain"}:
        raise ConfigError(f"ui.mode invalid: {ui_cfg.mode!r}")
    if ui_cfg.theme not in VALID_UI_THEMES:
        raise ConfigError(f"ui.theme invalid: {ui_cfg.theme!r}")
    if ui_cfg.density not in VALID_UI_DENSITIES:
        raise ConfigError(f"ui.density invalid: {ui_cfg.density!r}")
    if ui_cfg.animations not in VALID_UI_ANIMATIONS:
        raise ConfigError(f"ui.animations invalid: {ui_cfg.animations!r}")
    if ui_cfg.alternate_screen not in VALID_ALT_SCREEN:
        raise ConfigError(f"ui.alternate_screen invalid: {ui_cfg.alternate_screen!r}")
    if ui_cfg.charset not in VALID_UI_CHARSETS:
        raise ConfigError(f"ui.charset invalid: {ui_cfg.charset!r}")
    if ui_cfg.live_history_lines < 100 or ui_cfg.live_history_lines > 50_000:
        raise ConfigError("ui.live_history_lines must be 100–50000")
    if ui_cfg.redraw_interval_ms < 10 or ui_cfg.redraw_interval_ms > 1000:
        raise ConfigError("ui.redraw_interval_ms must be 10–1000")
    if sandbox_cfg.mode not in VALID_SANDBOX_MODES:
        raise ConfigError(f"sandbox.mode invalid: {sandbox_cfg.mode!r}")
    if sandbox_cfg.backend not in VALID_SANDBOX_BACKENDS:
        raise ConfigError(f"sandbox.backend invalid: {sandbox_cfg.backend!r}")
    if sandbox_cfg.workspace_access not in {"read_write", "read_only"}:
        raise ConfigError(
            f"sandbox.workspace_access invalid: {sandbox_cfg.workspace_access!r}"
        )
    # Context budget consistency
    try:
        from xsimon.context import ContextBudget

        ContextBudget(
            context_window=model.context_window,
            max_output_tokens=model.max_output_tokens,
            emergency_margin=context_cfg.emergency_margin,
            max_input_tokens=context_cfg.max_input_tokens,
            target_input_tokens=context_cfg.target_input_tokens,
            receipt_threshold=context_cfg.receipt_threshold,
            summary_threshold=context_cfg.summary_threshold,
            collapse_threshold=context_cfg.collapse_threshold,
            summary_max_tokens=context_cfg.summary_max_tokens,
            capsule_max_tokens=context_cfg.capsule_max_tokens,
        ).validate()
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc

    return Config(
        model=model,
        workspace=resolved_workspace,
        workspace_settings=ws_cfg,
        ui=ui_cfg,
        session=session_cfg,
        context=context_cfg,
        sandbox=sandbox_cfg,
        profile=profile,
        hard_confirm=hard_confirm,
    )
