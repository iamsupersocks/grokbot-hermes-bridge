from __future__ import annotations

import asyncio
import json
import unittest
from io import BytesIO

from lanes_gateway.mcp.config import GatewayConfig, load_config
from lanes_gateway.mcp.gateway import run_stdio
from lanes_gateway.mcp.stdio import (
    METHOD_NOT_FOUND,
    TOOL_NAMES,
    LanesStdioServer,
    encode_message,
    read_message,
)


class FakeService:
    def __init__(self) -> None:
        self.submit_calls = []
        self.status_calls = []

    async def submit(self, **kwargs):
        self.submit_calls.append(kwargs)
        return {
            "ok": True,
            "error": None,
            "card": "vikunja:9",
            "orchestrator": "codex",
        }

    async def status(self, card_id):
        self.status_calls.append(card_id)
        return {
            "ok": True,
            "error": None,
            "card": card_id,
            "orchestrator": "codex",
        }


def _server(service=None) -> LanesStdioServer:
    return LanesStdioServer(GatewayConfig(), service=service or FakeService())


def _initialize(server: LanesStdioServer) -> dict:
    return asyncio.run(
        server.handle(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            }
        )
    )


class StdioProtocolTests(unittest.TestCase):
    def test_initialize_tools_list_and_call(self) -> None:
        service = FakeService()
        server = _server(service)
        init = _initialize(server)
        self.assertEqual(init["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(init["result"]["serverInfo"]["name"], "vikunja-lanes")
        self.assertTrue(server.initialized)

        listed = asyncio.run(
            server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        )
        names = [tool["name"] for tool in listed["result"]["tools"]]
        self.assertEqual(names, ["lane_submit", "lane_status"])
        self.assertEqual(tuple(names), TOOL_NAMES)

        submitted = asyncio.run(
            server.handle(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "lane_submit",
                        "arguments": {
                            "project_alias": "labx",
                            "repo_id": "example-repo",
                            "objective": "Add bounded lanes tool",
                            "acceptance_criteria": "Schema rejects unsafe input",
                        },
                    },
                }
            )
        )
        payload = json.loads(submitted["result"]["content"][0]["text"])
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["card"], "vikunja:9")
        self.assertFalse(submitted["result"]["isError"])
        self.assertEqual(len(service.submit_calls), 1)

        status = asyncio.run(
            server.handle(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "lane_status", "arguments": {"card_id": "vikunja:9"}},
                }
            )
        )
        status_payload = json.loads(status["result"]["content"][0]["text"])
        self.assertEqual(status_payload["card"], "vikunja:9")
        self.assertEqual(service.status_calls, ["vikunja:9"])

    def test_unknown_tool_is_refused(self) -> None:
        service = FakeService()
        server = _server(service)
        _initialize(server)
        response = asyncio.run(
            server.handle(
                {
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/call",
                    "params": {"name": "lane_publish", "arguments": {}},
                }
            )
        )
        self.assertEqual(response["error"]["code"], METHOD_NOT_FOUND)
        self.assertIn("unknown tool", response["error"]["message"])
        self.assertEqual(service.submit_calls, [])
        self.assertEqual(service.status_calls, [])

    def test_unknown_method_is_refused(self) -> None:
        server = _server()
        _initialize(server)
        response = asyncio.run(
            server.handle({"jsonrpc": "2.0", "id": 8, "method": "resources/list"})
        )
        self.assertEqual(response["error"]["code"], METHOD_NOT_FOUND)

    def test_ndjson_and_content_length_framing(self) -> None:
        service = FakeService()
        server = _server(service)
        init = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
        }
        listed = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        stdin = BytesIO(encode_message(init) + encode_message(listed))
        stdout = BytesIO()
        rc = asyncio.run(
            run_stdio(load_config(environ={}), server=server, stdin=stdin, stdout=stdout)
        )
        self.assertEqual(rc, 0)
        stdout.seek(0)
        first, err1 = read_message(stdout, 1_048_576)
        second, err2 = read_message(stdout, 1_048_576)
        self.assertIsNone(err1)
        self.assertIsNone(err2)
        assert isinstance(first, dict)
        assert isinstance(second, dict)
        self.assertEqual(first["id"], 1)
        self.assertEqual(
            [tool["name"] for tool in second["result"]["tools"]],
            ["lane_submit", "lane_status"],
        )

        body = json.dumps(init, separators=(",", ":")).encode("utf-8")
        framed = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        stdin2 = BytesIO(framed)
        stdout2 = BytesIO()
        server2 = _server()
        asyncio.run(
            run_stdio(load_config(environ={}), server=server2, stdin=stdin2, stdout=stdout2)
        )
        stdout2.seek(0)
        parsed, err = read_message(stdout2, 1_048_576)
        self.assertIsNone(err)
        assert isinstance(parsed, dict)
        self.assertEqual(parsed["result"]["protocolVersion"], "2024-11-05")


if __name__ == "__main__":
    unittest.main()
