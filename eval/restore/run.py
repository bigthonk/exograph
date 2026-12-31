#!/usr/bin/env python3
"""Exercise local recovery with a real binary and disposable, synthetic data."""

import argparse
from copy import deepcopy
from hashlib import sha256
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
sys.path.insert(0, str(EVAL.parent / "examples/current-answer"))
from endorsement import endorsement_in  # noqa: E402

REPO = "example.test/kitchen/timer"
PRIVATE = {"vault": "person/alice", "note": "trial.md"}
SOURCE = {"vault": "org", "note": "sources/recipe.md"}
SHARED = {"vault": "org", "note": "timing.md"}
REVIEW = {"vault": "org", "note": "review.md"}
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
        PRIVATE, title="Trial", verbosity="detailed", observations=[{
            "category": "fact", "text": "The saffron batch browned early.",
            "provenance": "stated", "unsourced": "Personal observation",
        }]))
    commit(root / "vaults/person/alice")

    # Only the fixture owner commits the baseline. Scout's write and both
    # halves of its log must survive without a subsequent commit.
    shared = scout_write(binary, root, anchor)
    check_untracked(org)
    return private, shared, anchor, head


def scout_write(binary, root, anchor, previous=None):
    args = dict(SHARED, verbosity="detailed")
    if previous:
        args["expected_checksum"] = previous["checksum"]
        category = "supersedes"
        text = f"Use the new timer {anchor} [[Timing#^{previous['written'][0]['line_id']}]]"
    else:
        args["title"] = "Timing"
        category = "decision"
        text = f"Use the earlier timer {anchor}"
    args["observations"] = [dict(category=category, text=text, provenance="inferred")]
    server = mcp.Server(binary, root, ["--as", "agent:scout", "--for", "person:alice"])
    try:
        server.handshake()
        for target in (PRIVATE, SOURCE, {"anchor": anchor}):
            ok, body, _ = server.call("read", target)
            expect(ok, True, body)
        ok, shared, _ = server.call("note_append", args)
        expect(ok, True, shared)
    finally:
        result = server.close()
    expect(result, 0, "server shutdown")
    expect(shared["text"][0].startswith(f"- [{category}] {text} #inferred "), True, "timer text")
    return shared


def endorse(binary, root, rule, previous=None):
    args = dict(REVIEW, verbosity="detailed", observations=[dict(
        category="endorsed", text=f"Approved [[Timing#^{rule['written'][0]['line_id']}]]",
        provenance="stated", unsourced="Kitchen review")])
    if previous:
        args["expected_checksum"] = previous["checksum"]
    else:
        args["title"] = "Review"
    receipt = call(binary, root, "note_append", args, "bob")
    text = args["observations"][0]["text"]
    expect(receipt["text"][0].startswith(f"- [endorsed] {text} #stated "), True, "approval text")
    return receipt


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


def observe(binary, root, anchor, current):
    answers = {
        "private": call(binary, root, "read", dict(PRIVATE, verbosity="detailed")),
        "source": call(binary, root, "read", SOURCE),
        "shared": call(binary, root, "read", dict(SHARED, verbosity="detailed")),
        "code": call(binary, root, "read", {"anchor": anchor}),
        "current": call(binary, root, "read", {"anchor": current}),
        "evidence": call(binary, root, "links", EVIDENCE),
        "bob_shared": call(binary, root, "read", dict(SHARED, verbosity="detailed"), "bob"),
        "bob_private": call(binary, root, "read", PRIVATE, "bob", missing=True),
        "bob_evidence": call(binary, root, "links", EVIDENCE, "bob"),
    }
    for prefix, person in (("", "alice"), ("bob_", "bob")):
        answers[prefix + "review"] = call(binary, root, "read", dict(REVIEW, verbosity="detailed"),
                                           person)
        for name, note in (("changes", SHARED), ("approvals", REVIEW)):
            answers[prefix + name] = call(binary, root, "links",
                                          dict(note, direction="out", kind=["relation"]), person)
    return answers


def log_file(root, vault, write_id):
    session = write_id.split(".")[0]
    logs = root / "vaults" / vault / ".exograph/writes"
    path, = logs.glob(f"*/{session}.jsonl")
    return path


