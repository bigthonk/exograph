#!/usr/bin/env python3
"""Remove provenance records from fresh restored copies and compare what
Exograph answers with what check.py finds. Synthetic data in a temporary directory."""

import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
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
APPROVER = "person:bob"
CHOICE = "Hand the ovens over to Bob."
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
AUTHOR_V1 = dict(
    id="015ee0e9", kind="ai", actor="agent:claude-code", chain=["agent:claude-code"],
    owners={"agent:claude-code": "person:alex"}, identity_trust="local",
    model="anthropic/claude-fable-5-2", model_trust="client-reported",
    harness="claude-code 2.1.332", harness_trust="client-reported", origin="record")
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


def append_session(binary, root, caller, read, *notes):
    """Keep the detailed receipts for one session's write log."""
    writes = []
    server = restore.mcp.Server(binary, root, caller)
    try:
        server.handshake()
        ok, body, _ = server.call("read", read)
        expect(ok, True, body)
        for note in notes:
            if writes and note["note"] == writes[-1]["note"]:
                note["expected_checksum"] = writes[-1]["checksum"]
            ok, body, _ = server.call("note_append", dict(note, verbosity="detailed"))
            expect(ok, True, body)
            writes.append(body)
    finally:
        result = server.close()
    expect(result, 0, "server shutdown")
    return writes


def seed(binary, root, upstream):
    """The root of eval/restore, then the legacy note, two more writes by Scout for Alice
    in one new session, and one by Bob."""
    private, first, anchor, head = restore.seed(binary, root, upstream)
    org = root / "vaults/org"
    (org / LEGACY["note"]).write_text(LEGACY_TEXT)
    (org / ".exograph/authors/015ee0e9.md").write_text(RECORD_V1)
    log = org / f".exograph/writes/2026-11/{ENTRY_V1['session']}.jsonl"
    log.parent.mkdir(exist_ok=True)
    log.write_text(json.dumps(ENTRY_V1, separators=(",", ":")) + "\n")

    scout = append_session(
        binary, root, ["--as", "agent:scout", "--for", "person:alice"], restore.PRIVATE,
        dict(restore.SHARED, expected_checksum=first["checksum"],
             observations=decision("Check at ten minutes.")),
        dict(restore.SHARED, observations=decision("Turn the tray once.")))
    bob = append_session(binary, root, ["--as", APPROVER], restore.SOURCE,
                         dict(HANDOVER, title="Handover",
                              observations=decision("I approve the handover of the ovens to me.")))
    return private, [first, *scout, *bob], anchor, head


def named(actor, agent, kind):
    """The author when a stamp's name is all there is (contract 5.1)."""
    block = (f"exograph-author/1\nkind={kind}\nprincipal=kitchen\nagent={agent}\n"
             "model=\nmodel_trust=\nharness=\nharness_trust=\n")
    return dict(id=hashlib.sha256(block.encode()).hexdigest()[:8], kind=kind, actor=actor,
                chain=[actor], owners={}, identity_trust="local", origin="implicit")


def ask(binary, root, tool, args, person):
    """The answer, or the error code."""
    result = subprocess.run([binary, "call", "--root", root, "--as", "person:" + person,
                             tool, json.dumps(args)], capture_output=True, text=True)
    body = json.loads(result.stdout)
    expect(result.returncode, 1 if "error" in body else 0, f"{tool} {args}: {result.stderr}")
    return body["error"]["code"] if "error" in body else body


def observe(binary, root):
    expect(ask(binary, root, "read", dict(restore.PRIVATE, verbosity="detailed"), "bob"),
           "not_found", "Bob cannot read Alice's trial")
    answers = {}
    for person in ("alice", "bob"):
        answers[person] = {"status": ask(binary, root, "status", {}, person)}
        for name, note in NOTES.items():
            answers[person][name] = {
                "read": ask(binary, root, "read", dict(note, verbosity="detailed"), person),
                "links": ask(binary, root, "links",
                             dict(note, kind=["evidence"], direction="out"), person)}
    return answers


