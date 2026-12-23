#!/usr/bin/env python3
"""Remove one kind of provenance record at a time from a restored copy and compare what
Exograph answers with what check.py finds. Synthetic data in a temporary directory."""

import argparse
from copy import deepcopy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check  # noqa: E402

# The complete copy of eval/restore (issue #382) is the control.
spec = importlib.util.spec_from_file_location("restore", HERE.parent / "restore/run.py")
restore = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restore)
expect = restore.expect

LEGACY = {"vault": "org", "note": "legacy.md"}
HANDOVER = {"vault": "org", "note": "handover.md"}
NOTES = {"timing": restore.SHARED, "handover": HANDOVER, "legacy": LEGACY}

# Lines and records in the forms of older versions: a stamp with no author id, no stamp
# at all, and a version 1 record (contract 5.1) whose entry has no `order`.
OLD_LINE = ("- [fact] The old oven ran hot. #stated (by:claude-code@015ee0e9 2026-11-30) "
            "(unsourced - owner fiat, bench test) (2026-11-30)")
LEGACY_TEXT = f"""# Legacy

- [fact] The first oven had no fan. #stated (by:claude 2026-10-02) (2026-10-02)
- [fact] Nobody signed this one. #stated (2026-10-03)
{OLD_LINE}
"""
RECORD_V1 = """---
type: author
id: 015ee0e9
kind: ai
principal: alex
agent: claude-code
model: anthropic/claude-fable-5-2
model_trust: client-reported
harness: claude-code 2.1.332
harness_trust: client-reported
created: 2026-11-30
---
"""
ENTRY_V1 = {
    "v": 1, "id": "8c41d2e09a7b.1", "time": "2026-11-30T22:14:05Z", "session": "8c41d2e09a7b",
    "author": "015ee0e9", "note": LEGACY["note"], "before": None, "after": "sha256:" + "0" * 64,
    "lines": [OLD_LINE],
    "read_set": {"code": [], "commits": [], "notes": [], "tools": {"search": 1}},
}
NEVER_RECORDED = dict(lines_without_a_stamp=1, stamps_without_an_author_id=1,
                      entries_without_an_order=1, records_without_a_chain=1)


def decision(text):
    return [{"category": "decision", "text": text, "provenance": "stated",
             "unsourced": "Kitchen meeting"}]


def seed(binary, root, upstream):
    """The root of eval/restore, then the legacy note, two more writes by Scout for Alice
    in one new session, and one by Bob."""
    _, first, _, head = restore.seed(binary, root, upstream)
    org = root / "vaults/org"
    (org / LEGACY["note"]).write_text(LEGACY_TEXT)
    (org / ".exograph/authors/015ee0e9.md").write_text(RECORD_V1)
    log = org / f".exograph/writes/2026-11/{ENTRY_V1['session']}.jsonl"
    log.parent.mkdir()
    log.write_text(json.dumps(ENTRY_V1) + "\n")

    writes = [first]
    server = restore.mcp.Server(binary, root, ["--as", "agent:scout", "--for", "person:alice"])
    try:
        server.handshake()
        ok, body, _ = server.call("read", restore.PRIVATE)
        expect(ok, True, body)
        for text in ("Check at ten minutes.", "Turn the tray once."):
            ok, body, _ = server.call("note_append", dict(
                restore.SHARED, observations=decision(text), verbosity="detailed",
                expected_checksum=writes[-1]["checksum"]))
            expect(ok, True, body)
            writes.append(body)
    finally:
        result = server.close()
    expect(result, 0, "server shutdown")
    writes.append(restore.call(binary, root, "note_append", dict(
        HANDOVER, title="Handover", observations=decision("Bob takes the ovens.")), "bob"))
    return writes, head


def observe(binary, root):
    answers = {}
    for person in ("alice", "bob"):
        answers[person] = {"status": restore.call(binary, root, "status", {}, person)}
        for name, note in NOTES.items():
            answers[person][name] = {
                "read": restore.call(binary, root, "read", dict(note, verbosity="detailed"),
                                     person),
                "links": restore.call(binary, root, "links", dict(
                    note, kind=["evidence"], direction="out"), person)}
    return answers