def check_history(root, note, target, receipts, actor, kind, chain):
    data = (root / "vaults" / target["vault"] / target["note"]).read_bytes()
    expect(note["text"].encode(), data, "note text")
    expect(note["truncated"], False, "complete note")
    expect(note["loc"], dict(target, checksum="sha256:" + sha256(data).hexdigest()), "note")
    expect(note["loc"]["checksum"], receipts[-1]["checksum"], "latest checksum")
    expect(len(note["lines"]), len(receipts), "history length")
    previous = None
    for line, receipt in zip(note["lines"], receipts):
        written, = receipt["written"]
        number = written["line"]
        raw = note["text"].splitlines()[number - 1]
        expect(receipt["text"], [raw], "acknowledged observation")
        line_id = sha256(raw[2:].strip().encode()).hexdigest()[:12]
        expect(written["line_id"], line_id, "line ID")
        expect(line["loc"], dict(note["loc"], lines=[number, number], line_id=line_id), "citation")
        expect(line["author"], receipt["author"], "exact author")
        author = line["author"]
        expect((author["actor"], author["kind"], author["chain"], author["origin"]),
               (actor, kind, chain, "record"), "authority")
        expect(line["write_id"], receipt["write_id"], "write ID")
        entry = json.loads(log_file(root, target["vault"], line["write_id"]).read_bytes())
        expect((entry["id"], entry["author"], entry["vault"], entry["note"], entry["lines"],
                entry["before"], entry["after"]),
               (line["write_id"], author["id"], target["vault"], target["note"], [raw],
                previous, receipt["checksum"]), "logged observation")
        previous = receipt["checksum"]
    return note["lines"]


def edge(kind, line, target, **fields):
    by = {key: line["author"][key] for key in ("actor", "kind")}
    return {"kind": kind, "from": line["loc"], "to": target, "by": by, "depth": 1, **fields}


def check_point(root, answers, rules, reviews, anchors, head):
    # Check against receipts and files before trusting a snapshot as a reference.
    timing = answers["shared"]
    lines = check_history(root, timing, SHARED, rules, "agent:scout", "ai",
                          ["person:alice", "agent:scout"])
    approvals = check_history(root, answers["review"], REVIEW, reviews, "person:bob", "human",
                              ["person:bob"])
    expect(answers["bob_shared"], timing, "shared visibility")
    expect(answers["bob_review"], answers["review"], "review visibility")
    trial, recipe = (answers[key]["loc"] for key in ("private", "source"))
    changes, endorsements = [], []
    replaced = []
    if len(lines) == 2:
        replaced.append(dict(line=lines[0]["loc"]["lines"][0], by=[lines[1]["loc"]]))
    expect(timing.get("superseded", []), replaced, "supersession summary")
    evidence = {"": [], "bob_": []}
    for i, line in enumerate(lines):
        anchor = anchors[i]
        code = answers[("code", "current")[i]]
        expect(code["text"], ("minutes = 12\n", "minutes = 15\n")[i], "timer")
        expect(code["loc"], dict(repo=REPO, path="timer.py", commit=anchor.split("@")[1],
                                 lines=[1, 1]), "pin")
        drift, = line["anchors"]
        expect((drift["anchor"], drift["drift"], drift["head"]),
               (anchor, "none" if i else "changed", head), "drift")
        expect(line["category"], "supersedes" if i else "decision", "rule")
        expect(line["provenance"], "inferred", "rule provenance")
        by = [other["loc"] for other in lines[i + 1:]]
        expect(line.get("superseded_by", []), by, "replaced")
        if i:
            changes.append(edge("relation", line, lines[0]["loc"], name="supersedes"))
        expect(line["pointers"], [pointer("supersedes", lines[0])] if i else [], "replacement")
        check_served(root, rules[i], anchor, trial, recipe)
        for prefix, targets in (("", [recipe, trial, code["loc"]]),
                                ("bob_", [recipe, code["loc"]])):
            evidence[prefix].extend(edge("evidence", line, target) for target in targets)

    expect(timing["drift"], lines[0]["anchors"], "drift summary")
    for approval, rule in zip(approvals, lines):
        expect((approval["category"], approval["provenance"]), ("endorsed", "stated"), "review")
        expect(approval.get("superseded_by", []), [], "active endorsement")
        expect(approval["pointers"], [pointer("endorses", rule)], "endorsement")
        endorsements.append(edge("relation", approval, rule["loc"], name="endorses"))

    for prefix, vaults in (("", ["agent/scout", "org", "person/alice"]),
                           ("bob_", ["org", "person/bob"])):
        for name, edges in (("changes", changes), ("approvals", endorsements),
                            ("evidence", evidence[prefix])):
            expected = dict(edges=edges, more=False, vaults=vaults)
            expect(answers[prefix + name], expected, prefix + name)


def pointer(kind, line):
    return dict(type=kind, target="Timing", line_id=line["loc"]["line_id"], resolved=True)


