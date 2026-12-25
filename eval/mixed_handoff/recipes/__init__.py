"""One module per client. README.md in this folder says what a recipe has to offer."""
import importlib

NAMES = {"claude-code": "claude_code", "codex": "codex"}


def recipe(client):
    return importlib.import_module("recipes." + NAMES[client])
