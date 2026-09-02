"""Local stdio MCP configuration, loaded from the runtime environment.

Fail-closed: the server refuses to start unless the operator configured an
absolute ``planka-build`` path, a durable state file, project aliases, and
matching local-verify plus cockpit repo allowlists. No secret, OAuth,
hostname, or public URL is required or accepted.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional

from ..lanes import parse_project_aliases, parse_project_titles, parse_repos

__all__ = [
    "GatewayConfig",
    "load_config",
]

_SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

_INT_BOUNDS = {
    "max_payload_bytes": (1024, 16_777_216),
}
_FLOAT_BOUNDS = {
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


@dataclass
class GatewayConfig:
    service_name: str = "vikunja-lanes"
    max_payload_bytes: int = 1_048_576
    cockpit_bin: Optional[str] = None
    project_aliases: List[str] = field(default_factory=list)
    project_titles: Dict[str, str] = field(default_factory=dict)
    local_repos: Dict[str, str] = field(default_factory=dict)
    cockpit_repos: Dict[str, str] = field(default_factory=dict)
    repos: Dict[str, str] = field(default_factory=dict)
    state_file: Optional[str] = None
    lanes_timeout_seconds: float = 60.0

    @property
    def ready(self) -> bool:
        if not (
            self.cockpit_bin
            and self.state_file
            and self.project_aliases
            and self.local_repos
            and self.cockpit_repos
        ):
            return False
        return set(self.local_repos) == set(self.cockpit_repos)


def load_config(
    *,
    environ: Optional[Mapping[str, str]] = None,
) -> GatewayConfig:
    env: Mapping[str, str] = environ if environ is not None else os.environ
    cfg = GatewayConfig()

    raw_service = env.get("GROKBOT_LANES_SERVICE_NAME", cfg.service_name)
    cfg.service_name = raw_service if _SERVICE_RE.match(raw_service or "") else "vikunja-lanes"
    cfg.max_payload_bytes = _int_env(
        env, "GROKBOT_LANES_MAX_PAYLOAD_BYTES", cfg.max_payload_bytes, _INT_BOUNDS["max_payload_bytes"]
    )

    raw_bin = (env.get("GROKBOT_LANES_PLANKA_BUILD") or "").strip()
    cfg.cockpit_bin = raw_bin if raw_bin.startswith("/") else None
    cfg.project_aliases = parse_project_aliases(env.get("GROKBOT_LANES_PROJECTS"))
    cfg.project_titles = parse_project_titles(env.get("GROKBOT_LANES_PROJECT_TITLES"))
    cfg.local_repos = parse_repos(env.get("GROKBOT_LANES_LOCAL_REPOS"))
    cfg.cockpit_repos = parse_repos(env.get("GROKBOT_LANES_COCKPIT_REPOS"))
    cfg.repos = {
        repo_id: cfg.cockpit_repos[repo_id]
        for repo_id in cfg.local_repos
        if repo_id in cfg.cockpit_repos
    }
    raw_state = (env.get("GROKBOT_LANES_STATE_FILE") or "").strip()
    cfg.state_file = raw_state if raw_state.startswith("/") else None
    cfg.lanes_timeout_seconds = _float_env(
        env,
        "GROKBOT_LANES_TIMEOUT_SECONDS",
        cfg.lanes_timeout_seconds,
        _FLOAT_BOUNDS["lanes_timeout_seconds"],
    )
    return cfg
