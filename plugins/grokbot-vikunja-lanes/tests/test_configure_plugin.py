from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

_MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "configure_plugin.py"
_SPEC = importlib.util.spec_from_file_location(
    "grokbot_vikunja_lanes_configure_plugin", _MODULE_PATH
)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
configure = _MODULE.configure
validate_operator_env = _MODULE.validate_operator_env


_OPERATOR = {
    "GROKBOT_LANES_PLANKA_BUILD": "/absolute/path/to/planka-build",
    "GROKBOT_LANES_PROJECTS": "labx",
    "GROKBOT_LANES_LOCAL_REPOS": "example-repo=/absolute/path/to/local-checkout",
    "GROKBOT_LANES_COCKPIT_REPOS": "example-repo=/absolute/path/to/cockpit-repo",
    "GROKBOT_LANES_STATE_FILE": "/protected/path/lanes-state.json",
}


class ConfigurePluginTests(unittest.TestCase):
    def test_generic_stdio_has_no_url_headers_or_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            configure(root)
            for name in ("mcp.json", ".mcp.json"):
                server = json.loads((root / name).read_text())["mcpServers"][
                    "grokbot-vikunja-lanes"
                ]
                self.assertEqual(server["type"], "stdio")
                self.assertEqual(server["command"], "python3")
                self.assertEqual(server["args"], ["-m", "lanes_gateway.mcp"])
                self.assertNotIn("url", server)
                self.assertNotIn("headers", server)
                self.assertNotIn("env", server)
            self.assertFalse((root / ".env.local").exists())

    def test_injects_operator_env_without_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            configure(root, _OPERATOR)
            for name in ("mcp.json", ".mcp.json"):
                server = json.loads((root / name).read_text())["mcpServers"][
                    "grokbot-vikunja-lanes"
                ]
                self.assertEqual(server["type"], "stdio")
                self.assertEqual(server["env"]["GROKBOT_LANES_PLANKA_BUILD"], _OPERATOR["GROKBOT_LANES_PLANKA_BUILD"])
                self.assertNotIn("GROKBOT_LANES_SECRET", server["env"])
                self.assertNotIn("url", server)
                self.assertNotIn("headers", server)
            env_file = (root / ".env.local").read_text(encoding="utf-8")
            self.assertIn("GROKBOT_LANES_LOCAL_REPOS=", env_file)
            self.assertNotIn("GROKBOT_LANES_SECRET", env_file)

    def test_rejects_secret_url_and_mismatched_repos(self) -> None:
        with self.assertRaises(ValueError):
            validate_operator_env({"GROKBOT_LANES_SECRET": "not-a-real-secret-value"})
        with self.assertRaises(ValueError):
            validate_operator_env(
                {"GROKBOT_LANES_PLANKA_BUILD": "https://example.com/planka-build"}
            )
        with self.assertRaises(ValueError):
            validate_operator_env(
                {
                    "GROKBOT_LANES_LOCAL_REPOS": "example-repo=/absolute/path/to/local-checkout",
                    "GROKBOT_LANES_COCKPIT_REPOS": "other-repo=/absolute/path/to/cockpit-repo",
                }
            )

    def test_refuses_source_plugin_injection(self) -> None:
        source = Path(__file__).resolve().parents[1]
        with self.assertRaises(ValueError):
            configure(source, _OPERATOR)


if __name__ == "__main__":
    unittest.main()
