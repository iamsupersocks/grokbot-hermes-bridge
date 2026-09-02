"""Local stdio MCP gateway: framed JSON-RPC session over stdin/stdout."""

from __future__ import annotations

import logging
from typing import Any

from .config import GatewayConfig
from .security import RedactingFilter
from .server import build_lanes_server
from .stdio import encode_message, read_message

logger = logging.getLogger("lanes_gateway.mcp.gateway")

__all__ = ["build_app", "run_stdio"]


def build_app(config: GatewayConfig, *, server: Any = None) -> Any:
    """Return a callable stdio session runner for the configured server."""
    server = server or build_lanes_server(config)

    async def _run(stdin, stdout) -> int:
        return await run_stdio(config, server=server, stdin=stdin, stdout=stdout)

    return _run


async def run_stdio(
    config: GatewayConfig,
    *,
    server: Any = None,
    stdin=None,
    stdout=None,
) -> int:
    import sys

    server = server or build_lanes_server(config)
    stdin = stdin if stdin is not None else sys.stdin.buffer
    stdout = stdout if stdout is not None else sys.stdout.buffer
    redact_values = [
        value
        for value in (
            config.cockpit_bin,
            config.state_file,
            *config.local_repos.values(),
            *config.cockpit_repos.values(),
        )
        if value
    ]
    for handler in logging.getLogger().handlers:
        handler.addFilter(RedactingFilter(redact_values))

    while True:
        message, parse_error = read_message(stdin, config.max_payload_bytes)
        if parse_error is not None:
            stdout.write(encode_message(parse_error))
            stdout.flush()
            continue
        if message is None:
            return 0
        response = await server.handle(message)
        if response is None:
            continue
        stdout.write(encode_message(response))
        stdout.flush()
