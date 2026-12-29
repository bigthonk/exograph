#!/usr/bin/env python3
"""Offline fixture. Only the registration and prompt commands used in the test."""
import json
import os
from pathlib import Path
import sys

home = Path(os.environ["CODEX_HOME"])
config = home / "entry.json"
args = sys.argv[1:]
if args == ["mcp", "get", "exograph", "--json"]:
    if not config.exists():
        sys.exit("No MCP server named exograph")
    print(config.read_text())
elif args[:4] == ["mcp", "add", "exograph", "--"]:
    config.write_text(json.dumps(dict(enabled=True, transport=dict(
        type="stdio", command=args[4], args=args[5:]))))
elif args[:2] == ["debug", "prompt-input"]:
    if (home / "unsupported").exists():
        sys.exit("private diagnostic canary")
    path = home / "AGENTS.md"
    policy = path.read_text() if path.exists() and not (home / "hide").exists() else ""
    for path in (Path("AGENTS.md"), Path("TEAM.md")):
        if path.exists():
            policy += "\n" + path.read_text()
    print(json.dumps([dict(role="user", content=[dict(text="private prompt canary\n" + policy)])]))
else:
    sys.exit(1)
