#!/usr/bin/env python3
"""Does a previewed share reach the team as shown, and nothing else with it?

    python3 design/sharing/run.py --binary target/release/exograph

Plays issue 421 against a real Exograph over MCP stdio, in temporary copies of the
fixture. It never writes in the repository. No model, key or network.

1. A copy made by hand, without the preview: what the tools do today.
2. A previewed share: cancelled, blocked, then confirmed in a session of its own.
3. A later correction, in the private note and then in the team note.
4. A reader who leaves the team, and then the sharer who leaves the organisation.

Every stage ends with the index deleted and rebuilt, and the same answers.
"""

import argparse
from contextlib import contextmanager
import dataclasses
import datetime
import fnmatch
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from preview import FIXTURE, Draft, checksum, organisation, preview
import mcp
from compare import reach

CLIENT = ("share-preview", "1")
PEOPLE = ("alice", "bob", "cara", "ivy")
TEAM = "team/platform"
NOTE = "projects/peregrine.md"
BLUE, GREEN, RUNBOOK = "ab17905c6c29", "1bf1d4d38ea5", "900e9ddee912"
WHERE = "platform planning 2026-12-09"
# Words that only Alice's private vault holds. No share may carry one into a vault
# that others read.
PRIVATE = ["Planning call", "planning-2026-11-30", "Dana", "one-to-one", "alice-assistant",
           "5d7befe7", "c9cfa30e", "Vendor renewal", "vendor-renewal", "negotiation",
           "Cara has not agreed", "green queue", "inferred", "hunch"]
NOTHING_SERVED = {"code": [], "commits": [], "notes": [], "tools": {}}
FAILURES = (AssertionError, RuntimeError, LookupError, TypeError, ValueError, AttributeError,
            OSError, subprocess.SubprocessError)


def check(label, got, expected):
    if got != expected:
        raise AssertionError(f"{label}: got {got!r}, expected {expected!r}")


def sync(binary, root):
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   stdout=subprocess.DEVNULL, timeout=120)


def rebuild(binary, root):
    shutil.rmtree(root / "index")
    sync(binary, root)


def identities(chain):
    return [("person:" if name in PEOPLE else "agent:") + name for name in chain]


def flags(chain):
    names = identities(chain)
    return ["--as", names[-1]] + [arg for name in names[:-1] for arg in ("--for", name)]


@contextmanager
def session(binary, root, chain):
    """One server process for one caller. Every answer is checked against the contract's
    shapes, but for the `vault` field of a note_append answer (eval/session.py, KNOWN)."""
    server = mcp.Server(binary, root, flags(chain), check_shapes=True)
    try:
        server.handshake(*CLIENT)
        yield server
    finally:
        status = server.close()
        server.proc.stdout.close()
    check(f"{chain} exit", status, 0)
    check(f"{chain} response shapes",
          [v for v in server.violations if "unknown field 'vault'" not in v], [])


def check_refused(binary, root, chain, reason):
    """A caller that reaches nothing gets no server at all (7.3)."""
    done = subprocess.run([binary, "serve", "--root", root, *flags(chain)], input="",
                          text=True, capture_output=True, timeout=30)
    if done.returncode <= 0 or done.stdout or reason not in done.stderr:
        raise AssertionError(f"{chain} was not refused ({reason}): {done}")


def call(server, tool, args):
    ok, body, _ = server.call(tool, args)
    if not ok:
        raise AssertionError(f"{tool} {args}: {body}")
    return body


def error(server, tool, args, code):
    ok, body, _ = server.call(tool, args)
    check(f"{tool} {args} refused", ok, False)
    check(f"{tool} {args} error", body["error"]["code"], code)
    return body["error"]["message"]


def files(directory):
    """{path: checksum} of every file under a directory, git's own files left out."""
    return {file.relative_to(directory).as_posix(): checksum(file.read_bytes())
            for file in sorted(directory.rglob("*"))
            if file.is_file() and ".git" not in file.relative_to(directory).parts}


def under(tree, vault):
    return {path: value for path, value in tree.items() if path.startswith(vault + "/")}


