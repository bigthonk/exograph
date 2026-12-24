#!/usr/bin/env python3
"""Asks one question of a fresh Claude Code session on a disposable development memory.

    python3 eval/dev_memory/fresh.py setup <new folder> [--issue]
    python3 eval/dev_memory/fresh.py ask <folder> <name> "<prompt>" [--check] [--after <name>] [--save]

`setup` makes a memory with the older notes of seed.json, indexes this repository at the
commit the evaluation was written against, and makes a checkout of that commit with today's
AGENTS.md, settings and examples/dev-memory. With --issue the memory also has the text of
issue 565. The checkout has no copy of this evaluation, so no session can read the answers.

`ask` calls a model and costs money. A session gets the memory's reading tools and Read,
Grep and Glob in that checkout: no shell, no network. It starts with none of this shell's
environment but HOME, PATH and the key, and with Claude Code's own memory off. The client's
configuration is one kept in <folder>, not anybody's own, and the sessions of a folder share it. --check adds check.py.
--after continues an earlier session. --save adds save.py: use it only for the turn that
answers a preview with save. Every tool call and answer is kept in <folder>/<name>.jsonl.

The folder may not be under the system's temporary directory: Claude Code 2.1.354 read no
AGENTS.md or CLAUDE.md there, and the sessions ran without the instructions."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "examples/dev-memory"))
from memory import Session  # noqa: E402

COMMIT = "6f7054a8e2b38e1b1b85f5ab1d13c8da5de78cdb"
PROJECT = "github.com/bigthonk/exograph"
MODEL = "claude-opus-5-6"
READING = ["mcp__exograph__" + t for t in ("status", "search", "read", "symbol", "map", "history", "links")]
CHECK, SAVE = ("Bash(python3 examples/dev-memory/%s.py:*)" % name for name in ("check", "save"))


def git(where, *args):
    subprocess.run(["git", "-C", str(where), *args], check=True, capture_output=True)


def setup(folder, binary, issue):
    if folder.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        sys.exit("Use a folder outside %s, or no session reads AGENTS.md." % tempfile.gettempdir())
    folder.mkdir(parents=True)
    code, root, checkout = folder / "code.git", folder / "memory", folder / "checkout"
    subprocess.run(["git", "clone", "-q", "--bare", "--single-branch", str(REPO), str(code)], check=True)
    git(code, "update-ref", "refs/heads/evaluated", COMMIT)
    subprocess.run(["git", "clone", "-q", "--single-branch", "--branch", "evaluated", str(code), str(checkout)], check=True)
    for part in ("AGENTS.md", "CLAUDE.md", ".gitignore", ".claude/settings.json"):
        shutil.copy(REPO / part, checkout / part)
    # Only what the assistant runs. The tests have invented notes about the same subject.
    (checkout / "examples/dev-memory").mkdir(parents=True)
    for part in ("README.md", "check.py", "links.py", "memory.py", "save.py"):
        shutil.copy(REPO / "examples/dev-memory" / part, checkout / "examples/dev-memory" / part)
    config = {"project": PROJECT, "root": str(root), "binary": binary, "capture": "ask",
              "person": "person:maintainer", "agent": "agent:claude-code"}
    (checkout / ".exograph-dev.json").write_text(json.dumps(config))
    root.mkdir()
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "evaluation"\n[people.maintainer]\n[agents.claude-code]\nowner = "person:maintainer"\n'
        '[[repo]]\nurl = "file://%s"\nid = "%s"\nrefs = ["evaluated"]\n' % (code, PROJECT))
    seed = json.loads((HERE / "seed.json").read_text())
    sources = root / "vaults/person/maintainer/sources"
    sources.mkdir(parents=True)
    for name in [seed["source"]] + (["issue-565.md"] if issue else []):
        shutil.copy(HERE / "sources" / name, sources / name)
    subprocess.run([binary, "sync", "--root", str(root)], check=True, capture_output=True)
    with Session(config, ["person:maintainer"]) as memory:
        memory.must("note_append", vault="person/maintainer", note=seed["note"], title=seed["title"], observations=[
            {"category": line["category"], "text": line["text"], "provenance": "stated", "date": "2026-12-23",
             "sources": [{"title": "Atlas walkthrough", "at": line["at"]}]} for line in seed["lines"]])
    server = {"command": binary, "args": ["serve", "--root", str(root), "--as", "agent:claude-code", "--for", "person:maintainer"]}
    (folder / "mcp.json").write_text(json.dumps({"mcpServers": {"exograph": server}}))


def ask(folder, name, prompt, check, earlier, save):
    if not all(re.fullmatch(r"[\w-]+", n) for n in (name, earlier or name)):
        sys.exit("A name is letters, digits, - and _.")
    result, settings = folder / (name + ".jsonl"), folder / "checkout/.claude/settings.json"
    if not (folder / "mcp.json").is_file() or not (folder / "memory").is_dir():
        sys.exit("%s was not made by setup." % folder)
    lock = open(folder / "lock", "w")     # held until this process ends
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("Another session of this folder is running.")
    if result.exists():
        sys.exit("%s is there already. Take another name." % result.name)
    allowed = READING + ["Read", "Grep", "Glob"] + ([CHECK] if check else []) + ([SAVE] if save else [])
    command = ["claude", "-p", prompt, "--model", MODEL, "--output-format", "stream-json", "--verbose",
               "--strict-mcp-config", "--mcp-config", str(folder / "mcp.json"), "--setting-sources", "project",
               "--tools", "Read,Grep,Glob" + (",Bash" if check or save else ""), "--allowedTools", ",".join(allowed)]
    ours = (REPO / ".claude/settings.json").read_text()
    rules = json.loads(ours)
    if save:
        # The repository's settings ask before save.py, and nobody can answer that here:
        # the person's save, given as this prompt, stands in for it.
        rules["permissions"]["ask"].remove("Bash(*dev-memory/save.py*)")
    if earlier:
        first = json.loads((folder / (earlier + ".jsonl")).read_text().splitlines()[0])
        command += ["--resume", first["session_id"]]
    env = {k: os.environ[k] for k in ("HOME", "PATH", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY") if k in os.environ}
    env.update(CLAUDE_CONFIG_DIR=str(folder / "client"), CLAUDE_CODE_DISABLE_AUTO_MEMORY="1")
    try:
        settings.write_text(json.dumps(rules))
        out = subprocess.run(command, cwd=folder / "checkout", env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    finally:
        settings.write_text(ours)
    result.write_text(out.stdout)
    if out.returncode:
        print(out.stderr[-2000:], file=sys.stderr)
    for row in map(json.loads, out.stdout.splitlines()):
        for part in row.get("message", {}).get("content", []) if row["type"] == "assistant" else []:
            if part["type"] == "tool_use":
                print("> %s %s" % (part["name"], json.dumps(part["input"], ensure_ascii=False)[:300]))
        if row["type"] == "result":
            print("\n%s\n\nturns %s, seconds %d, refused calls %d, usage %s" % (
                row.get("result"), row["num_turns"], row["duration_ms"] / 1000,
                len(row.get("permission_denials", [])), json.dumps(row.get("usage", {}))[:300]))
    return out.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    made = commands.add_parser("setup")
    made.add_argument("folder", type=Path)
    made.add_argument("--issue", action="store_true")
    made.add_argument("--binary", default=str(REPO / "rattle/rust/target/release/exograph"))
    asked = commands.add_parser("ask")
    asked.add_argument("folder", type=Path)
    asked.add_argument("name")
    asked.add_argument("prompt")
    asked.add_argument("--check", action="store_true")
    asked.add_argument("--after", metavar="NAME")
    asked.add_argument("--save", action="store_true")
    args = parser.parse_args()
    if args.command == "setup":
        setup(args.folder.resolve(), str(Path(args.binary).resolve()), args.issue)
        return 0
    return ask(args.folder.resolve(), args.name, args.prompt, args.check, args.after, args.save)


if __name__ == "__main__":
    sys.exit(main())
