#!/usr/bin/env python3
"""Validate the plugin's JSON manifests against the shapes Claude Code
actually consumes (.claude-plugin/plugin.json, marketplace.json,
hooks/hooks.json, .mcp.json). Stdlib only; exits nonzero on the first
failure with a message naming the offending file."""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KNOWN_EVENTS = {"SessionStart", "PostToolUse", "SessionEnd"}


def fail(message: str) -> None:
    print(f"FAIL: {message}", file=sys.stderr)
    sys.exit(1)


def load(relative: str) -> dict:
    path = ROOT / relative
    if not path.exists():
        fail(f"{relative} is missing")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(f"{relative} is not valid JSON: {exc}")
    if not isinstance(data, dict):
        fail(f"{relative} must be a JSON object")
    return data


def check_plugin() -> str:
    plugin = load(".claude-plugin/plugin.json")
    if plugin.get("name") != "darwin-memo":
        fail("plugin.json name must be darwin-memo")
    if not re.fullmatch(r"\d+\.\d+\.\d+", plugin.get("version", "")):
        fail("plugin.json version must be semver")
    author = plugin.get("author")
    if not isinstance(author, dict) or not author.get("name"):
        fail("plugin.json author.name is required")
    return plugin["name"]


def check_marketplace(plugin_name: str) -> None:
    marketplace = load(".claude-plugin/marketplace.json")
    if not marketplace.get("name"):
        fail("marketplace.json name is required")
    owner = marketplace.get("owner")
    if not isinstance(owner, dict) or not owner.get("name"):
        fail("marketplace.json owner.name is required")
    plugins = marketplace.get("plugins")
    if not isinstance(plugins, list) or not plugins:
        fail("marketplace.json plugins must be a non-empty list")
    entry = plugins[0]
    if entry.get("name") != plugin_name:
        fail("marketplace.json plugin name must match plugin.json")
    if entry.get("source") != "./":
        fail('marketplace.json source must be "./" for a repo-as-marketplace')


def check_hooks() -> None:
    config = load("hooks/hooks.json")
    hooks = config.get("hooks")
    if not isinstance(hooks, dict) or not hooks:
        fail("hooks.json must contain a hooks object")
    unknown = set(hooks) - KNOWN_EVENTS
    if unknown:
        fail(f"hooks.json has unexpected events: {sorted(unknown)}")
    for event, groups in hooks.items():
        if not isinstance(groups, list) or not groups:
            fail(f"hooks.json {event} must be a non-empty list")
        for group in groups:
            commands = group.get("hooks")
            if not isinstance(commands, list) or not commands:
                fail(f"hooks.json {event} group needs a hooks list")
            for command in commands:
                if command.get("type") != "command":
                    fail(f"hooks.json {event} hook type must be command")
                line = command.get("command", "")
                for match in re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}([^\"' ]+)", line):
                    script = ROOT / match.lstrip("/")
                    if not script.exists():
                        fail(f"hooks.json {event} references missing {match}")


def check_mcp() -> None:
    config = load(".mcp.json")
    servers = config.get("mcpServers")
    if not isinstance(servers, dict) or "darwin-memo" not in servers:
        fail(".mcp.json must define the darwin-memo server")
    server = servers["darwin-memo"]
    if not server.get("command"):
        fail(".mcp.json darwin-memo server needs a command")
    for arg in server.get("args", []):
        if "${CLAUDE_PLUGIN_ROOT}" in arg:
            relative = arg.replace("${CLAUDE_PLUGIN_ROOT}", "").lstrip("/")
            if not (ROOT / relative).exists():
                fail(f".mcp.json references missing {relative}")


def main() -> int:
    plugin_name = check_plugin()
    check_marketplace(plugin_name)
    check_hooks()
    check_mcp()
    print("ok: plugin.json, marketplace.json, hooks.json, .mcp.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