def log_lines(root, vault):
    lines = []
    for file in sorted((root / "vaults" / vault / ".exograph" / "writes").rglob("*.jsonl")):
        lines += [json.loads(line) for line in file.read_text().splitlines()]
    return lines


def check_no_private_words(root):
    """Nothing Alice kept private is in a file of a vault that others read: every vault
    but her own and her assistant's, git's own files included."""
    for file in sorted((root / "vaults").rglob("*")):
        path = file.relative_to(root / "vaults").as_posix()
        if file.is_file() and not path.startswith(("person/alice/", "agent/alice-assistant/")):
            data = path.encode() + file.read_bytes()
            for word in PRIVATE:
                if word.encode() in data:
                    raise AssertionError(f"{file.relative_to(root)} holds {word!r}")


def find(server, query):
    """Every notes hit of a literal search, as (vault, note, line id, actor, kind). A hit
    on a line that is no observation has no line id and no author."""
    page = call(server, "search", {"query": query, "scope": ["notes"], "mode": "literal",
                                   "limit": 50})
    if any(page.get(key) for key in ("more", "partial", "unindexed", "skipped", "cut")):
        raise AssertionError(f"incomplete search for {query!r}: {page}")
    return sorted((hit["loc"]["vault"], hit["loc"]["note"], hit["loc"].get("line_id", ""),
                   hit.get("by", {}).get("actor", ""), hit.get("by", {}).get("kind", ""))
                  for hit in page["hits"])


def check_hidden(server, vault, note):
    """A note out of reach answers as a vault that never existed (7.3)."""
    got = error(server, "read", {"vault": vault, "note": note}, "not_found")
    absent = error(server, "read", {"vault": "team/nowhere", "note": note}, "not_found")
    check(f"{vault} hidden", got, absent.replace("team/nowhere", vault))


def read_team(server):
    return call(server, "read", {"vault": TEAM, "note": NOTE, "verbosity": "detailed"})


def observation(line, **fields):
    """The request for one stated observation, as a person would type it."""
    return {"category": "decision", "text": line, "provenance": "stated", **fields}


def must_fail(label, action, reason):
    """A control: the check must fail, and for the reason given."""
    try:
        action()
    except AssertionError as failure:
        if reason in str(failure):
            return
        raise
    raise AssertionError(f"control: {label} was not caught")


def confirm(binary, root, shown, after_reading=None):
    """The explicit team write: the previewed request, alone in a new session. The
    answer, the note, the write log and the files touched must be what was shown.
    `after_reading` names a private note to read first, which a control does."""
    before = files(root / "vaults")
    note = shown.request["note"]
    file = root / "vaults" / TEAM / note
    if "title" in shown.request:
        # A note the write creates starts as contract 4.1 shows.
        title, today = shown.request["title"], datetime.date.today().isoformat()
        old_lines = ["---", f"title: {title}", "type: note", "derived: true",
                     "author: alice", f"created: {today}", "---", f"# {title}", "",
                     "## Observations", "", ""]
    else:
        old_lines = file.read_text().split("\n")
    with session(binary, root, ("alice",)) as server:
        if after_reading:
            call(server, "read", {"vault": "person/alice", "note": after_reading})
        body = call(server, "note_append", {**shown.request, "verbosity": "detailed"})
    new_lines = file.read_text().split("\n")
    after = files(root / "vaults")
    note_checksum = checksum(file.read_bytes())
    check("served before the write", body["served"], NOTHING_SERVED)
    check("answer", body, {
        "note": note, "vault": TEAM, "checksum": note_checksum, "write_id": body["write_id"],
        "author": shown.author, "text": [shown.line], "served": NOTHING_SERVED,
        "written": [{"line": new_lines.index(shown.line) + 1, "line_id": shown.line_id}]})
    # The note gained the previewed line and no other byte changed.
    new_lines.remove(shown.line)
    check("note after the write", new_lines, old_lines)
    # Among all the vaults: that note, the sharer's author record and one log file.
    session_id = body["write_id"].split(".")[0]
    record = f"{TEAM}/.exograph/authors/{shown.author['id']}.md"
    check("author record", (root / "vaults" / record).read_text().splitlines()[:-2], [
        "---", "type: author", f"id: {shown.author['id']}", "kind: human",
        "actor: person:alice", "chain: person:alice", "identity_trust: local",
        f"harness: {' '.join(CLIENT)}", "harness_trust: client-reported"])
    changed = sorted({path for path in after if after[path] != before.get(path)} - {record})
    log = f"{TEAM}/.exograph/writes/*/{session_id}.jsonl"
    if len(changed) != 2 or f"{TEAM}/{note}" not in changed or not fnmatch.filter(changed, log):
        raise AssertionError(f"files touched: {changed}")
    check("files removed", set(before) - set(after), set())
    entry = next(e for e in log_lines(root, TEAM) if e.get("id") == body["write_id"])
    for key in ("order", "time"):
        entry.pop(key)
    check("write log", entry, {
        "v": 1, "id": body["write_id"], "session": session_id, "author": shown.author["id"],
        "vault": TEAM, "note": note, "before": shown.request.get("expected_checksum"),
        "after": note_checksum, "lines": [shown.line], "served": NOTHING_SERVED})
    check_no_private_words(root)
    return body


