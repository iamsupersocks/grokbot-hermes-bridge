"""Vikunja lanes MCP server.

Builds the MCP ``FastMCP`` server exposing exactly two tools:

  * ``lane_submit`` — map alias/repo, persist idempotent state, call
    ``planka-build open`` then ``planka-build worker``;
  * ``lane_status`` — call ``planka-build show`` with a validated card id
    and return redacted card, status, judge, worker, lane, and QA.

No Hermes agent, Hermes CLI, SSH, or generic command runner is exposed.
"""

from __future__ import annotations

import json
import logging
from typing import Optional

from mcp.server.fastmcp import FastMCP
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.transport_security import TransportSecuritySettings

from ..lanes import LaneService
from .config import GatewayConfig

logger = logging.getLogger("lanes_gateway.mcp.server")

__all__ = ["build_lanes_server"]

_TOOL_NAMES = ("lane_submit", "lane_status")


def build_lanes_server(
    config: GatewayConfig,
    service: Optional[LaneService] = None,
    auth_provider: Optional[object] = None,
) -> FastMCP:
    service = service or LaneService(
        cockpit_bin=config.cockpit_bin,
        projects=config.project_aliases,
        project_titles=config.project_titles,
        repos=config.repos,
        wrapper_sources=config.wrapper_sources,
        timeout_seconds=config.lanes_timeout_seconds,
        state_file=config.state_file,
    )

    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[
            candidate
            for host in config.allowed_hosts
            for candidate in (host, f"{host}:*")
        ],
        allowed_origins=list(config.allowed_origins),
    )

    auth_settings = None
    if auth_provider is not None and config.public_base_url:
        auth_settings = AuthSettings(
            issuer_url=config.public_base_url,
            resource_server_url=f"{config.public_base_url}{config.mcp_path}",
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=["lanes"],
                default_scopes=["lanes"],
            ),
            required_scopes=["lanes"],
        )

    server = FastMCP(
        name=config.service_name,
        instructions=(
            "Vikunja lanes gateway. Exposes exactly lane_submit and lane_status. "
            "No execution, no Hermes agent, no generic command runner."
        ),
        streamable_http_path=config.mcp_path,
        json_response=True,
        stateless_http=True,
        auth_server_provider=auth_provider,
        auth=auth_settings,
        transport_security=security,
        debug=False,
    )

    @server.tool()
    async def lane_submit(
        project_alias: str,
        repo_id: str,
        objective: str,
        acceptance_criteria: str,
    ) -> str:
        """Submit a bounded lanes request through the operator cockpit wrapper.

        Args:
            project_alias: Allowlisted project alias (never a free title).
            repo_id: Allowlisted repository id (never a filesystem path).
            objective: Bounded objective text.
            acceptance_criteria: Bounded acceptance text.
        """
        result = await service.submit(
            project_alias=project_alias,
            repo_id=repo_id,
            objective=objective,
            acceptance_criteria=acceptance_criteria,
        )
        return json.dumps(result, ensure_ascii=False)

    @server.tool()
    async def lane_status(card_id: str) -> str:
        """Return redacted card, status, judge, worker, lane, and QA for a card.

        Args:
            card_id: Validated public card id.
        """
        return json.dumps(await service.status(card_id), ensure_ascii=False)

    if auth_provider is not None:
        server.custom_route("/oauth/approve", methods=["GET", "POST"])(auth_provider.approval)

    return server
