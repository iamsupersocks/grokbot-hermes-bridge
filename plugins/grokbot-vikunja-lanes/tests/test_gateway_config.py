from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from lanes_gateway.mcp.config import load_config
from lanes_gateway.mcp.gateway import build_app
from lanes_gateway.mcp.oauth import LanesOAuthProvider
from lanes_gateway.mcp.server import build_lanes_server
from lanes_gateway.lanes import LaneService


OWNER_CODE = "this-is-a-test-owner-code-with-more-than-32-chars"


class GatewayConfigTests(unittest.TestCase):
    def test_ready_requires_secret_and_https_base_url(self) -> None:
        self.assertFalse(load_config(environ={}).ready)
        self.assertFalse(load_config(environ={"GROKBOT_LANES_SECRET": OWNER_CODE}).ready)
        cfg = load_config(
            environ={
                "GROKBOT_LANES_SECRET": OWNER_CODE,
                "GROKBOT_LANES_PUBLIC_BASE_URL": "https://mcp.example.com",
            }
        )
        self.assertTrue(cfg.ready)

    def test_placeholders_and_http_fail_closed(self) -> None:
        cfg = load_config(
            environ={
                "GROKBOT_LANES_SECRET": "grokbot-lanes-secret",  # pragma: allowlist secret
                "GROKBOT_LANES_PUBLIC_BASE_URL": "http://mcp.example.com",
            }
        )
        self.assertFalse(cfg.ready)

    def test_owner_code_is_not_a_bearer_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(
                environ={
                    "GROKBOT_LANES_SECRET": OWNER_CODE,
                    "GROKBOT_LANES_PUBLIC_BASE_URL": "https://mcp.example.com",
                    "GROKBOT_LANES_OAUTH_CLIENTS_FILE": str(Path(tmp) / "clients.json"),
                }
            )
            provider = LanesOAuthProvider(cfg)
            self.assertIsNone(asyncio.run(provider.load_access_token(OWNER_CODE)))

    def test_load_config_reads_lanes_env(self) -> None:
        cfg = load_config(
            environ={
                "GROKBOT_LANES_SECRET": OWNER_CODE,
                "GROKBOT_LANES_PUBLIC_BASE_URL": "https://mcp.example.com",
                "GROKBOT_LANES_PLANKA_BUILD": "/absolute/path/to/planka-build",
                "GROKBOT_LANES_PROJECTS": "labx,bad/id",
                "GROKBOT_LANES_PROJECT_TITLES": "labx=LabX Platform",
                "GROKBOT_LANES_REPOS": "example-repo=/absolute/path/to/example-repo",
                "GROKBOT_LANES_STATE_FILE": "/protected/path/lanes-state.json",
                "GROKBOT_LANES_WRAPPER_SOURCES": "grokbot,telegram,karen",
            }
        )
        self.assertEqual(cfg.cockpit_bin, "/absolute/path/to/planka-build")
        self.assertEqual(cfg.project_aliases, ["labx"])
        self.assertEqual(cfg.project_titles, {"labx": "LabX Platform"})
        self.assertEqual(cfg.repos, {"example-repo": "/absolute/path/to/example-repo"})
        self.assertEqual(cfg.state_file, "/protected/path/lanes-state.json")
        self.assertEqual(cfg.wrapper_sources, ("grokbot",))

    def test_relative_state_and_binary_are_dropped(self) -> None:
        cfg = load_config(
            environ={
                "GROKBOT_LANES_PLANKA_BUILD": "relative/planka-build",
                "GROKBOT_LANES_STATE_FILE": "relative/state.json",
            }
        )
        self.assertIsNone(cfg.cockpit_bin)
        self.assertIsNone(cfg.state_file)

    def test_server_and_hardened_app_build_with_current_mcp_sdk(self) -> None:
        class FakeService:
            async def submit(self, **kwargs):
                return {"ok": True}

            async def status(self, card_id: str):
                return {"ok": True, "card": card_id}

        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(
                environ={
                    "GROKBOT_LANES_SECRET": OWNER_CODE,
                    "GROKBOT_LANES_PUBLIC_BASE_URL": "https://mcp.example.com",
                    "GROKBOT_LANES_OAUTH_CLIENTS_FILE": str(Path(tmp) / "clients.json"),
                }
            )
            provider = LanesOAuthProvider(cfg)
            server = build_lanes_server(cfg, service=FakeService(), auth_provider=provider)
            app = build_app(cfg, server=server)
            self.assertTrue(callable(app))
            self.assertIsInstance(LaneService(), LaneService)


if __name__ == "__main__":
    unittest.main()