def hand_copy(binary, root):
    """Today, without the preview: a copy typed by hand in Alice's working session."""
    sync(binary, root)
    before = files(root / "vaults")
    with session(binary, root, ("alice",)) as server:
        mine = call(server, "read", {"vault": "person/alice", "note": NOTE})
        blue = next(line for line in mine["text"].split("\n") if "blue queue" in line)
        target = {"vault": TEAM, "note": "hand.md", "title": "Hand copy"}
        # The whole line as words, and its private source: both refused, nothing written.
        error(server, "note_append", {**target, "observations": [observation(
            blue.removeprefix("- [decision] "), unsourced=WHERE)]}, "invalid_line")
        error(server, "note_append", {**target, "observations": [observation(
            "Peregrine exports go through the blue queue",
            sources=[{"title": "Planning call 2026-11-30", "at": "m4"}])]}, "invalid_line")
        check("refused copies write nothing", files(root / "vaults"), before)
        # The words with a link to a private note are accepted as they are.
        landed = call(server, "note_append", {**target, "observations": [observation(
            "The green queue is retired once [[Vendor renewal]] closes", unsourced=WHERE)]})
    with session(binary, root, ("bob",)) as server:
        check("the private title reaches the team", find(server, "Vendor renewal"),
              [(TEAM, "hand.md", landed["written"][0]["line_id"], "person:alice", "human")])
    # The team's log says that something its readers cannot open was served first, and
    # the private vault's log gains a line that names it.
    entry, = log_lines(root, TEAM)
    check("team log", entry["served"],
          {"code": [], "commits": [], "notes": [], "redacted": 1, "tools": {"read": 1}})
    read_line, = log_lines(root, "person/alice")
    check("private log", (read_line["write"], read_line["vault"], read_line["notes"]),
          (landed["write_id"], TEAM, [{"path": NOTE, "checksum": mine["loc"]["checksum"],
                                       "at": 0}]))
    print("  hand copy: citation refused, private title shared, read-set counted")

    # Controls: the checks of a previewed share catch both, and a request that is not
    # sent alone.
    must_fail("a private title in the team vault", lambda: check_no_private_words(root),
              "holds 'Vendor renewal'")
    shown = preview(root, Draft(
        sharer="alice", note=NOTE, line=BLUE, to_vault=TEAM, to_note=NOTE, where=WHERE,
        today=datetime.date.today().isoformat(), client=" ".join(CLIENT)))
    must_fail("a share sent from a working session",
              lambda: confirm(binary, root, shown, after_reading=NOTE),
              "served before the write")
    print("  controls: both are caught by the checks below")


def expected_line(shown, body, **more):
    """The ObsLine a reader is served for a shared line (contract 3.2, 7.6)."""
    said = shown.request["observations"][0]
    line = body["written"][0]["line"]
    return {"anchors": [], "author": shown.author, "category": said["category"],
            "date": said["date"], "provenance": "stated", "sources": [], "pointers": [],
            "unsourced": said["unsourced"], "valid": {"from": said["date"]},
            "write_id": body["write_id"], "written": datetime.date.today().isoformat(),
            "loc": {"vault": TEAM, "note": body["note"], "checksum": body["checksum"],
                    "line_id": shown.line_id, "lines": [line, line]}, **more}


