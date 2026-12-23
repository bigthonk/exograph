#!/usr/bin/env python3
"""Exercise local recovery with a real binary and disposable, synthetic data."""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

EVAL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EVAL))
import mcp  # noqa: E402

REPO = "example.test/kitchen/timer"
PRIVATE = {"vault": "person/alice", "note": "trial.md"}
SOURCE = {"vault": "org", "note": "sources/recipe.md"}
SHARED = {"vault": "org", "note": "timing.md"}
EVIDENCE = dict(SHARED, kind=["evidence"], direction="out")
CONFIG = f"""schema = 2
organisation = "kitchen"
[people.alice]
[people.bob]
[agents.scout]
owner = "person:alice"
[[repo]]
id = "{REPO}"
url = "../upstream"
refs = ["HEAD"]
"""


def expect(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def git(directory, *args):
    return subprocess.check_output(["git", "-C", directory, *args], text=True).strip()


def commit(directory):
    git(directory, "add", "-A")
    git(directory, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
        "commit", "-qm", "Fixture snapshot")
    return git(directory, "rev-parse", "HEAD")


def call(binary, root, tool, args, person="alice", missing=False):
    result = subprocess.run([binary, "call", "--root", root, "--as", "person:" + person,
                             tool, json.dumps(args)], capture_output=True, text=True)
    expect(result.returncode, 1 if missing else 0, f"{tool} {args} as {person}: {result.stderr}")
    body = json.loads(result.stdout)
    if missing:
        expect(body["error"]["code"], "not_found", "inaccessible note")
    return body


def sync(binary, root, offline=True):
    args = [binary, "sync", "--root", root]
    if offline:
        args.append("--no-fetch")
    result = subprocess.run(args, stdout=subprocess.PIPE, text=True)
    expect(result.returncode, 0, f"sync: {result.stdout}")
    report = json.loads(result.stdout)
    expect(report["ok"], True, "sync")
    repo, = report["repos"]
    expect(repo["missing_refs"], [], "tracked refs")
    expect(report["vault"]["skipped"]["unreadable"], 0, "unreadable files")
    if offline:
        expect((repo["cloned"], repo["fetched"]), (False, False), "offline rebuild")
    return repo["refs"][0]["new_head"]


def seed(binary, root, upstream):
    upstream.mkdir()
    git(upstream, "init", "-q")
    timer = upstream / "timer.py"
    timer.write_text("minutes = 12\n")
    pin = commit(upstream)
    timer.write_text("minutes = 15\n")
    head = commit(upstream)
    anchor = f"code://{REPO}/timer.py#L1@{pin}"

    root.mkdir()
    (root / "exograph.toml").write_text(CONFIG)
    org = root / "vaults/org"
    (org / "sources").mkdir(parents=True)
    git(org, "init", "-q")
    (org / SOURCE["note"]).write_text("# Recipe\nBake until golden.\n")
    commit(org)
    expect(sync(binary, root, offline=False), head, "mirror head")

    private = call(binary, root, "note_append", dict(
        PRIVATE, title="Trial", observations=[{
            "category": "fact", "text": "The saffron batch browned early.",
            "provenance": "stated", "unsourced": "Personal observation",
        }]))
    commit(root / "vaults/person/alice")

    # Only the fixture owner commits the baseline. Scout's write and both
    # halves of its log must survive without a subsequent commit.
    server = mcp.Server(binary, root, ["--as", "agent:scout", "--for", "person:alice"])
    try:
        server.handshake()
        for args in (PRIVATE, SOURCE, {"anchor": anchor}):
            ok, body, _ = server.call("read", args)
            expect(ok, True, body)
        ok, shared, _ = server.call("note_append", dict(
            SHARED, title="Timing", verbosity="detailed", observations=[{
                "category": "decision", "text": f"Use the earlier timer {anchor}",
                "provenance": "inferred",
            }]))
        expect(ok, True, shared)
    finally:
        result = server.close()
    expect(result, 0, "server shutdown")
    check_untracked(org)
    return private, shared, anchor, head


def check_untracked(org):
    expect(git(org, "status", "--porcelain", "--", SHARED["note"]), "?? timing.md",
           "untracked local note")


def vault_heads(root):
    return {vault: git(root / "vaults" / vault, "rev-parse", "HEAD")
            for vault in ("org", "person/alice")}


def backup(root, dest, committed_only=False):
    dest.mkdir()
    shutil.copy2(root / "exograph.toml", dest)
    shutil.copytree(root / "mirrors", dest / "mirrors")
    if committed_only:
        for vault in ("org", "person/alice"):
            git(dest, "clone", "-q", "--no-local", root / "vaults" / vault, dest / "vaults" / vault)
    else:
        shutil.copytree(root / "vaults", dest / "vaults")


def rebuild(binary, root, head):
    expect(sorted(p.name for p in root.iterdir()), ["exograph.toml", "mirrors", "vaults"],
           "restore inputs")
    expect(sync(binary, root), head, "restored head")


def observe(binary, root, anchor):
    return {
        "private": call(binary, root, "read", dict(PRIVATE, verbosity="detailed")),
        "source": call(binary, root, "read", SOURCE),
        "shared": call(binary, root, "read", dict(SHARED, verbosity="detailed")),
        "code": call(binary, root, "read", {"anchor": anchor}),
        "evidence": call(binary, root, "links", EVIDENCE),
        "bob_shared": call(binary, root, "read", dict(SHARED, verbosity="detailed"), "bob"),
        "bob_private": call(binary, root, "read", PRIVATE, "bob", missing=True),
        "bob_evidence": call(binary, root, "links", EVIDENCE, "bob"),
    }


def log_file(root, vault, write_id):
    session = write_id.split(".")[0]
    logs = root / "vaults" / vault / ".exograph/writes"
    path, = logs.glob(f"*/{session}.jsonl")
    return path


def check_baseline(root, answers, private, shared, anchor, head):
    # Comparing two empty or equally wrong answers would prove nothing.
    for key, target, receipt, actor in (("private", PRIVATE, private, "person:alice"),
                                        ("shared", SHARED, shared, "agent:scout")):
        note = answers[key]
        path = root / "vaults" / target["vault"] / target["note"]
        expect(note["text"].encode(), path.read_bytes(), key)
        line, = note["lines"]
        expect(note["loc"]["checksum"], receipt["checksum"], key)
        expect(line["loc"]["line_id"], receipt["written"][0]["line_id"], key)
        expect(line["write_id"], receipt["write_id"], key)
        expect(line["author"], receipt["author"], key)
        expect(line["author"]["actor"], actor, key)
        expect(line["author"]["origin"], "record", key)
    expect(shared["author"]["chain"], ["person:alice", "agent:scout"], "writer")
    expect(answers["bob_shared"], answers["shared"], "shared visibility")
    expect(answers["source"]["text"], "# Recipe\nBake until golden.\n", "source")
    expect(answers["code"]["text"], "minutes = 12\n", "old code")
    expect(answers["code"]["loc"]["commit"], anchor.split("@")[1], "pin")
    drift, = answers["shared"]["drift"]
    expect((drift["anchor"], drift["drift"], drift["head"]), (anchor, "changed", head), "drift")

    trial, recipe, code = (answers[key]["loc"] for key in ("private", "source", "code"))
    for key, targets in (("evidence", [recipe, trial, code]), ("bob_evidence", [recipe, code])):
        expect(answers[key]["more"], False, key)
        expect([edge["to"] for edge in answers[key]["edges"]], targets, key)

    # Contract 5.2 and 7.5. The private read is absent from the shared
    # log and rejoins its write by id from Alice's own session file.
    served = shared["served"]
    expect(served["code"], [anchor], "served pin")
    expect(served["tools"], {"read": 3}, "served tools")
    hidden, visible = served["notes"]
    expect(hidden, dict(vault="person/alice", path="trial.md", checksum=trial["checksum"]), "trial")
    expect(visible, dict(vault="org", path=SOURCE["note"], checksum=recipe["checksum"]), "recipe")
    write_id = shared["write_id"]
    entry = json.loads(log_file(root, "org", write_id).read_bytes())
    expect(entry["id"], write_id, "logged write")
    expect(entry["served"], dict(served, notes=[visible], redacted=1), "shared log")
    read = json.loads(log_file(root, "person/alice", write_id).read_bytes())
    expect((read["write"], read["vault"]), (write_id, "org"), "private read")
    expect(read["notes"], [dict(path="trial.md", checksum=trial["checksum"], at=0)], "private log")


def files(root):
    """Compare modes and bytes of config, notes, sources, authors and logs."""
    paths = [root / "exograph.toml"]
    vaults = root / "vaults"
    for pattern in ("*.md", "*.jsonl"):
        paths.extend(vaults.rglob(pattern))
    return {path.relative_to(root): (stat.S_IMODE(path.stat().st_mode), path.read_bytes())
            for path in paths}


def run(binary, work):
    root, upstream = work / "original", work / "upstream"
    private, shared, anchor, head = seed(binary, root, upstream)
    expect(sync(binary, root), head, "baseline head")
    before = observe(binary, root, anchor)
    check_baseline(root, before, private, shared, anchor, head)
    original = files(root)
    heads = vault_heads(root)
    # A marker makes accidental inclusion of credential state observable.
    (root / "credentials").mkdir(exist_ok=True)
    (root / "credentials/synthetic").touch()
    clones = work / "clones"
    backup(root, clones, committed_only=True)
    snapshot = work / "snapshot"
    backup(root, snapshot)
    shutil.rmtree(root)
    shutil.rmtree(upstream)

    rebuild(binary, clones, head)
    expect(call(binary, clones, "read", SOURCE), before["source"], "committed source")
    call(binary, clones, "read", SHARED, missing=True)
    session = shared["write_id"].split(".")[0]
    expect(list((clones / "vaults").rglob(f"{session}.jsonl")), [], "uncommitted logs")
    print("CONTROL  Vault clones kept the source but lost the untracked note and both logs.")

    without_write = work / "without-write"
    shutil.copytree(snapshot, without_write)
    log_file(without_write, "org", shared["write_id"]).unlink()
    rebuild(binary, without_write, head)
    note = call(binary, without_write, "read", dict(SHARED, verbosity="detailed"))
    expected = deepcopy(before["shared"])
    del expected["lines"][0]["write_id"]
    expect(note, expected, "note and author without the log")
    expect(call(binary, without_write, "links", EVIDENCE)["edges"], [], "missing evidence")
    print("CONTROL  Without the shared log, text and author survive but write ID and evidence vanish.")

    without_read = work / "without-read"
    shutil.copytree(snapshot, without_read)
    log_file(without_read, "person/alice", shared["write_id"]).unlink()
    rebuild(binary, without_read, head)
    expect(call(binary, without_read, "read", dict(SHARED, verbosity="detailed")),
           before["shared"], "shared write without the private read")
    expect(call(binary, without_read, "links", EVIDENCE)["edges"],
           before["bob_evidence"]["edges"], "missing private evidence")
    print("CONTROL  Without the private read log, only the private evidence link disappears.")

    restored = work / "restored"
    shutil.copytree(snapshot, restored)
    rebuild(binary, restored, head)
    expect(vault_heads(restored), heads, "vault history")
    check_untracked(restored / "vaults/org")
    expect(files(restored), original, "restored files")
    for key, answer in observe(binary, restored, anchor).items():
        expect(answer, before[key], key)
    print("PASS  Offline restore matched file modes and bytes, authors, write IDs, "
          "scoped evidence and pinned code.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=EVAL.parent / "target/release/exograph")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        for name in list(os.environ):
            if name.startswith("GIT_"):
                del os.environ[name]
        os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_CONFIG_NOSYSTEM="1")
        run(args.binary.resolve(), Path(tmp).resolve())
