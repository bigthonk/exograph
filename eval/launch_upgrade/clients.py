"""The client registrations of a home, and what became of them and of the notes.

`registrations` reads the four clients' own files, never what `exograph` says of them.
`changed_clients` and `changed_notes` are the detectors: each returns a list of findings, which
is empty when nothing is wrong. `run_test.py` holds both against damage of every kind they name.
"""
import collections
import json
import pathlib
import re
import sys

import stub

NAMES = ["claude-code", "claude-desktop", "cursor", "codex"]


def files(home):
    """Where each client keeps its servers."""
    desktop = "Library/Application Support/Claude" if sys.platform == "darwin" else ".config/Claude"
    return {"claude-code": home / ".claude.json", "claude-desktop": home / desktop / "claude_desktop_config.json",
            "cursor": home / ".cursor/mcp.json", "codex": home / ".codex/config.toml"}


def install_stubs(directory):
    directory.mkdir()
    code = "#!%s\n" % sys.executable + pathlib.Path(stub.__file__).read_text(encoding="utf-8")
    for name in ("claude", "codex"):
        (directory / name).write_text(code, encoding="utf-8")
        (directory / name).chmod(0o755)


def parse_json(text):
    """The text with every key as it stands: one that is written twice is not lost here."""
    def pairs(items):
        twice = [k for k, n in collections.Counter(k for k, _ in items).items() if n > 1]
        if twice:
            raise ValueError("written twice: %s" % ", ".join(twice))
        return dict(items)
    return json.loads(text, object_pairs_hook=pairs)


def registrations(home):
    """{client: {"server": its `exograph` entry or None, "rest": everything else of the file}}.
    A client without a file, or with one that is not JSON, has that as its rest."""
    found = {}
    for client, path in files(home).items():
        text = path.read_text(encoding="utf-8") if path.exists() else None
        server, rest = None, text
        if client == "codex" and text is not None:
            parts = stub.tables(text)
            mine = [t for h, t in parts if h and re.fullmatch(stub.SERVER % "exograph", h)]
            server = "".join(mine).strip() or None
            rest = "".join(t for _, t in parts if t not in mine).strip()
        elif text is not None:
            try:
                rest = parse_json(text)
                server = rest.get("mcpServers", {}).pop("exograph", None)
                if not rest.get("mcpServers", True):
                    del rest["mcpServers"]
            except ValueError:
                rest = text
        found[client] = {"server": server, "rest": rest}
    return found


def launch(home, client):
    """The command line that this client starts its server with, and the environment it adds."""
    server = registrations(home)[client]["server"]
    if server is None:
        raise ValueError("%s has no server named exograph" % client)
    if client != "codex":
        return [server["command"], *server["args"]], server.get("env") or {}
    values = {k: json.loads(v) for k, v in re.findall(r"(?m)^(\w+) = (.+)$", server.partition("\n[")[0])}
    added = {k: json.loads(v) for k, v in re.findall(r"(?m)^(\w+) = (.+)$", server.partition("\n[")[2])}
    return [values["command"], *values["args"]], added


def changed_clients(before, after, may_add=()):
    """What differs between two `registrations`. A client of `may_add` may get a server that
    it did not have, and nothing else may change."""
    problems = []
    for client in NAMES:
        old, new = before[client], after[client]
        if old["server"] != new["server"]:
            if old["server"] is None and client in may_add:
                pass
            elif old["server"] is None:
                problems.append("%s: registered, which it was not" % client)
            elif new["server"] is None:
                problems.append("%s: registration lost" % client)
            else:
                problems.append("%s: registration overwritten" % client)
        if old["rest"] != new["rest"] and not (old["rest"] in (None, "") and new["rest"] in ({}, "")):
            problems.append("%s: other settings changed" % client)
    return problems


def bullets(text):
    return [line for line in text.splitlines() if line.startswith("- ")]


def notes(root):
    """{path under vaults/: text} of every note and source, those of dot folders left out."""
    vaults = root / "vaults"
    return {str(p.relative_to(vaults)): p.read_text(encoding="utf-8") for p in sorted(vaults.rglob("*.md"))
            if not any(part.startswith(".") for part in p.relative_to(vaults).parts)}


def changed_notes(before, after, receipts=()):
    """What is lost, doubled or new between two `notes`, but for the lines that `receipts`, the
    answers of `note_append`, say were written: each of those must be there once."""
    problems = []
    wanted = {}
    for receipt in receipts:
        wanted.setdefault("%s/%s" % (receipt["vault"], receipt["note"]), []).extend(receipt["text"])
    for path in sorted(set(before) | set(after) | set(wanted)):
        if path not in after:
            problems.append("%s: note lost" % path)
            continue
        if path not in before and path not in wanted:
            problems.append("%s: a note nobody wrote" % path)
        old, new = bullets(before.get(path, "")), bullets(after[path])
        expected, found = collections.Counter(old + wanted.get(path, [])), collections.Counter(new)
        for line in sorted((expected - found).elements()):
            problems.append("%s: line lost: %s" % (path, line))
        for line in sorted((found - expected).elements()):
            problems.append("%s: %s: %s" % (path, "line doubled" if line in expected else "line nobody wrote", line))
        rest = iter(new)
        if not (expected - found) and not all(line in rest for line in old):
            problems.append("%s: lines out of order" % path)
        # The words around the lines: only a write may add to them, and nothing may take one out.
        old = [x for x in before.get(path, "").splitlines() if x and not x.startswith("- ")]
        new = [x for x in after[path].splitlines() if x and not x.startswith("- ")]
        rest = iter(new)
        if not all(line in rest for line in old) or (path not in wanted and old != new):
            problems.append("%s: text around the lines changed" % path)
    return problems