def share(binary, root):
    sync(binary, root)
    before = files(root / "vaults")
    today = datetime.date.today().isoformat()
    draft = Draft(sharer="alice", note=NOTE, line=BLUE, to_vault=TEAM, to_note=NOTE,
                  where=WHERE, today=today, client=" ".join(CLIENT))

    # Cancelled: a preview that is never confirmed leaves every file as it was, and the
    # team finds nothing.
    shown = preview(root, draft)
    check("preview blocks", shown.blocks, [])
    hidden = preview(root, dataclasses.replace(draft, line=GREEN))
    check("hidden link", (hidden.ok, hidden.request, hidden.line), (False, None, None))
    with session(binary, root, ("bob",)) as server:
        check("cancelled: nothing to find", find(server, "blue queue"), [])
    check("cancelled: files", files(root / "vaults"), before)
    print("  cancelled: no file changed, nothing found")

    # A link the team can open is shared into a note the write creates.
    linked = preview(root, dataclasses.replace(
        draft, line=RUNBOOK, to_note="decisions/queues.md", title="Queue decisions"))
    check("linked blocks", (linked.blocks, linked.links),
          ([], [{"link": "[[Runbook]]", "opens": "runbook.md"}]))
    confirm(binary, root, linked)
    with session(binary, root, ("bob",)) as server:
        edges = call(server, "links", {"vault": TEAM, "note": "decisions/queues.md",
                                       "direction": "out"})["edges"]
    check("the link opens the team's note for a reader",
          [(e["kind"], e["name"], e["from"]["line_id"], e["to"]["vault"], e["to"]["note"])
           for e in edges],
          [("relation", "mentions", linked.line_id, TEAM, "runbook.md")])
    check("the private vault is as it was", under(files(root / "vaults"), "person/alice"),
          under(before, "person/alice"))

    # The note changes between the preview and the confirmation: nothing is written,
    # and a new preview is needed.
    with session(binary, root, ("cara",)) as server:
        call(server, "note_append", {
            "vault": TEAM, "note": NOTE, "expected_checksum": shown.request["expected_checksum"],
            "observations": [observation("Peregrine exports are checked weekly",
                                         unsourced="platform stand-up")]})
    stale = files(root / "vaults")
    with session(binary, root, ("alice",)) as server:
        error(server, "note_append", shown.request, "stale_checksum")
    check("a stale preview writes nothing", files(root / "vaults"), stale)
    shown = preview(root, draft)
    check("new preview blocks", shown.blocks, [])
    print("  linked and stale: a link the team can open resolves for them, a note that "
          "changed is not written")

    # Confirmed.
    body = confirm(binary, root, shown)
    after = files(root / "vaults")
    check("the private vault is as it was", under(after, "person/alice"),
          under(before, "person/alice"))
    line = body["written"][0]["line"]
    expected = expected_line(shown, body)

    # Who reads it: exactly the callers the preview listed.
    org = organisation(root)
    listed = ({(p,) for p in shown.readers["people"]} | {(a,) for a in shown.readers["agents"]}
              | {(p, a) for a, people in shown.readers["acting"].items() for p in people})
    callers = [(n,) for n in (*org["people"], *org["agents"])] + [
        (p, a) for p in org["people"] for a in org["agents"]]
    answers = {}
    for chain in callers:
        if not reach.reach(org, chain):
            # Every such caller here is an agent that may not act for the person.
            check(f"{chain} listed", chain in listed, False)
            check_refused(binary, root, chain,
                          f"agent:{chain[1]} may not act for person:{chain[0]}")
            continue
        with session(binary, root, chain) as server:
            if chain in listed:
                page = read_team(server)
                check(f"{chain} line", [o for o in page["lines"]
                                        if o["loc"]["line_id"] == shown.line_id], [expected])
                check(f"{chain} text", page["text"].split("\n")[line - 1], shown.line)
                # Alice, and an agent acting for her, also find her private line.
                check(f"{chain} finds it", [hit for hit in find(server, "blue queue")
                                            if hit[0] == TEAM or chain[0] != "alice"],
                      [(TEAM, NOTE, shown.line_id, "person:alice", "human")])
            else:
                check_hidden(server, TEAM, NOTE)
                check(f"{chain} finds nothing", find(server, "blue queue"), [])
            if chain[0] != "alice":
                check_hidden(server, "person/alice", NOTE)
                for word in PRIVATE:
                    check(f"{chain} search {word!r}", find(server, word), [])
            answers[chain] = (chain in listed and page, find(server, "Peregrine"))
    check("readers", sorted(c for c in answers if answers[c][0]), sorted(listed))
    rebuild(binary, root)
    for chain, answer in answers.items():
        with session(binary, root, chain) as server:
            check(f"{chain} after rebuild",
                  (chain in listed and read_team(server), find(server, "Peregrine")), answer)
    print(f"  shared: {len(listed)} callers read the line as previewed, "
          f"{len(answers) - len(listed)} cannot tell it exists, "
          f"{len(callers) - len(answers)} get no server, identical after rebuild")
    return draft, shown, expected


