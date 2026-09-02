#!/usr/bin/env python3
from __future__ import annotations

import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_IMPORT_ROOTS = {
    "hermes_gateway",
    "hermes",
    "karen",
}
FORBIDDEN_NAMES = {
    "HermesAgent",
    "hermes_ask",
    "hermes_status",
    "karen_ask",
}


def _load(relpath: str) -> dict:
    return json.loads((ROOT / relpath).read_text(encoding="utf-8"))


class PluginManifestTests(unittest.TestCase):
    def test_agent_plugin_root_manifest(self) -> None:
        data = _load("plugin.json")
        self.assertEqual(data["$schema"], "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json")
        self.assertEqual(data["name"], "grokbot-vikunja-lanes")
        self.assertEqual(data["license"], "MIT")
        self.assertEqual(data["mcpServers"], "./mcp.json")

    def test_vendor_manifests_share_identity(self) -> None:
        for relpath in (".codex-plugin/plugin.json", ".grok-plugin/plugin.json"):
            with self.subTest(relpath=relpath):
                data = _load(relpath)
                self.assertEqual(data["name"], "grokbot-vikunja-lanes")
                self.assertEqual(data["version"], "0.1.0")
                self.assertEqual(data["license"], "MIT")

    def test_grok_references_remote_config(self) -> None:
        self.assertEqual(_load(".grok-plugin/plugin.json")["mcpServers"], "./mcp.json")

    def test_codex_points_at_dot_mcp(self) -> None:
        data = _load(".codex-plugin/plugin.json")
        self.assertEqual(data["mcpServers"], "./.mcp.json")
        self.assertEqual(data["skills"], "./skills/")

    def test_mcp_entrypoints_are_generic_local_stdio(self) -> None:
        for relpath in ("mcp.json", ".mcp.json"):
            with self.subTest(relpath=relpath):
                data = _load(relpath)
                server = data["mcpServers"]["grokbot-vikunja-lanes"]
                self.assertEqual(server["type"], "stdio")
                self.assertEqual(server["command"], "python3")
                self.assertEqual(server["args"], ["-m", "lanes_gateway.mcp"])
                self.assertNotIn("url", server)
                self.assertNotIn("headers", server)
                self.assertNotIn("env", server)
                self.assertNotIn("cwd", server)

    def test_required_docs_exist(self) -> None:
        for name in (
            "README.md",
            "ARCHITECTURE.md",
            "SECURITY.md",
            "LICENSE",
            ".gitignore",
            "skills/grokbot-vikunja-lanes/SKILL.md",
            "examples/env.example",
            "lanes_gateway/mcp/stdio.py",
            "lanes_gateway/lanes.py",
            "scripts/configure_plugin.py",
        ):
            self.assertTrue((ROOT / name).is_file(), name)

    def test_export_has_no_nested_git(self) -> None:
        nested = [path for path in ROOT.rglob(".git") if path != ROOT / ".git"]
        self.assertEqual(nested, [])

    def test_python_sources_do_not_import_hermes_or_client_commands(self) -> None:
        for path in ROOT.rglob("*.py"):
            if any(part in {".venv", "venv", "__pycache__", "tests"} for part in path.parts):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        root = alias.name.split(".", 1)[0]
                        self.assertNotIn(root, FORBIDDEN_IMPORT_ROOTS, path)
                        self.assertNotIn(alias.name, FORBIDDEN_NAMES, path)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    root = node.module.split(".", 1)[0]
                    self.assertNotIn(root, FORBIDDEN_IMPORT_ROOTS, path)
                    for alias in node.names:
                        self.assertNotIn(alias.name, FORBIDDEN_NAMES, path)
            self.assertNotRegex(path.read_text(encoding="utf-8"), r"shell\s*=\s*True")


if __name__ == "__main__":
    unittest.main()
