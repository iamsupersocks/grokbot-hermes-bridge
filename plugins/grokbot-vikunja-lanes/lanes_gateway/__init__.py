"""Standalone Vikunja lanes local MCP server.

Exposes exactly two tools (``lane_submit``, ``lane_status``) over stdio
JSON-RPC, backed by the operator-configured ``planka-build`` binary. No
Hermes agent, Hermes CLI, SSH, or generic shell is reachable through this
package.
"""

__version__ = "0.1.0"
