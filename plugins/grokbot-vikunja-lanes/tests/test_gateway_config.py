from __future__ import annotations

import unittest

from lanes_gateway.mcp.config import load_config
from lanes_gateway.mcp.server import build_lanes_server
from lanes_gateway.lanes import LaneService


class GatewayConfigTests(unittest.TestCase):
    def test_ready_requires_matching_local_and_cockpit_maps(self) -> None:
        self.assertFalse(load_config(environ={}).ready)
        incomplete = load_config(
            environ={
                "GROKBOT_LANES_PLANKA_BUILD": "/absolute/path/to/planka-build",
                "GROKBOT_LANES_STATE_FILE": "/protected/path/lanes-state.json",
                "GROKBOT_LANES_PROJECTS": "labx",
                "GROKBOT_LANES_LOCAL_REPOS": "example-repo=/absolute/path/to/local-checkout",
            }
        )
        self.assertFalse(incomplete.ready)
        mismatched = load_config(
            environ={
                "GROKBOT_LANES_PLANKA_BUILD": "/absolute/path/to/planka-build",
                "GROKBOT_LANES_STATE_FILE": "/protected/path/lanes-state.json",
                "GROKBOT_LANES_PROJECTS": "labx",
                "GROKBOT_LANES_LOCAL_REPOS": "example-repo=/absolute/path/to/local-checkout",
                "GROKBOT_LANES_COCKPIT_REPOS": "other-repo=/absolute/path/to/cockpit-repo",
            }
        )
        self.assertFalse(mismatched.ready)
        cfg = load_config(
            environ={
                "GROKBOT_LANES_PLANKA_BUILD": "/absolute/path/to/planka-build",
                "GROKBOT_LANES_STATE_FILE": "/protected/path/lanes-state.json",
                "GROKBOT_LANES_PROJECTS": "labx",
                "GROKBOT_LANES_LOCAL_REPOS": "example-repo=/absolute/path/to/local-checkout",
                "GROKBOT_LANES_COCKPIT_REPOS": "example-repo=/absolute/path/to/cockpit-repo",
            }
        )
        self.assertTrue(cfg.ready)

    def test_legacy_single_repo_map_is_ignored(self) -> None:
        cfg = load_config(
            environ={
                "GROKBOT_LANES_REPOS": "example-repo=/absolute/path/to/example-repo",
                "GROKBOT_LANES_PLANKA_BUILD": "/absolute/path/to/planka-build",
            }
        )
        self.assertEqual(cfg.local_repos, {})
        self.assertEqual(cfg.cockpit_repos, {})
        self.assertFalse(cfg.ready)

    def test_load_config_reads_split_repo_maps(self) -> None:
        cfg = load_config(
            environ={
                "GROKBOT_LANES_PLANKA_BUILD": "/absolute/path/to/planka-build",
                "GROKBOT_LANES_PROJECTS": "labx,bad/id",
                "GROKBOT_LANES_PROJECT_TITLES": "labx=LabX Platform",
                "GROKBOT_LANES_LOCAL_REPOS": "example-repo=/absolute/path/to/local-checkout",
                "GROKBOT_LANES_COCKPIT_REPOS": "example-repo=/absolute/path/to/cockpit-repo",
                "GROKBOT_LANES_STATE_FILE": "/protected/path/lanes-state.json",
                "GROKBOT_LANES_WRAPPER_SOURCES": "grokbot,telegram,karen",
                "GROKBOT_LANES_PUBLIC_BASE_URL": "https://mcp.example.com",
            }
        )
        self.assertEqual(cfg.cockpit_bin, "/absolute/path/to/planka-build")
        self.assertEqual(cfg.project_aliases, ["labx"])
        self.assertEqual(cfg.project_titles, {"labx": "LabX Platform"})
        self.assertEqual(cfg.local_repos, {"example-repo": "/absolute/path/to/local-checkout"})
        self.assertEqual(cfg.cockpit_repos, {"example-repo": "/absolute/path/to/cockpit-repo"})
        self.assertEqual(cfg.repos, {"example-repo": "/absolute/path/to/cockpit-repo"})
        self.assertEqual(cfg.state_file, "/protected/path/lanes-state.json")
        self.assertFalse(hasattr(cfg, "wrapper_sources"))
        self.assertFalse(hasattr(cfg, "secret"))
        self.assertFalse(hasattr(cfg, "public_base_url"))

    def test_relative_state_and_binary_are_dropped(self) -> None:
        cfg = load_config(
            environ={
                "GROKBOT_LANES_PLANKA_BUILD": "relative/planka-build",
                "GROKBOT_LANES_STATE_FILE": "relative/state.json",
            }
        )
        self.assertIsNone(cfg.cockpit_bin)
        self.assertIsNone(cfg.state_file)

    def test_server_builds_without_http_or_oauth(self) -> None:
        class FakeService:
            async def submit(self, **kwargs):
                return {"ok": True}

            async def status(self, card_id: str):
                return {"ok": True, "card": card_id}

        cfg = load_config(environ={})
        server = build_lanes_server(cfg, service=FakeService())
        self.assertEqual(getattr(server, "initialized", False), False)
        self.assertIsInstance(LaneService(), LaneService)


if __name__ == "__main__":
    unittest.main()
