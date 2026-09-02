"""JSON-RPC MCP stdio session for exactly two lanes tools.

Framing is MCP-compatible: newline-delimited JSON-RPC (no embedded
newlines) on write. Readers also accept LSP-style ``Content-Length``
headers so mixed clients can initialize.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

from ..lanes import LaneService
from .config import GatewayConfig

logger = logging.getLogger("lanes_gateway.mcp.stdio")

__all__ = [
    "PROTOCOL_VERSION",
    "TOOL_NAMES",
    "LanesStdioServer",
    "encode_message",
    "read_message",
]

PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = frozenset(
    {
        "2024-11-05",
        "2025-03-26",
        "2025-06-18",
        "2025-11-25",
    }
)
TOOL_NAMES = ("lane_submit", "lane_status")
JSONRPC_VERSION = "2.0"
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
_HEADER_RE = re.compile(rb"(?i)^content-length:\s*(\d+)\s*$")


def encode_message(payload: Mapping[str, object]) -> bytes:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (body + "\n").encode("utf-8")


def read_message(stream, max_bytes: int) -> Tuple[Optional[object], Optional[Dict[str, object]]]:
    """Read one framed MCP message from a binary stream.

    Returns ``(payload, error)``. ``payload`` is the decoded JSON value.
    EOF is ``(None, None)``. Oversized or invalid framing returns an error
    object suitable for a JSON-RPC parse error.
    """
    first = stream.readline()
    if first == b"":
        return None, None
    if len(first) > max_bytes:
        return None, _error(None, PARSE_ERROR, "parse error")

    header_match = _HEADER_RE.match(first.rstrip(b"\r\n"))
    if header_match:
        try:
            length = int(header_match.group(1))
        except ValueError:
            return None, _error(None, PARSE_ERROR, "parse error")
        if length < 0 or length > max_bytes:
            return None, _error(None, PARSE_ERROR, "parse error")
        while True:
            line = stream.readline()
            if line == b"":
                return None, None
            if line in (b"\r\n", b"\n"):
                break
            if len(line) > max_bytes:
                return None, _error(None, PARSE_ERROR, "parse error")
        raw = stream.read(length)
        if len(raw) != length:
            return None, _error(None, PARSE_ERROR, "parse error")
        return _decode_json(raw)

    return _decode_json(first.rstrip(b"\r\n"))


def _decode_json(raw: bytes) -> Tuple[Optional[object], Optional[Dict[str, object]]]:
    try:
        text = raw.decode("utf-8")
        data = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, _error(None, PARSE_ERROR, "parse error")
    return data, None


def _error(msg_id: object, code: int, message: str) -> Dict[str, object]:
    payload: Dict[str, object] = {
        "jsonrpc": JSONRPC_VERSION,
        "error": {"code": code, "message": message},
    }
    if msg_id is not None:
        payload["id"] = msg_id
    else:
        payload["id"] = None
    return payload


def _result(msg_id: object, result: object) -> Dict[str, object]:
    return {"jsonrpc": JSONRPC_VERSION, "id": msg_id, "result": result}


def _tool_schemas() -> List[Dict[str, object]]:
    return [
        {
            "name": "lane_submit",
            "description": (
                "Submit a bounded lanes request through the operator "
                "planka-build wrapper. Alias and repo id are allowlisted. "
                "A local checkout is verified; the cockpit path is sent to "
                "the wrapper."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_alias": {"type": "string"},
                    "repo_id": {"type": "string"},
                    "objective": {"type": "string"},
                    "acceptance_criteria": {"type": "string"},
                },
                "required": [
                    "project_alias",
                    "repo_id",
                    "objective",
                    "acceptance_criteria",
                ],
                "additionalProperties": False,
            },
        },
        {
            "name": "lane_status",
            "description": (
                "Return redacted card, status, judge, worker, lane, and QA "
                "for a validated card id."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"card_id": {"type": "string"}},
                "required": ["card_id"],
                "additionalProperties": False,
            },
        },
    ]


class LanesStdioServer:
    """In-process MCP JSON-RPC handler. No extra tools are registered."""

    def __init__(
        self,
        config: GatewayConfig,
        service: Optional[LaneService] = None,
    ) -> None:
        self.config = config
        self.service = service or LaneService(
            cockpit_bin=config.cockpit_bin,
            projects=config.project_aliases,
            project_titles=config.project_titles,
            local_repos=config.local_repos,
            cockpit_repos=config.cockpit_repos,
            timeout_seconds=config.lanes_timeout_seconds,
            state_file=config.state_file,
        )
        self.initialized = False

    async def handle(self, message: object) -> Optional[Dict[str, object]]:
        if not isinstance(message, dict):
            return _error(None, INVALID_REQUEST, "invalid request")
        if message.get("jsonrpc") != JSONRPC_VERSION:
            return _error(message.get("id"), INVALID_REQUEST, "invalid request")

        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params", {})
        is_notification = "id" not in message

        if not isinstance(method, str) or not method:
            return None if is_notification else _error(msg_id, INVALID_REQUEST, "invalid request")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return None if is_notification else _error(msg_id, INVALID_PARAMS, "invalid params")

        if method == "notifications/initialized" or method.startswith("notifications/"):
            if method == "notifications/initialized":
                self.initialized = True
            return None
        if is_notification:
            return None

        try:
            if method == "initialize":
                return _result(msg_id, self._initialize(params))
            if method == "ping":
                return _result(msg_id, {})
            if method == "tools/list":
                return _result(msg_id, {"tools": _tool_schemas()})
            if method == "tools/call":
                return _result(msg_id, await self._call_tool(params))
            return _error(msg_id, METHOD_NOT_FOUND, "method not found")
        except _ToolError as exc:
            return _error(msg_id, exc.code, exc.message)
        except Exception:
            logger.warning("lanes stdio handler error", exc_info=False)
            return _error(msg_id, INTERNAL_ERROR, "internal error")

    def _initialize(self, params: Mapping[str, Any]) -> Dict[str, object]:
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else PROTOCOL_VERSION
        self.initialized = True
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {
                "name": self.config.service_name,
                "version": "0.1.0",
            },
            "instructions": (
                "Vikunja lanes local MCP. Exposes exactly lane_submit and "
                "lane_status. No execution, no Hermes agent, no generic "
                "command runner."
            ),
        }

    async def _call_tool(self, params: Mapping[str, Any]) -> Dict[str, object]:
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not name:
            raise _ToolError(INVALID_PARAMS, "invalid params")
        if name not in TOOL_NAMES:
            raise _ToolError(METHOD_NOT_FOUND, "unknown tool")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise _ToolError(INVALID_PARAMS, "invalid params")

        if name == "lane_submit":
            result = await self.service.submit(
                project_alias=arguments.get("project_alias"),
                repo_id=arguments.get("repo_id"),
                objective=arguments.get("objective"),
                acceptance_criteria=arguments.get("acceptance_criteria"),
            )
        else:
            result = await self.service.status(arguments.get("card_id"))

        text = json.dumps(result, ensure_ascii=False)
        return {
            "content": [{"type": "text", "text": text}],
            "isError": not bool(result.get("ok")),
        }


class _ToolError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
