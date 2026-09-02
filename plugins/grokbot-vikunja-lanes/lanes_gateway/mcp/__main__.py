"""Vikunja lanes local MCP server — stdio entrypoint.

    python -m lanes_gateway.mcp

The process speaks JSON-RPC MCP on stdin/stdout. Logs go to stderr.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from .config import load_config
from .gateway import run_stdio
from .security import RedactingFilter

logger = logging.getLogger("lanes_gateway.mcp")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="grokbot-vikunja-lanes",
        description="Vikunja lanes local MCP stdio server",
    )
    parser.add_argument("--log-level", default="INFO", help="logging level (default INFO)")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    config = load_config()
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

    if not config.ready:
        logger.error(
            "Refusing to start: configure GROKBOT_LANES_PLANKA_BUILD, "
            "GROKBOT_LANES_STATE_FILE, GROKBOT_LANES_PROJECTS, "
            "GROKBOT_LANES_LOCAL_REPOS, and GROKBOT_LANES_COCKPIT_REPOS."
        )
        return 2

    logger.info("Vikunja lanes MCP stdio server starting")
    return asyncio.run(run_stdio(config))


if __name__ == "__main__":
    sys.exit(main())