def check_baseline(answers, writes):
    """Empty or equally wrong answers on both sides would prove nothing."""
    for person, private in (("alice", 3), ("bob", 0)):
        lines = answers[person]["timing"]["read"]["lines"]
        expect([line["write_id"] for line in lines], [w["write_id"] for w in writes[:3]], "writes")
        for line in lines:
            expect(line["author"], writes[0]["author"], "author")
        edges = answers[person]["timing"]["links"]["edges"]
        expect(sum(edge["to"].get("vault") == "person/alice" for edge in edges), private,
               f"private evidence for {person}")
        line, = answers[person]["handover"]["read"]["lines"]
        expect(line["write_id"], writes[3]["write_id"], "Bob's write")
        lines = answers[person]["legacy"]["read"]["lines"]
        expect([line["author"]["origin"] for line in lines], ["implicit", "implicit", "record"],
               "legacy authors")
        expect([line.get("write_id") for line in lines], [None, None, ENTRY_V1["id"]],
               "legacy writes")
    expect(writes[0]["author"]["chain"], ["person:alice", "agent:scout"], "Scout's chain")


def without_writes(answers, note, lost):
    """The same answers when the entries of the writes `lost` are not in the log."""
    after = deepcopy(answers)
    for views in after.values():
        gone = set()
        for line in views[note]["read"]["lines"]:
            if line["write_id"] in lost:
                del line["write_id"]
                gone.add(line["loc"]["line_id"])
        links = views[note]["links"]
        links["edges"] = [e for e in links["edges"] if e["from"]["line_id"] not in gone]
    return after


def without_author(answers, author, writes):
    """The same answers when Scout's record is gone: the name on the stamp is all that is
    left, so who Scout acted for and with which client is not said."""
    after = without_writes(answers, "timing", {write["write_id"] for write in writes})
    # The version 1 id of the name alone (contract 5.1).
    block = ("exograph-author/1\nkind=ai\nprincipal=kitchen\nagent=scout\n"
             "model=\nmodel_trust=\nharness=\nharness_trust=\n")
    implicit = dict(id=hashlib.sha256(block.encode()).hexdigest()[:8], kind="ai",
                    actor=author["actor"], chain=[author["actor"]], owners={},
                    identity_trust="local", origin="implicit")
    for views in after.values():
        for line in views["timing"]["read"]["lines"]:
            line["author"] = implicit
    return after


def without_read_line(answers, line_id):
    """Alice loses one line's private evidence. Bob never saw it, and loses nothing."""
    after = deepcopy(answers)
    links = after["alice"]["timing"]["links"]
    links["edges"] = [e for e in links["edges"] if e["from"]["line_id"] != line_id
                      or e["to"].get("vault") != "person/alice"]
    return after


def facts(findings):
    return [{key: value for key, value in item.items() if key != "recover"} for item in findings]


