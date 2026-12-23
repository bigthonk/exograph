"""The small, offline part of the product session. Run through run.py."""

import json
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
from restore.run import commit, git  # noqa: E402

REPO = "example.test/kitchen/timer"
SOURCE = "sources/export-review-2026-12-08.md"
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


def setup(binary, root):
    source = (EVAL / "context_cost/fixture/vaults/org" / SOURCE).read_bytes()
    path = root / "vaults/org" / SOURCE
    path.parent.mkdir(parents=True)
    path.write_bytes(source)
    (root / "exograph.toml").write_text(CONFIG)
    upstream = root.parent / "upstream"
    upstream.mkdir()
    git(upstream, "init", "-q", "-b", "main")
    (upstream / "timer.py").write_text("minutes = 12\n")
    pin = commit(upstream)
    (upstream / "timer.py").write_text("minutes = 15\n")
    head = commit(upstream)
    git(upstream, "clone", "-q", "--mirror", ".", setup_root.mirror_of(root, REPO))
    sync(binary, root)
    return pin, head, source


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def capture(binary, root, pin, head, source, rows):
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
        note = s.ask("source", "read", {"vault": "org", "note": SOURCE})
        require(note["text"].encode() == source, "source bytes differ")
        require(not s.problems, s.problems)
        rows["source_read"] = dict(status="pass", source_bytes=len(source), pin=pin, head=head)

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
        require(not s.problems, s.problems)
        known = {message: n for (tool, message, _), n in zip(session.KNOWN, s.known)
                 if tool == "note_append"}
        for message, count in known.items():
            require(count, f"known difference no longer occurs: {message}")

        # As in session.py, replay answers from the final state of the vault.
        final = []
        for record in s.records:
            if record["tool"] == "read":
                ok, body, _ = server.call("read", record["args"])
                require(ok and body["text"] == record["body"]["text"], record["label"])
                s.shape(record["label"], "read", record["args"], ok, body)
                final.append(dict(record, body=body))
        require(not s.problems, s.problems)
    finally:
        require(server.close() == 0, "server failed on shutdown")
    rows["write"] = dict(status="pass", lines=len(saved["lines"]), known_shape_counts=known)
    return final


def main(binary, work):
    root = work / "session"
    rows = {}
    try:
        pin, head, source = setup(binary, root)
        rows["setup"] = dict(status="pass")
        final = capture(binary, root, pin, head, source, rows)
        (work / "answers.json").write_text(json.dumps({"final": final}))
        shutil.rmtree(root / "index")
        sync(binary, root)
    finally:
        (work / "session.json").write_text(json.dumps(rows))


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
