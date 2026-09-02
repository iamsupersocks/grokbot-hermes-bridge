"""Gateway configuration, loaded from the runtime environment.

Fail-closed: the gateway refuses to serve when the dedicated runtime secret
``GROKBOT_LANES_SECRET`` is absent, too short, or a known placeholder.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Tuple

from ..lanes import parse_project_aliases, parse_project_titles, parse_repos, parse_wrapper_sources
from .security import MIN_SECRET_LEN

__all__ = [
    "GatewayConfig",
    "load_config",
    "DEFAULT_SECRET_VAR",
    "REQUEST_TIMEOUT_MARGIN_SECONDS",
]

DEFAULT_SECRET_VAR = "GROKBOT_LANES_SECRET"  # pragma: allowlist secret
REQUEST_TIMEOUT_MARGIN_SECONDS = 10.0

_INSECURE_PLACEHOLDERS = {
    "changeme",
    "change-me",
    "changeme123",
    "replaceme",
    "your_secret_here",
    "secret",
    "lanes",
    "grokbot-lanes-secret",
}

_HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,253})$")
_ORIGIN_RE = re.compile(r"^https?://[a-z0-9]([a-z0-9.-]{0,253})(:\d{1,5})?$")
_PATH_RE = re.compile(r"^/[A-Za-z0-9/_-]{0,127}$")
_SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_PUBLIC_BASE_RE = re.compile(r"^https://[a-z0-9]([a-z0-9.-]{0,253})(:\d{1,5})?$")

_INT_BOUNDS = {
    "max_payload_bytes": (1024, 16_777_216),
    "rate_max_requests": (1, 100_000),
    "max_concurrent": (1, 1024),
}
_FLOAT_BOUNDS = {
    "rate_window_seconds": (0.1, 3600.0),
    "request_timeout_seconds": (1.0, 300.0),
    "lanes_timeout_seconds": (1.0, 180.0),
}


def _int_env(env: Mapping[str, str], name: str, default: int, bounds: tuple) -> int:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    lo, hi = bounds
    return max(lo, min(hi, val))


def _float_env(env: Mapping[str, str], name: str, default: float, bounds: tuple) -> float:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        val = float(raw)
    except (ValueError, OverflowError):
        return default
    if val != val or val in (float("inf"), float("-inf")):
        return default
    lo, hi = bounds
    return max(lo, min(hi, val))


def _hosts_env(env: Mapping[str, str], name: str, default: List[str]) -> List[str]:
    raw = env.get(name)
    if not raw:
        return list(default)
    out = []
    for h in raw.split(","):
        h = h.strip().lower()
        if h and _HOST_RE.match(h):
            out.append(h)
    return out or list(default)


def _origins_env(env: Mapping[str, str], name: str) -> List[str]:
    raw = env.get(name)
    if not raw:
        return []
    out = []
    for o in raw.split(","):
        o = o.strip().lower().rstrip("/")
        if o and _ORIGIN_RE.match(o):
            out.append(o)
    return out


@dataclass
class GatewayConfig:
    secret: Optional[str] = None
    secret_configured: bool = False
    allowed_hosts: List[str] = field(default_factory=lambda: ["localhost", "127.0.0.1"])
    allowed_origins: List[str] = field(default_factory=list)
    max_payload_bytes: int = 1_048_576
    rate_max_requests: int = 60
    rate_window_seconds: float = 60.0
    max_concurrent: int = 8
    request_timeout_seconds: float = 70.0
    mcp_path: str = "/mcp"
    service_name: str = "vikunja-lanes"
    public_base_url: Optional[str] = None
    oauth_clients_file: str = "~/.config/grokbot-vikunja-lanes/oauth-clients.json"
    cockpit_bin: Optional[str] = None
    project_aliases: List[str] = field(default_factory=list)
    project_titles: Dict[str, str] = field(default_factory=dict)
    repos: Dict[str, str] = field(default_factory=dict)
    wrapper_sources: Tuple[str, ...] = ()
    state_file: Optional[str] = None
    lanes_timeout_seconds: float = 60.0

    @property
    def ready(self) -> bool:
        return self.secret_configured and self.public_base_url is not None


def _is_placeholder(secret: str) -> bool:
    return secret.strip().lower() in _INSECURE_PLACEHOLDERS


def load_config(
    *,
    secret: Optional[str] = None,
    secret_var: str = DEFAULT_SECRET_VAR,
    environ: Optional[Mapping[str, str]] = None,
) -> GatewayConfig:
    env: Mapping[str, str] = environ if environ is not None else os.environ
    cfg = GatewayConfig()

    raw_secret = secret if secret is not None else env.get(secret_var)
    if raw_secret is None or raw_secret.strip() == "":
        cfg.secret = None
        cfg.secret_configured = False
    else:
        stripped = raw_secret.strip()
        if _is_placeholder(stripped) or len(stripped) < MIN_SECRET_LEN:
            cfg.secret = None
            cfg.secret_configured = False
        else:
            cfg.secret = stripped
            cfg.secret_configured = True

    cfg.allowed_hosts = _hosts_env(env, "GROKBOT_LANES_ALLOWED_HOSTS", cfg.allowed_hosts)
    cfg.allowed_origins = _origins_env(env, "GROKBOT_LANES_ALLOWED_ORIGINS")
    cfg.max_payload_bytes = _int_env(
        env, "GROKBOT_LANES_MAX_PAYLOAD_BYTES", cfg.max_payload_bytes, _INT_BOUNDS["max_payload_bytes"]
    )
    cfg.rate_max_requests = _int_env(
        env, "GROKBOT_LANES_MAX_REQUESTS", cfg.rate_max_requests, _INT_BOUNDS["rate_max_requests"]
    )
    cfg.rate_window_seconds = _float_env(
        env, "GROKBOT_LANES_RATE_WINDOW_SECONDS", cfg.rate_window_seconds, _FLOAT_BOUNDS["rate_window_seconds"]
    )
    cfg.max_concurrent = _int_env(
        env, "GROKBOT_LANES_MAX_CONCURRENT", cfg.max_concurrent, _INT_BOUNDS["max_concurrent"]
    )
    cfg.request_timeout_seconds = _float_env(
        env,
        "GROKBOT_LANES_REQUEST_TIMEOUT_SECONDS",
        cfg.request_timeout_seconds,
        _FLOAT_BOUNDS["request_timeout_seconds"],
    )

    raw_path = env.get("GROKBOT_LANES_PATH", cfg.mcp_path)
    cfg.mcp_path = raw_path if _PATH_RE.match(raw_path or "") else "/mcp"

    raw_service = env.get("GROKBOT_LANES_SERVICE_NAME", cfg.service_name)
    cfg.service_name = raw_service if _SERVICE_RE.match(raw_service or "") else "vikunja-lanes"

    raw_public_base = (env.get("GROKBOT_LANES_PUBLIC_BASE_URL") or "").strip().lower().rstrip("/")
    cfg.public_base_url = raw_public_base if _PUBLIC_BASE_RE.match(raw_public_base) else None
    raw_clients_file = (env.get("GROKBOT_LANES_OAUTH_CLIENTS_FILE") or cfg.oauth_clients_file).strip()
    cfg.oauth_clients_file = raw_clients_file if raw_clients_file else cfg.oauth_clients_file

    raw_bin = (env.get("GROKBOT_LANES_PLANKA_BUILD") or "").strip()
    cfg.cockpit_bin = raw_bin if raw_bin.startswith("/") else None
    cfg.project_aliases = parse_project_aliases(env.get("GROKBOT_LANES_PROJECTS"))
    cfg.project_titles = parse_project_titles(env.get("GROKBOT_LANES_PROJECT_TITLES"))
    cfg.repos = parse_repos(env.get("GROKBOT_LANES_REPOS"))
    cfg.wrapper_sources = parse_wrapper_sources(env.get("GROKBOT_LANES_WRAPPER_SOURCES"))
    raw_state = (env.get("GROKBOT_LANES_STATE_FILE") or "").strip()
    cfg.state_file = raw_state if raw_state.startswith("/") else None
    cfg.lanes_timeout_seconds = _float_env(
        env,
        "GROKBOT_LANES_TIMEOUT_SECONDS",
        cfg.lanes_timeout_seconds,
        _FLOAT_BOUNDS["lanes_timeout_seconds"],
    )

    floor = cfg.lanes_timeout_seconds + REQUEST_TIMEOUT_MARGIN_SECONDS
    if cfg.request_timeout_seconds < floor:
        cfg.request_timeout_seconds = floor

    return cfg