def correct(binary, root, draft, shown, expected):
    today = datetime.date.today().isoformat()
    team_before = under(files(root / "vaults"), TEAM)
    with session(binary, root, ("bob",)) as server:
        seen = read_team(server)

    # Alice corrects her private note. The team line does not change.
    amber = "Peregrine exports go through the amber queue"
    with session(binary, root, ("alice",)) as server:
        mine = call(server, "read", {"vault": "person/alice", "note": NOTE})
        fixed = call(server, "note_append", {
            "note": NOTE, "expected_checksum": mine["loc"]["checksum"], "observations": [
                observation(f"{amber} [[Peregrine#^{BLUE}]]", category="supersedes",
                            unsourced="one-to-one with Dana 2026-12-12", date=today)]})
    check("a private correction leaves the team vault alone",
          under(files(root / "vaults"), TEAM), team_before)
    with session(binary, root, ("bob",)) as server:
        check("the team still reads the first line", read_team(server), seen)

    # Sharing the correction as it stands is blocked: it points at a private line.
    private = files(root / "vaults")
    again = dataclasses.replace(draft, line=fixed["written"][0]["line_id"],
                                where="platform planning 2026-12-12")
    blocked = preview(root, again)
    check("pointer to a private line", (blocked.ok, blocked.request), (False, None))
    # Pointing at the team line instead, it is an ordinary share.
    second = preview(root, dataclasses.replace(
        again, text=f"{amber} [[Peregrine#^{shown.line_id}]]"))
    check("correction blocks", second.blocks, [])
    check("correction link", second.links,
          [{"link": f"[[Peregrine#^{shown.line_id}]]", "opens": NOTE}])
    body = confirm(binary, root, second)
    check("the private vault is as it was", under(files(root / "vaults"), "person/alice"),
          under(private, "person/alice"))

    # The team sees both lines, and which one replaces which.
    new = expected_line(second, body, pointers=[{
        "type": "supersedes", "target": "Peregrine", "line_id": shown.line_id,
        "resolved": True}])
    old = dict(expected, superseded_by=[new["loc"]],
               valid={"from": expected["valid"]["from"], "to": today},
               loc=dict(expected["loc"], checksum=body["checksum"]))
    with session(binary, root, ("bob",)) as server:
        seen = read_team(server)
    check("both lines", [o for o in seen["lines"]
                         if o["loc"]["line_id"] in (shown.line_id, second.line_id)], [old, new])
    check("superseded", seen["superseded"], [{"line": old["loc"]["lines"][0],
                                              "by": [new["loc"]]}])
    rebuild(binary, root)
    with session(binary, root, ("bob",)) as server:
        check("correction after rebuild", read_team(server), seen)
    print("  corrected: a private correction stays private, a shared one supersedes")
    return seen


