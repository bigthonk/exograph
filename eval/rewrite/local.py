"""The small, offline part of the product session. Run through run.py."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

EVAL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EVAL))
import mcp  # noqa: E402
import oracle  # noqa: E402
import session  # noqa: E402
import setup_root  # noqa: E402

REPO = "example.test/kitchen/timer"
CONFIG = f"""schema = 2
organisation = "example"
[people.alex]
[agents.claude-code]
owner = "person:alex"
[[repo]]
id = "{REPO}"
url = "../upstream"
refs = ["HEAD"]
"""


def sync(binary, root):
    done = subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                          capture_output=True, text=True)
    if done.returncode or not json.loads(done.stdout)["ok"]:
        raise RuntimeError(f"sync failed: {done.stdout} {done.stderr}")
    # Both implementations can report the same version. In a fresh root a
    # legacy sync cannot have produced the rewrite's notes index.
    if not (root / "index/rattle-v1/vault/index").is_file():
        raise RuntimeError("sync did not build the rewrite index")


def setup(binary, root, source_file):
    source = source_file.read_bytes()
    path = root / "vaults/org/sources" / source_file.name
    path.parent.mkdir(parents=True)
    path.write_bytes(source)
    (root / "exograph.toml").write_text(CONFIG)
    upstream = root.parent / "upstream"
    upstream.mkdir()
    git = ["git", "-C", upstream]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    commits = []
    for minutes in (12, 15):
        (upstream / "timer.py").write_text(f"minutes = {minutes}\n")
        subprocess.run([*git, "add", "timer.py"], check=True)
        stamp = f"2026-01-01T00:{minutes}:00Z"
        subprocess.run([*git, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                        "commit", "-qm", "Fixture snapshot"], check=True,
                       env=dict(os.environ, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp))
        commits.append(subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip())
    subprocess.run([*git, "clone", "-q", "--mirror", ".", setup_root.mirror_of(root, REPO)], check=True)
    sync(binary, root)
    return commits, source_file


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def passed(root, rows, name, **measurements):
    # Keep the last completed phase available even on a timeout.
    rows[name] = dict(status="pass", **measurements)
    temp = root.parent / "session.tmp"
    temp.write_text(json.dumps(rows))
    temp.replace(root.parent / "session.json")


def capture(binary, root, commits, source, rows):
    pin, head = commits
    server = mcp.Server(binary, root, setup_root.CALLER)
    try:
        info = server.handshake()
        require(info["serverInfo"]["name"] == "exograph", "wrong MCP server")
        s = session.Session(server, root)
        s.problems.extend(mcp.tools_problems(server.tools()))
        anchor = f"code://{REPO}/timer.py#L1@{pin}"
        code = s.ask("pinned code", "read", {"anchor": anchor})
        repo = oracle.Repo(root, REPO)
        expected = oracle.git(repo.mirror, "show", f"{pin}:timer.py")
        require(repo.head == head and head != pin and code["loc"]["commit"] == pin
                and code["text"] == expected, "pinned read differs from Git")
        note = s.ask("source", "read", {"vault": "org", "note": "sources/" + source.name})
        require(note["text"].encode() == source.read_bytes(), "source bytes differ")
        require(not s.problems, s.problems)
        passed(root, rows, "source_read", source_bytes=source.stat().st_size, pin=pin, head=head)

        target = dict(vault="org", note="timer.md")
        write = s.ask("write", "note_append", dict(
            target, title="Timer", model=session.MODEL, verbosity="detailed",
            observations=[dict(category="fact", provenance="inferred",
                               text=f"The earlier timer used twelve minutes {anchor}")]))
        session.check_author(s, "write", write["author"], "org")
        session.check_log(s, "write", write, "org")
        saved = s.ask("read back", "read", dict(target, verbosity="detailed"))
        require(len(write["written"]) == len(saved["lines"]) == 1
                and anchor in saved["text"] and saved["loc"]["checksum"] == write["checksum"]
                and saved["lines"][0]["write_id"] == write["write_id"]
                and saved["lines"][0]["loc"]["line_id"] == write["written"][0]["line_id"]
                and saved["text"].encode() == (root / "vaults/org/timer.md").read_bytes(),
                "write was not served intact")
        hits = s.ask("find the write", "search", dict(query="earlier timer", scope=["notes"]))
        require(any(hit["loc"].get("note") == target["note"] for hit in hits["hits"]), "missing hit")
        edges = s.ask("served evidence", "links", dict(target, kind=["evidence"], direction="out"))
        require([edge["to"] for edge in edges["edges"]] == [note["loc"], code["loc"]],
                "missing or incorrect source evidence")
        require(not s.problems, s.problems)
        known = {message: n for (tool, message, _), n in zip(session.KNOWN, s.known)
                 if tool == "note_append"}
        for message, count in known.items():
            require(count, f"known difference no longer occurs: {message}")

        # As in session.py, replay answers from the final state of the vault.
        final = []
        for record in s.records:
            tool = record["tool"]
            if tool != "note_append":
                ok, body, _ = server.call(tool, record["args"])
                require(ok and body == record["body"], record["label"])
                s.shape(record["label"], tool, record["args"], ok, body)
                final.append(dict(record, body=body))
        require(not s.problems, s.problems)
    finally:
        require(server.close() == 0, "server failed on shutdown")
    passed(root, rows, "write", lines=len(saved["lines"]), known_shape_counts=known)
    return final


def main(binary, work, source_file):
    root = work / "session"
    rows = {}
    commits, source = setup(binary, root, source_file)
    passed(root, rows, "setup")
    final = capture(binary, root, commits, source, rows)
    (work / "answers.json").write_text(json.dumps({"final": final}))
    shutil.rmtree(root / "index")
    sync(binary, root)


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