def action(answers, reference):
    """Alice needs the complete recorded evidence and Bob's approval of the current line."""
    for key in ("shared", "review"):
        lines = answers.get(key, {}).get("lines")
        if not lines or any(not line.get("write_id") for line in lines):
            return "HOLD (missing write evidence)"
    if answers != reference:
        return "HOLD (evidence mismatch)"
    current = [line for line in answers["shared"]["lines"] if not line.get("superseded_by")]
    if len(current) != 1:
        return "HOLD (ambiguous rule)"
    rule, = current
    if not any(line["category"] == "endorsed" and not line.get("superseded_by")
               and line["author"]["actor"] == "person:bob"
               and endorsement_in(answers["review"], line)
               and line["pointers"] == [pointer("endorses", rule)]
               for line in answers["review"]["lines"]):
        return "HOLD (old endorsement)"
    if rule["category"] == "decision":
        return "12 minutes (historical only)"
    return "15 minutes"


def check_served(root, shared, anchor, trial, recipe):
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
    for hidden_value in (trial["note"], trial["checksum"]):
        expect(hidden_value in json.dumps(entry), False, "private reference in shared log")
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
    current = anchor.split("@")[0] + "@" + head
    points = []

    def capture(name, rules, reviews, expected):
        expect(sync(binary, root), head, "baseline head")
        answers = observe(binary, root, anchor, current)
        check_history(root, answers["private"], PRIVATE, [private], "person:alice", "human",
                      ["person:alice"])
        expect(answers["source"]["text"], "# Recipe\nBake until golden.\n", "source")
        check_point(root, answers, rules, reviews, [anchor, current], head)
        expect(action(answers, answers), expected, name)
        snapshot = work / name
        backup(root, snapshot)
        points.append((name, snapshot, files(root), answers, expected))
        return snapshot, answers

    heads = vault_heads(root)
    # A marker makes accidental inclusion of credential state observable.
    (root / "credentials").mkdir(exist_ok=True)
    (root / "credentials/synthetic").touch()
    clones = work / "clones"
    backup(root, clones, committed_only=True)
    first = endorse(binary, root, shared)
    snapshot, before = capture("before correction", [shared], [first],
                               "12 minutes (historical only)")
    correction = scout_write(binary, root, current, shared)
    rules = [shared, correction]
    capture("before reapproval", rules, [first], "HOLD (old endorsement)")
    second = endorse(binary, root, correction, first)
    latest, approved = capture("after reapproval", rules, [first, second], "15 minutes")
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

    for name, snapshot, original, reference, expected_action in points:
        restored = work / ("restored " + name)
        shutil.copytree(snapshot, restored)
        rebuild(binary, restored, head)
        expect(vault_heads(restored), heads, "vault history")
        check_untracked(restored / "vaults/org")
        expect(files(restored), original, "restored files")
        answers = observe(binary, restored, anchor, current)
        for key, answer in answers.items():
            expect(answer, reference[key], key)
        choice = action(answers, reference)
        expect(choice, expected_action, name)
        print(f"RESTORE  {name}: {choice}")
        for key in ("shared", "review"):
            line = answers[key]["lines"][-1]
            print(f"  {line['author']['actor']} {line['loc']['note']}#^{line['loc']['line_id']} "
                  f"write {line['write_id']}")

    check_damage(binary, work, latest, approved, anchor, current, head)
    print("PASS  Offline restore matched file modes and bytes, authors, write IDs, "
          "scoped evidence and pinned code.")


def check_damage(binary, work, latest, approved, anchor, current, head):
    # Damage the latest copy without changing either note or the endorsement pointer.
    second = approved["review"]["lines"][1]
    correction = approved["shared"]["lines"][1]
    wrong_checksum = approved["source"]["loc"]["checksum"]
    for loss in ("missing approval log", "changed private citation"):
        damaged = work / loss
        shutil.copytree(latest, damaged)
        expected = deepcopy(approved)
        if loss == "missing approval log":
            log_file(damaged, "org", second["write_id"]).unlink()
            for key in ("review", "bob_review"):
                del expected[key]["lines"][1]["write_id"]
            hold = "HOLD (missing write evidence)"
        else:
            path = log_file(damaged, "person/alice", correction["write_id"])
            read = json.loads(path.read_bytes())
            read["notes"][0]["checksum"] = wrong_checksum
            path.write_text(json.dumps(read) + "\n")
            citation, = [link["to"] for link in expected["evidence"]["edges"]
                         if link["from"] == correction["loc"]
                         and link["to"] == approved["private"]["loc"]]
            citation["checksum"] = wrong_checksum
            hold = "HOLD (evidence mismatch)"
        rebuild(binary, damaged, head)
        answers = observe(binary, damaged, anchor, current)
        expect(answers, expected, loss)
        choice = action(answers, approved)
        expect(choice, hold, loss)
        print(f"CONTROL  {loss}: {choice}")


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