def edit_config(root, old, new):
    path = root / "exograph.toml"
    text = path.read_text()
    check(f"config holds {old!r}", text.count(old), 1)
    path.write_text(text.replace(old, new))


def depart(binary, root, seen):
    amber = "Peregrine exports go through the amber queue"
    private = under(files(root / "vaults"), "person/alice")

    # Bob keeps his own note of the decision, then leaves the team. A server of his
    # that was already running reads on until it is closed.
    with session(binary, root, ("bob",)) as running:
        kept = call(running, "note_append", {"note": "kept.md", "title": "Kept", "observations": [
            observation(amber, unsourced="read in the platform notes")]})
        edit_config(root, '[people.bob]\nteams = ["platform"]\n', "[people.bob]\n")
        check("a running server reads on", read_team(running), seen)
    sync(binary, root)
    mine = [("person/bob", "kept.md", kept["written"][0]["line_id"], "person:bob", "human")]
    with session(binary, root, ("bob",)) as server:
        check("vaults after leaving", call(server, "status", {})["server"]["vaults"],
              ["org", "person/bob"])
        check_hidden(server, TEAM, NOTE)
        check("only his own copy", (find(server, "amber queue"), find(server, "Peregrine")),
              (mine, mine))
    check("bob is no longer listed", preview(root, Draft(
        sharer="alice", note=NOTE, line=BLUE, to_vault=TEAM, to_note=NOTE, where=WHERE,
        today="2026-12-10")).readers["people"], ["alice", "cara"])

    # Alice leaves the organisation. Her line stays, as she wrote it.
    edit_config(root, '[people.alice]\nteams = ["platform"]\n\n', "")
    sync(binary, root)
    check_refused(binary, root, ("alice",), "person:alice is not under [people]")
    with session(binary, root, ("cara",)) as server:
        check("the team reads what it read", read_team(server), seen)
        check_hidden(server, "person/alice", NOTE)
        # She can no longer correct it. A member of the team can.
        final = call(server, "note_append", {
            "vault": TEAM, "note": NOTE, "expected_checksum": seen["loc"]["checksum"],
            "observations": [observation(
                f"Peregrine exports go back to the blue queue "
                f"[[Peregrine#^{seen['lines'][-1]['loc']['line_id']}]]",
                category="supersedes", unsourced="platform stand-up")]})
        after = read_team(server)
    last = after["lines"][-2]
    check("superseded by a team member",
          ([loc["line_id"] for loc in last["superseded_by"]], last["author"],
           after["lines"][-1]["author"]["actor"]),
          ([final["written"][0]["line_id"]], seen["lines"][-1]["author"], "person:cara"))
    check("nobody wrote in the private vault", under(files(root / "vaults"), "person/alice"),
          private)

    # Whoever joins the team later reads every line shared before.
    with session(binary, root, ("ivy",)) as server:
        check_hidden(server, TEAM, NOTE)
    edit_config(root, "[people.ivy]\n", '[people.ivy]\nteams = ["platform"]\n')
    sync(binary, root)
    with session(binary, root, ("ivy",)) as server:
        check("a later member reads it all", read_team(server), after)
        check_hidden(server, "person/alice", NOTE)
    check_no_private_words(root)
    rebuild(binary, root)
    for name in ("cara", "ivy"):
        with session(binary, root, (name,)) as server:
            check(f"{name} after rebuild", read_team(server), after)
    print("  departed: the reader loses the vault, the sharer's line and author stay, "
          "a later member reads them")


def evaluate(binary, directory):
    print("without the preview")
    today = directory / "today"
    shutil.copytree(FIXTURE, today)
    hand_copy(binary, today)
    print("with the preview")
    root = directory / "proposed"
    shutil.copytree(FIXTURE, root)
    draft, shown, expected = share(binary, root)
    seen = correct(binary, root, draft, shown, expected)
    depart(binary, root, seen)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default=Path(__file__).resolve().parents[2]
                        / "target/release/exograph")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="exograph-sharing-") as directory:
            evaluate(args.binary, Path(directory))
    except FAILURES as error_:
        print(error_, file=sys.stderr)
        print("FAIL")
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
