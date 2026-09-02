"""Vikunja lanes MCP server.

Exposes exactly two tools:

  * ``lane_submit`` — verify a local checkout, persist ``opening`` before
    ``planka-build open``, persist ``opened`` before ``worker``, and send
    the cockpit path to the wrapper;
  * ``lane_status`` — call ``planka-build show`` with a validated card id
    and return redacted card, status, judge, worker, lane, and QA.

No Hermes agent, Hermes CLI, SSH, or generic command runner is exposed.
"""

from __future__ import annotations

from typing import Optional

from ..lanes import LaneService
from .config import GatewayConfig
from .stdio import LanesStdioServer, TOOL_NAMES

__all__ = ["TOOL_NAMES", "build_lanes_server"]


def build_lanes_server(
    config: GatewayConfig,
    service: Optional[LaneService] = None,
) -> LanesStdioServer:
    return LanesStdioServer(config, service=service)
