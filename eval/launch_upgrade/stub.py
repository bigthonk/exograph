"""Stands in for `claude` and `codex`, by the name it is run as. `clients.py` installs it.

It has the `mcp` commands that `exograph init` and its advice use, on the files that the real
programs keep: `~/.claude.json` and `~/.codex/config.toml`. Their manners were taken from
Claude Code 2.1.354 and Codex 0.179.0, run in an empty home on 2026-12-25:

- `claude mcp add` refuses a name that is taken.
- `codex mcp add` replaces the server without a word, its environment and limits included.

Every call is a line of `calls.jsonl` beside the home. When `die-at` is there too, and names
this command (such as `claude mcp add`), the drill interrupts its own `init` half way.
"""
import json
import os
import pathlib
import re
import signal
import sys

HOME = pathlib.Path(os.environ["HOME"])
SERVER = r"\[mcp_servers\.%s(\..+)?\]\s*"


def say(text, code=0):
    print(text, file=sys.stderr if code else sys.stdout)
    sys.exit(code)


def claude(verb, *rest):
    path = HOME / ".claude.json"
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    servers = doc.setdefault("mcpServers", {})
    scope, name, *more = rest
    if scope != "--scope" or name != "user":
        say("only --scope user is known here", 64)
    name, *more = more
    if verb == "add" and more[0] == "--":
        if name in servers:
            say("MCP server %s already exists in user config" % name, 1)
        servers[name] = {"type": "stdio", "command": more[1], "args": more[2:], "env": {}}
    elif verb == "remove" and not more:
        if servers.pop(name, None) is None:
            say("No user-scoped MCP server found with name: %s" % name, 1)
    else:
        say("unknown command", 64)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def tables(text):
    """The file as [(header line or None, its text)], whose texts joined are the file."""
    parts = re.split(r"(?m)^(?=\[)", text)
    return [(p.splitlines()[0] if p.startswith("[") else None, p) for p in parts]


def codex(verb, name, *more):
    path = HOME / ".codex/config.toml"
    parts = tables(path.read_text(encoding="utf-8")) if path.exists() else []
    mine = [p for p in parts if p[0] and re.fullmatch(SERVER % re.escape(name), p[0])]
    if verb == "get" and more == ("--json",):
        if not mine:
            say("Error: No MCP server named '%s' found." % name, 1)
        # The values here are strings, numbers, booleans and lists, which TOML writes as JSON does.
        found = {}
        for header, text in mine:
            pairs = re.findall(r"(?m)^(\w+) = (.+)$", text)
            found[re.fullmatch(SERVER % re.escape(name), header)[1]] = {k: json.loads(v) for k, v in pairs}
        top = found[None]
        print(json.dumps({"name": name, "enabled": top.get("enabled", True),
                          "transport": {"type": "stdio", "command": top["command"], "args": top.get("args", []),
                                        "env": found.get(".env")},
                          "startup_timeout_sec": top.get("startup_timeout_sec")}, indent=2))
        return
    text = "".join(t for p in parts if p not in mine for t in p[1:])
    if verb == "add" and more[0] == "--":
        text = text.rstrip("\n") + "\n" * 2 * bool(text) + "[mcp_servers.%s]\ncommand = %s\nargs = %s\n" % (
            name, json.dumps(more[1]), json.dumps(list(more[2:])))
        print("Added global MCP server '%s'." % name)
    elif verb != "remove" or more:
        say("unknown command", 64)
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main():
    program, args = pathlib.Path(sys.argv[0]).name, sys.argv[1:]
    with (HOME.parent / "calls.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps([program, *args]) + "\n")
    if args[:1] != ["mcp"] or len(args) < 3:
        say("unknown command", 64)
    fatal = HOME.parent / "die-at"
    if fatal.exists() and fatal.read_text().split() == [program, *args[:2]]:
        fatal.unlink()
        # Drill.init starts a new session. Its group ID stays reserved while
        # we belong to it, even if init exits before the signal.
        client = os.getpgrp()
        if client > 1 and os.getppid() == client:
            try:
                os.kill(client, signal.SIGKILL)
            except ProcessLookupError:
                pass
        sys.exit(1)
    {"claude": claude, "codex": codex}[program](*args[1:])


if __name__ == "__main__":
    main()
