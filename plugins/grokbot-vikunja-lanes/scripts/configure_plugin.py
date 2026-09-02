#!/usr/bin/env python3
"""Inject operator values into an installed plugin copy.

The repository manifests stay generic local stdio. This script writes
operator paths only into the destination copy. It refuses secrets,
domains, URLs, OAuth, and public-service fields.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Dict, Mapping, Optional


GENERIC_SERVER = {
    "type": "stdio",
    "command": "python3",
    "args": ["-m", "lanes_gateway.mcp"],
    "tool_timeout_sec": 240,
}

ALLOWED_ENV = (
    "GROKBOT_LANES_PLANKA_BUILD",
    "GROKBOT_LANES_PROJECTS",
    "GROKBOT_LANES_PROJECT_TITLES",
    "GROKBOT_LANES_LOCAL_REPOS",
    "GROKBOT_LANES_COCKPIT_REPOS",
    "GROKBOT_LANES_STATE_FILE",
    "GROKBOT_LANES_TIMEOUT_SECONDS",
)

_FORBIDDEN_KEY = re.compile(
    r"(?i)(secret|token|password|passwd|oauth|authorization|bearer|api[_-]?key)"
)
_FORBIDDEN_VALUE = re.compile(
    r"(?ix)"
    r"("
    r"https?://"
    r"|oauth"
    r"|\b(?:token|secret|password|passwd|bearer|authorization)\b"
    r")"
)
_REPO_PAIR = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,47}=/[A-Za-z0-9._/-]+$")


def generic_payload() -> dict:
    return {"mcpServers": {"grokbot-vikunja-lanes": dict(GENERIC_SERVER)}}


def validate_operator_env(values: Mapping[str, str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for key, raw in values.items():
        if key not in ALLOWED_ENV:
            raise ValueError(f"unsupported operator field: {key}")
        if _FORBIDDEN_KEY.search(key):
            raise ValueError("operator fields must not include secrets or OAuth")
        value = (raw or "").strip()
        if not value:
            continue
        if _FORBIDDEN_KEY.search(value) or _FORBIDDEN_VALUE.search(value):
            raise ValueError("operator values must not include secrets, URLs, or OAuth")
        if key == "GROKBOT_LANES_PLANKA_BUILD":
            if not value.startswith("/") or value.rsplit("/", 1)[-1] != "planka-build":
                raise ValueError("planka-build must be an absolute planka-build path")
        elif key == "GROKBOT_LANES_STATE_FILE":
            if not value.startswith("/") or ".." in value.split("/"):
                raise ValueError("state file must be an absolute path")
        elif key in {"GROKBOT_LANES_LOCAL_REPOS", "GROKBOT_LANES_COCKPIT_REPOS"}:
            for item in value.split(","):
                item = item.strip()
                if not item:
                    continue
                if not _REPO_PAIR.match(item) or ".." in item.split("/"):
                    raise ValueError("repo maps must be repo_id=/absolute/path pairs")
        elif key == "GROKBOT_LANES_TIMEOUT_SECONDS":
            try:
                timeout = float(value)
            except ValueError as exc:
                raise ValueError("timeout must be a number") from exc
            if timeout <= 0 or timeout > 180:
                raise ValueError("timeout must be between 0 and 180")
        out[key] = value
    local_ids = {
        item.split("=", 1)[0]
        for item in out.get("GROKBOT_LANES_LOCAL_REPOS", "").split(",")
        if "=" in item
    }
    cockpit_ids = {
        item.split("=", 1)[0]
        for item in out.get("GROKBOT_LANES_COCKPIT_REPOS", "").split(",")
        if "=" in item
    }
    if local_ids or cockpit_ids:
        if local_ids != cockpit_ids:
            raise ValueError("local and cockpit repo maps must use the same repo_id keys")
    return out


def render_env_file(values: Mapping[str, str]) -> str:
    lines = [
        "# Generated for the installed plugin copy. Never commit this file.",
        "",
    ]
    for key in ALLOWED_ENV:
        if key in values:
            lines.append(f"{key}={values[key]}")
    lines.append("")
    return "\n".join(lines)


_SOURCE_ROOT = Path(__file__).resolve().parents[1]


def configure(root: Path, env: Optional[Mapping[str, str]] = None) -> None:
    payload = generic_payload()
    cleaned = validate_operator_env(env or {})
    if cleaned and root.resolve() == _SOURCE_ROOT:
        raise ValueError("refusing to inject operator values into the source plugin")
    if cleaned:
        payload["mcpServers"]["grokbot-vikunja-lanes"]["env"] = cleaned
    rendered = json.dumps(payload, indent=2) + "\n"
    root.mkdir(parents=True, exist_ok=True)
    for name in ("mcp.json", ".mcp.json"):
        (root / name).write_text(rendered, encoding="utf-8")
    if cleaned:
        (root / ".env.local").write_text(render_env_file(cleaned), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--install-root",
        type=Path,
        required=True,
        help="Installed plugin copy that receives operator values",
    )
    parser.add_argument("--planka-build", help="Absolute planka-build path")
    parser.add_argument("--projects", help="Comma-separated project aliases")
    parser.add_argument("--project-titles", help="alias=Title pairs")
    parser.add_argument("--local-repos", help="repo_id=/local/checkout pairs")
    parser.add_argument("--cockpit-repos", help="repo_id=/cockpit/path pairs")
    parser.add_argument("--state-file", help="Absolute lanes state file")
    parser.add_argument("--timeout-seconds", help="Wrapper timeout in seconds")
    args = parser.parse_args()

    incoming = {
        "GROKBOT_LANES_PLANKA_BUILD": args.planka_build,
        "GROKBOT_LANES_PROJECTS": args.projects,
        "GROKBOT_LANES_PROJECT_TITLES": args.project_titles,
        "GROKBOT_LANES_LOCAL_REPOS": args.local_repos,
        "GROKBOT_LANES_COCKPIT_REPOS": args.cockpit_repos,
        "GROKBOT_LANES_STATE_FILE": args.state_file,
        "GROKBOT_LANES_TIMEOUT_SECONDS": args.timeout_seconds,
    }
    try:
        configure(
            args.install_root.resolve(),
            {key: value for key, value in incoming.items() if value},
        )
    except ValueError as exc:
        parser.error(str(exc))
    print(f"configured local stdio plugin at {args.install_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