def digest(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def check_baseline(root, answers, private, writes, anchor):
    """Empty or equally wrong answers on both sides would prove nothing."""
    org = root / "vaults/org"
    recipe = dict(restore.SOURCE, checksum=digest(org / restore.SOURCE["note"]))
    trial = dict(restore.PRIVATE, checksum=private["checksum"])
    code = dict(repo=restore.REPO, path="timer.py", lines=[1, 1], commit=anchor.split("@")[1])
    # What the session of each write was served, in the order of the index.
    served = {"timing": [[recipe, trial, code], [trial], [trial]], "handover": [[recipe]]}
    for person in ("alice", "bob"):
        seen = answers[person]
        for name, note in NOTES.items():
            text = (org / note["note"]).read_text()
            expect(seen[name]["read"]["text"], text, f"{name}: text")
            expect(seen[name]["links"]["more"], False, f"{name}: links")
        for name, of in (("timing", writes[:3]), ("handover", writes[3:])):
            text = (org / NOTES[name]["note"]).read_text().splitlines()
            edges = []
            lines = seen[name]["read"]["lines"]
            expect(len(lines), len(of), name)
            for line, write, targets in zip(lines, of, served[name]):
                at = text.index(write["text"][0]) + 1
                loc = dict(NOTES[name], checksum=digest(org / NOTES[name]["note"]), lines=[at, at],
                           line_id=write["written"][0]["line_id"])
                expect((line["loc"], line["write_id"], line["author"]),
                       (loc, write["write_id"], write["author"]), name)
                by = dict(actor=write["author"]["actor"], kind=write["author"]["kind"])
                edges += [{"kind": "evidence", "depth": 1, "by": by, "from": loc, "to": target}
                          for target in targets if person == "alice" or target is not trial]
            expect(seen[name]["links"]["edges"], edges, f"{name}: evidence for {person}")
        expect([(line.get("write_id"), line["author"]) for line in seen["legacy"]["read"]["lines"]],
               [(None, named("agent:claude", "claude", "unknown")),
                (None, named("agent:unknown", "unknown", "unknown")),
                (ENTRY_V1["id"], AUTHOR_V1)], "legacy")
        expect(seen["legacy"]["links"]["edges"], [], "legacy evidence")
        expect(seen["status"]["vault"], dict(
            notes=5 if person == "alice" else 4, lines=8 if person == "alice" else 7, defects=2,
            drifted=1, rejected_authors=0, skipped=dict(oversize=0, unreadable=0)), "status")
    client = dict(harness="exograph-eval 0.1", harness_trust="client-reported",
                  identity_trust="local", origin="record")
    scout = dict(client, kind="ai", actor="agent:scout", chain=["person:alice", "agent:scout"],
                 owners={"agent:scout": "person:alice"})
    bob = dict(client, kind="human", actor="person:bob", chain=["person:bob"], owners={})
    for write, author in zip(writes, (scout, scout, scout, bob)):
        # The id is the hash of the fields (contract 7.5).
        block = (f"exograph-author/2\nkind={author['kind']}\nchain={' > '.join(author['chain'])}\n"
                 f"owners={'; '.join(f'{a}={b}' for a, b in author['owners'].items())}\n"
                 "identity_trust=local\nmodel=\nmodel_trust=\n"
                 f"harness={author['harness']}\nharness_trust=client-reported\n")
        expect(write["author"], dict(author, id=hashlib.sha256(block.encode()).hexdigest()[:8]),
               "author")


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


def without_author(answers, note, writes, implicit):
    """Only the name on the stamp remains."""
    after = without_writes(answers, note, {write["write_id"] for write in writes})
    for views in after.values():
        for line in views[note]["read"]["lines"]:
            line["author"] = implicit
    return after


def without_read_line(answers, line_id):
    """Alice loses one line's private evidence. Bob never saw it, and loses nothing."""
    after = deepcopy(answers)
    links = after["alice"]["timing"]["links"]
    links["edges"] = [e for e in links["edges"] if e["from"]["line_id"] != line_id
                      or e["to"].get("vault") != "person/alice"]
    return after


def without_handover(answers):
    after = deepcopy(answers)
    for views in after.values():
        views["status"]["vault"]["notes"] -= 1
        views["status"]["vault"]["lines"] -= 1
        views["handover"] = {"read": "not_found", "links": "not_found"}
    return after


def facts(findings):
    return [{key: value for key, value in item.items() if key != "recover"} for item in findings]


def kitchen(root, views, receipt):
    """Who takes the ovens? Only Bob's recorded approval authorizes this choice."""
    review = check.approval_review(root, views["handover"]["read"], receipt, APPROVER)
    return dict(choice=CHOICE if review == [] else None, review=review,
                facts=[line["loc"] for line in views["legacy"]["read"]["lines"]
                       if line["category"] == "fact"])


ALICE, BOB = "person:alice", APPROVER
POLICY = {
    "delivery": ("any", (ALICE, BOB)),
    "restart": ("all", (ALICE, BOB)),
    "extension": ("all", (ALICE, BOB)),
    "overtime": ("any", (ALICE, BOB)),
    "inspection": ("any", (ALICE, BOB)),
    "cleanup": ("all", (ALICE,)),
}


def sign_offs(binary, root):
    receipts = {action: {} for action in POLICY}

    def sign(person, votes):
        notes = []
        for action, vote in votes.items():
            note = dict(vault="org", note=f"{action}.md",
                        observations=decision(f"{vote} the {action}."))
            if receipts[action]:
                note["expected_checksum"] = receipts[action][ALICE]["checksum"]
            else:
                note["title"] = action.title()
            notes.append(note)
        writes = append_session(binary, root, ["--as", person], restore.SOURCE, *notes)
        for action, receipt in zip(votes, writes):
            receipts[action][person] = receipt

    sign(ALICE, dict(delivery="Approve", restart="Approve", extension="Deny",
                     overtime="Deny", inspection="Deny", cleanup="Approve"))
    sign(BOB, dict(delivery="Approve", restart="Approve", extension="Approve", overtime="Deny"))
    sign(BOB, dict(inspection="Approve"))  # same author, independent log
    return receipts


def authority(root, reads, receipts, day):
    """Replay the same signed decisions with different evidence of the kitchen role."""
    yesterday = day - timedelta(days=1)
    present = {(ALICE, day): "member"}
    missing = {(ALICE, yesterday): "member"}
    departed = {(ALICE, day): "revoked"}
    alternative = {**departed, (BOB, day): "member"}
    cases = (
        ("member", "cleanup", present, 1, "permitted"),
        ("missing", "cleanup", missing, 1, "hold"),
        ("revoked", "cleanup", departed, 1, "revoked"),
        ("unknown alternative", "delivery", departed, 2, "hold"),
        ("eligible alternative", "delivery", alternative, 2, "permitted"),
        ("both required", "restart", alternative, 2, "revoked"),
    )
    results = []
    for name, action, roles, count, current in cases:
        rule, reviewers = POLICY[action]
        for policy, expected in (("fixed-at-adoption", "permitted"), ("current-member", current)):
            history, permission = check.authority_review(
                root, reads[action], action, rule, reviewers, receipts[action],
                policy=policy, action_date=day, membership=roles)
            expect(history, ("approved", count, 0), f"{name} {policy} attribution")
            expect(permission, expected, f"{name} {policy} permission")
            results.append(f"AUTHORITY  {day} {action} ({name}) {policy}: "
                           f"{history[1]} verified, {permission}")
    return results


def project(binary, snapshot, work, head, receipts):
    """Rebuild each loss separately. Compare the outcome and both verified counts."""
    bob = receipts["delivery"][BOB]
    record = Path("vaults/org/.exograph/authors") / f"{bob['author']['id']}.md"
    log = restore.log_file(snapshot, "org", bob["write_id"]).relative_to(snapshot)
    complete = dict(delivery=("approved", 2, 0), restart=("approved", 2, 0),
                    extension=("denied", 1, 1), overtime=("denied", 0, 2),
                    inspection=("approved", 1, 1), cleanup=("approved", 1, 0))
    without_log = dict(complete, delivery=("approved", 1, 0), restart=("hold", 1, 0),
                       extension=("denied", 0, 1), overtime=("hold", 0, 1))
    without_record = dict(without_log, inspection=("hold", 0, 1))

    day = datetime.now(timezone.utc).date() + timedelta(days=1)

    def verify(root, expected, *, check_authority=False):
        for person in ("alice", "bob"):
            results, reads = {}, {}
            for action, (rule, reviewers) in POLICY.items():
                note = dict(vault="org", note=f"{action}.md", verbosity="detailed")
                reads[action] = ask(binary, root, "read", note, person)
                results[action] = check.decision_review(
                    root, reads[action], action, rule, reviewers, receipts[action])
            expect(results, expected, f"{root.name} for {person}")
            if check_authority:
                rows = authority(root, reads, receipts, day)
                if person == "alice":
                    print(*rows, sep="\n")
        return results

    for name, lost, expected in (("complete", (), complete),
                                 ("record", (record,), without_record),
                                 ("log", (log,), without_log),
                                 ("both", (record, log), without_record)):
        root = work / f"project-{name}"
        shutil.copytree(snapshot, root)
        for path in lost:
            (root / path).unlink()
        restore.rebuild(binary, root, head)
        results = verify(root, expected, check_authority=not lost)
        print(f"PROJECT  {name} (approvals/denials): " + ", ".join(
            f"{action} {outcome} {yes}/{no}" for action, (outcome, yes, no) in results.items()))
        if lost:
            for path in lost:
                shutil.copy2(snapshot / path, root / path)
            restore.sync(binary, root)
            verify(root, complete)
    print("PASS  Both readers recovered all six decisions after each repair.")


def run(binary, fixture, work):
    root, upstream, snapshot = work / "original", work / "upstream", work / "snapshot"
    private, writes, anchor, head = seed(fixture, root, upstream)
    author = writes[0]["author"]
    session = writes[1]["write_id"].split(".")[0]
    restore.backup(root, snapshot)
    before = check.inventory(root)
    receipts = sign_offs(fixture, root)
    project_snapshot = work / "project"
    restore.backup(root, project_snapshot)
    shutil.rmtree(root)
    shutil.rmtree(upstream)

    control = work / "control"
    shutil.copytree(snapshot, control)
    restore.rebuild(binary, control, head)
    answers = observe(binary, control)
    check_baseline(control, answers, private, writes, anchor)
    files = restore.files(control)
    receipt = writes[3]
    baseline = kitchen(control, answers["alice"], receipt)
    expect((baseline["choice"], baseline["review"], len(baseline["facts"])),
           (CHOICE, [], 3), "complete handover")

    def check_choice(root, current, name, reason=None):
        expected = dict(baseline)
        if reason:
            details = {"author_record": dict(author=receipt["author"]["id"]),
                       "write_entry": dict(write=receipt["write_id"])}
            review = None if reason == "unavailable" else [check.finding(
                reason, "org", note=HANDOVER["note"], line_id=receipt["written"][0]["line_id"],
                **details[reason])]
            expected.update(choice=None, review=review)
        for person in ("alice", "bob"):
            result = kitchen(root, current[person], receipt)
            expect(result, expected, f"{name}: handover for {person}")
            if reason and person == "alice":
                review = result["review"]
                print(f"HOLD  {name}: {json.dumps(review) if review else 'unavailable'}")

    check_choice(control, answers, "control")
    report = check.check(control)
    expect((report["missing"], report["unexplained"]), ([], []), "complete copy")
    expect(check.compare(control, before), ([], []), "complete copy against the inventory")
    expect(report["vaults"], {
        "org": dict(lines=7, author_records=3, write_entries=5, read_lines=0, oversize_notes=0,
                    never_recorded=NEVER_RECORDED),
        "person/alice": dict(lines=1, author_records=1, write_entries=1, read_lines=3,
                             oversize_notes=0, never_recorded=dict.fromkeys(NEVER_RECORDED, 0)),
    }, "control counts")
    expect(restore.files(control), files, "the check changed the root")
    print("CONTROL  Complete copy: no loss found. Four older forms counted, none called a loss.")

    def lose(name, damage, expected, missing=(), unexplained=(), gone=(), differs=(), hold=None):
        copy = work / name
        shutil.copytree(snapshot, copy)
        damage(copy)
        restore.rebuild(binary, copy, head)
        if expected == answers:
            raise AssertionError(f"{name}: the loss should change an answer")
        current = observe(binary, copy)
        expect(current, expected, f"{name}: answers")
        check_choice(copy, current, name, hold)
        report = check.check(copy)
        expect(facts(report["missing"]), list(missing), f"{name}: missing")
        expect(facts(report["unexplained"]), list(unexplained), f"{name}: unexplained")
        found = check.compare(copy, before)
        for items, wanted in zip(found, (gone, differs)):
            expect([(item["file"], item["state"], item["lines_before"], item["lines_now"])
                    for item in items], list(wanted), f"{name}: inventory")
        # The recovery instructions: copy back what is named, rebuild, check again.
        for item in found[0] + found[1]:
            shutil.copy2(snapshot / item["file"], copy / item["file"])
        restore.sync(binary, copy)
        recovered = observe(binary, copy)
        expect(recovered, answers, f"{name}: recovered answers")
        check_choice(copy, recovered, f"{name}: recovered")
        report = check.check(copy)
        expect((report["missing"], report["unexplained"], check.compare(copy, before)),
               ([], [], ([], [])), f"{name}: recovered")

    def log(vault, write):
        file = restore.log_file(snapshot, vault, write["write_id"])
        return file.relative_to(snapshot).as_posix()

    record = f"vaults/org/.exograph/authors/{author['id']}.md"
    lose("author", lambda copy: (copy / record).unlink(),
         without_author(answers, "timing", writes[:3], named("agent:scout", "scout", "ai")),
         missing=[dict(kind="author_record", vault="org", author=author["id"], entries=3, lines=3,
                       file=record)],
         gone=[(record, "absent", 12, 0)])
    print("LOSS  Author record: status is unchanged and Scout no longer acts for Alice. "
          "Found: 1 record, 3 writes, 3 lines. Bob's approval still holds.")

    bob = receipt["author"]["id"]
    approval = f"vaults/org/.exograph/authors/{bob}.md"
    lose("approver", lambda copy: (copy / approval).unlink(),
         without_author(answers, "handover", [receipt], named(APPROVER, "bob", "unknown")),
         missing=[dict(kind="author_record", vault="org", author=bob, entries=1, lines=1,
                       file=approval)],
         gone=[(approval, "absent", 11, 0)], hold="author_record")
    print("LOSS  Bob's author record: the text and actor still match, the author is implicit.")

    second = log("org", writes[1])
    lose("log", lambda copy: (copy / second).unlink(),
         without_writes(answers, "timing", {w["write_id"] for w in writes[1:3]}),
         missing=[dict(kind="write_entry", vault="org", at_least=2, orders=[[2, 3]],
                       writes=[f"{session}.1", f"{session}.2"])],
         unexplained=[dict(kind="unlogged_lines", vault="org", lines=2, notes={"timing.md": 2})],
         gone=[(second, "absent", 2, 0)])
    print("LOSS  Write log: status is unchanged, two write ids and their evidence are gone. "
          "Found: 2 writes.")

    reads = log("person/alice", writes[2])

    def cut(copy):
        first, _ = (copy / reads).read_text().splitlines(keepends=True)
        (copy / reads).write_text(first)

    lose("read-line", cut, without_read_line(answers, writes[2]["written"][0]["line_id"]),
         unexplained=[dict(kind="read_line", vault="org", write=writes[2]["write_id"],
                           note="timing.md", named=0, expected=1)],
         differs=[(reads, "changed", 2, 1)])
    print("REVIEW  Cross-vault read line: status and Bob's answers are unchanged, one of Alice's "
          "links is gone. Found: 0 of 1 read notes.")

    last = log("org", writes[3])
    lose("latest-log", lambda copy: (copy / last).unlink(),
         without_writes(answers, "handover", {writes[3]["write_id"]}),
         unexplained=[dict(kind="unlogged_lines", vault="org", lines=1,
                           notes={"handover.md": 1})],
         gone=[(last, "absent", 1, 0)], hold="write_entry")
    print("REVIEW  Newest write log: one stamped line has no entry, as after a hand edit. "
          "The inventory settles it.")

    note = "vaults/org/" + HANDOVER["note"]

    def lose_both(copy):
        (copy / last).unlink()
        (copy / note).unlink()

    lines = (snapshot / note).read_bytes().count(b"\n")
    lose("no-trace", lose_both, without_handover(answers), gone=[(last, "absent", 1, 0)],
         differs=[(note, "absent", lines, 0)], hold="unavailable")
    print("NO TRACE  Newest write log and its note: the files show nothing. "
          "Only the inventory names both.")
    print("PASS  Both readers kept three facts throughout. Every repair restored the original "
          "answers, counts and handover choice.")
    project(binary, project_snapshot, work, head, receipts)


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
