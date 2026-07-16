"""Central secret redaction for events, errors, logs, and model output."""

from __future__ import annotations

import os
import re
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any

# Exact / tokenized secret field names (case-insensitive).
_SECRET_FIELD_TOKENS = frozenset(
    {
        "authorization",
        "api_key",
        "apikey",
        "access_token",
        "refresh_token",
        "token",
        "secret",
        "password",
        "credential",
        "credentials",
        "cookie",
        "private_key",
        "privatekey",
        "passwd",
        "auth_token",
        "client_secret",
        "session_token",
    }
)

_PLACEHOLDERS = {
    "authorization": "<redacted:authorization>",
    "secret": "<redacted:secret>",
    "private-key": "<redacted:private-key>",
    "token": "<redacted:token>",
    "password": "<redacted:password>",
    "credential": "<redacted:credential>",
    "api_key": "<redacted:api_key>",
    "cookie": "<redacted:cookie>",
    "default": "<redacted:secret>",
}

# High-confidence value patterns
_BEARER_RE = re.compile(r"(?i)\b(bearer)\s+([A-Za-z0-9\-._~+/]+=*)")
_PRIVATE_KEY_RE = re.compile(
    (
        r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----.*?"
        r"-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
    ),
    re.DOTALL,
)
_AUTH_HEADER_RE = re.compile(
    r"(?i)(authorization\s*[:=]\s*)(['\"]?)([^'\"\s]+)(['\"]?)"
)
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:access_token|refresh_token|api_key|token|secret|password|key)=)([^&\s]+)"
)


def _field_is_secret(name: str) -> str | None:
    """Return placeholder kind if field name is secret-bearing, else None."""
    # Tokenize on non-alnum
    tokens = re.split(r"[^A-Za-z0-9]+", name.lower())
    tokens = [t for t in tokens if t]
    joined = "_".join(tokens)
    compact = "".join(tokens)

    if joined in _SECRET_FIELD_TOKENS or compact in _SECRET_FIELD_TOKENS:
        if "authorization" in tokens or joined == "authorization":
            return "authorization"
        if "password" in tokens or "passwd" in tokens:
            return "password"
        if "private" in tokens and "key" in tokens:
            return "private-key"
        if "cookie" in tokens:
            return "cookie"
        if "api" in tokens and "key" in tokens:
            return "api_key"
        if "token" in tokens:
            return "token"
        if "credential" in tokens:
            return "credential"
        return "secret"

    # Exact common names
    lower = name.lower()
    if lower in _SECRET_FIELD_TOKENS:
        return "secret"
    return None


def _env_secret_values() -> list[str]:
    """Collect high-confidence secret values from environment (for free-text scrub)."""
    keys = (
        "API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "XSIMON_API_KEY",
        "ACCESS_TOKEN",
        "REFRESH_TOKEN",
        "SECRET",
        "PASSWORD",
        "TOKEN",
        "AUTHORIZATION",
        "PRIVATE_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "GITHUB_TOKEN",
    )
    values: list[str] = []
    for k, v in os.environ.items():
        ku = k.upper()
        secret_markers = ("SECRET", "PASSWORD", "TOKEN", "API_KEY", "PRIVATE_KEY", "AUTHORIZATION")
        if any(s in ku for s in secret_markers):
            if v and len(v) >= 8:
                values.append(v)
        elif ku in keys and v and len(v) >= 4:
            values.append(v)
    # Prefer longer secrets first to avoid partial replacements
    values.sort(key=len, reverse=True)
    return values


def redact_string(text: str, *, extra_secrets: list[str] | None = None) -> str:
    """Redact high-confidence secret values from free text."""
    if not text or not isinstance(text, str):
        return text
    out = text

    out = _PRIVATE_KEY_RE.sub(_PLACEHOLDERS["private-key"], out)
    out = _BEARER_RE.sub(lambda m: f"{m.group(1)} {_PLACEHOLDERS['authorization']}", out)
    out = _AUTH_HEADER_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{_PLACEHOLDERS['authorization']}{m.group(4)}",
        out,
    )
    out = _QUERY_SECRET_RE.sub(lambda m: f"{m.group(1)}{_PLACEHOLDERS['secret']}", out)

    secrets = list(extra_secrets or [])
    secrets.extend(_env_secret_values())
    for secret in secrets:
        if secret and secret in out and len(secret) >= 4:
            out = out.replace(secret, _PLACEHOLDERS["secret"])
    return out


def redact(value: Any, *, extra_secrets: list[str] | None = None) -> Any:
    """Recursively redact structured data. Idempotent."""
    return _redact(value, extra_secrets=extra_secrets, _seen=set())


def _redact(value: Any, *, extra_secrets: list[str] | None, _seen: set[int]) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value

    if isinstance(value, Enum):
        return value.value if isinstance(value.value, (str, int, float, bool)) else str(value.value)

    if isinstance(value, str):
        return redact_string(value, extra_secrets=extra_secrets)

    if isinstance(value, bytes):
        try:
            decoded = value.decode("utf-8", errors="replace")
            return redact_string(decoded, extra_secrets=extra_secrets)
        except Exception:
            return _PLACEHOLDERS["default"]

    obj_id = id(value)
    if obj_id in _seen:
        return "<redacted:cycle>"
    if isinstance(value, (dict, list, tuple, set)) or is_dataclass(value):
        _seen.add(obj_id)

    if is_dataclass(value) and not isinstance(value, type):
        try:
            as_map = asdict(value)
        except Exception:
            as_map = {k: getattr(value, k) for k in getattr(value, "__dataclass_fields__", {})}
        return _redact(as_map, extra_secrets=extra_secrets, _seen=_seen)

    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            kind = _field_is_secret(key_str)
            if kind is not None:
                out[k] = _PLACEHOLDERS.get(kind, _PLACEHOLDERS["default"])
            else:
                out[k] = _redact(v, extra_secrets=extra_secrets, _seen=_seen)
        return out

    if isinstance(value, (list, tuple)):
        items = [_redact(v, extra_secrets=extra_secrets, _seen=_seen) for v in value]
        return type(value)(items) if not isinstance(value, list) else items

    if isinstance(value, set):
        return [_redact(v, extra_secrets=extra_secrets, _seen=_seen) for v in value]

    # Fallback: string form for unknown objects
    try:
        text = str(value)
    except Exception:
        return _PLACEHOLDERS["default"]
    return redact_string(text, extra_secrets=extra_secrets)


def redact_content_text(text: str) -> str:
    """Redact high-confidence credentials found inside ordinary source content."""
    return redact_string(text)