def run(binary, fixture, work):
    root, upstream, snapshot = work / "original", work / "upstream", work / "snapshot"
    writes, head = seed(fixture, root, upstream)
    author = writes[0]["author"]
    session = writes[1]["write_id"].split(".")[0]
    restore.backup(root, snapshot)
    before = check.inventory(root)
    shutil.rmtree(root)
    shutil.rmtree(upstream)

    control = work / "control"
    shutil.copytree(snapshot, control)
    restore.rebuild(binary, control, head)
    answers = observe(binary, control)
    check_baseline(answers, writes)
    files = restore.files(control)
    report = check.check(control)
    expect((report["missing"], report["unexplained"]), ([], []), "complete copy")
    expect(check.compare(control, before), [], "complete copy against the inventory")
    expect(report["vaults"], {
        "org": dict(lines=7, author_records=3, write_entries=5, read_lines=0,
                    never_recorded=NEVER_RECORDED),
        "person/alice": dict(lines=1, author_records=1, write_entries=1, read_lines=3,
                             never_recorded=dict.fromkeys(NEVER_RECORDED, 0)),
    }, "control counts")
    for person in ("alice", "bob"):
        vault = answers[person]["status"]["vault"]
        expect((vault["rejected_authors"], vault["skipped"]["unreadable"]), (0, 0), "status")
    expect(restore.files(control), files, "the check changed the root")
    print("CONTROL  Complete copy: no loss found. Four older forms counted, none called a loss.")

    def lose(name, damage, expected, missing=(), unexplained=(), absent=()):
        copy = work / name
        shutil.copytree(snapshot, copy)
        damage(copy)
        restore.rebuild(binary, copy, head)
        expect(observe(binary, copy), expected, f"{name}: answers")
        report = check.check(copy)
        expect(facts(report["missing"]), list(missing), f"{name}: missing")
        expect(facts(report["unexplained"]), list(unexplained), f"{name}: unexplained")
        found = check.compare(copy, before)
        expect({item["file"]: (item["state"], item["lines_before"], item["lines_now"])
                for item in found}, dict(absent), f"{name}: inventory")
        # The recovery instructions: copy back what is named, rebuild, check again.
        for item in found:
            shutil.copy2(snapshot / item["file"], copy / item["file"])
        restore.sync(binary, copy)
        expect(observe(binary, copy), answers, f"{name}: recovered answers")
        report = check.check(copy)
        expect((report["missing"], report["unexplained"], check.compare(copy, before)),
               ([], [], []), f"{name}: recovered")

    def path(vault, write):
        return restore.log_file(snapshot, vault, write["write_id"]).relative_to(snapshot)

    record = Path(f"vaults/org/.exograph/authors/{author['id']}.md")
    lose("author", lambda copy: (copy / record).unlink(),
         without_author(answers, author, writes[:3]),
         missing=[dict(kind="author_record", vault="org", author=author["id"], entries=3, lines=3,
                       file=str(record), state="absent")],
         absent={str(record): ("absent", 12, 0)})
    print("LOSS  Author record: status is unchanged and Scout no longer acts for Alice. "
          "Found: 1 record, 3 writes, 3 lines.")

    log = path("org", writes[1])
    lose("log", lambda copy: (copy / log).unlink(),
         without_writes(answers, "timing", {w["write_id"] for w in writes[1:3]}),
         missing=[dict(kind="write_entry", vault="org", at_least=2, orders=[[2, 3]],
                       writes=[f"{session}.1", f"{session}.2"])],
         unexplained=[dict(kind="unlogged_lines", vault="org", lines=2, notes={"timing.md": 2})],
         absent={str(log): ("absent", 2, 0)})
    print("LOSS  Write log: status is unchanged, two write ids and their evidence are gone. "
          "Found: 2 writes.")

    reads = path("person/alice", writes[2])

    def cut(copy):
        first, _ = (copy / reads).read_text().splitlines(keepends=True)
        (copy / reads).write_text(first)

    lose("read-line", cut, without_read_line(answers, writes[2]["written"][0]["line_id"]),
         missing=[dict(kind="read_line", vault="org", write=writes[2]["write_id"],
                       note="timing.md", named=0, expected=1)],
         absent={str(reads): ("changed", 2, 1)})
    print("LOSS  Cross-vault read line: status and Bob's answers are unchanged, one of Alice's "
          "links is gone. Found: 0 of 1 read notes.")

    last = path("org", writes[3])
    lose("latest-log", lambda copy: (copy / last).unlink(),
         without_writes(answers, "handover", {writes[3]["write_id"]}),
         unexplained=[dict(kind="unlogged_lines", vault="org", lines=1,
                           notes={"handover.md": 1})],
         absent={str(last): ("absent", 1, 0)})
    print("REVIEW  Newest write log: one stamped line has no entry, as after a hand edit. "
          "The inventory settles it.")

    note = Path("vaults/org/handover.md")
    gone = work / "no-trace"
    shutil.copytree(snapshot, gone)
    (gone / last).unlink()
    (gone / note).unlink()
    restore.rebuild(binary, gone, head)
    for person in ("alice", "bob"):
        status = deepcopy(answers[person]["status"])
        status["vault"]["notes"] -= 1
        status["vault"]["lines"] -= 1
        expect(restore.call(binary, gone, "status", {}, person), status, "no trace: status")
        restore.call(binary, gone, "read", HANDOVER, person, missing=True)
    report = check.check(gone)
    expect((report["missing"], report["unexplained"]), ([], []), "no trace")
    expect(sorted(item["file"] for item in check.compare(gone, before)),
           sorted([str(last), str(note)]), "no trace against the inventory")
    print("NO TRACE  Newest write log and its note: the files show nothing. "
          "Only the inventory names both.")
    print("PASS  Every loss had the expected answers and counts, and each file copied back "
          "restored them.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=HERE.parents[1] / "target/release/exograph")
    parser.add_argument("--fixture-binary", type=Path,
                        help="writes the fixture, for a --binary that cannot clone a local path")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        for name in list(os.environ):
            if name.startswith("GIT_"):
                del os.environ[name]
        os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_CONFIG_NOSYSTEM="1")
        binary = args.binary.resolve()
        run(binary, (args.fixture_binary or binary).resolve(), Path(tmp).resolve())
