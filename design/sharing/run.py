#!/usr/bin/env python3
"""Does a previewed share reach the team as shown, and nothing else with it?

    python3 design/sharing/run.py --binary target/release/exograph

Plays issue 421 against a real Exograph over MCP stdio, in temporary copies of the
fixture. It never writes in the repository. No model, key or network.

1. A copy made by hand, without the preview: what the tools do today.
2. A previewed share: cancelled, blocked, then confirmed in a session of its own.
3. A later correction, in the private note and then in the team note.
4. A reader who leaves the team, and then the sharer who leaves the organisation.

After the share and after the departures, every caller of the fixture is asked again
with the index deleted and rebuilt, and must get the same answers.
"""

import argparse
from contextlib import contextmanager
import dataclasses
import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from preview import FIXTURE, Draft, checksum, line_id, organisation, preview
import mcp
from compare import reach

CLIENT = ("share-preview", "1")
PEOPLE = ("alice", "bob", "cara", "ivy")
TEAM = "team/platform"
NOTE = "projects/peregrine.md"
BLUE, GREEN, RUNBOOK, CONCERN = "ab17905c6c29", "1bf1d4d38ea5", "900e9ddee912", "1dc919f553cf"
WHERE = "platform planning 2026-12-09"
BLUE_WORDS = "Peregrine exports go through the blue queue"
AMBER = "Peregrine exports go through the amber queue"
# What only Alice's private vault holds: words, names, the ids of her lines and of their
# authors, the days they were written, the place cited in her source. A second check,
# after the exact ones in `confirm`: no share may carry one into a vault that others
# read, and no answer may carry one to a caller who does not read her vault.
WORDS = ["Planning call", "planning-2026-11-30", "Dana", "one-to-one", "alice-assistant",
         "5d7befe7", "c9cfa30e", "Vendor renewal", "vendor-renewal", "negotiation",
         "Cara has not agreed", "green queue", "inferred", "hunch"]
PRIVATE = WORDS + [BLUE, GREEN, RUNBOOK, CONCERN, "2026-12-01", "2026-12-02", "@m4", '"m4"']
SEARCHES = ["blue queue", "amber queue", "Peregrine", *WORDS]
NOTHING_SERVED = {"code": [], "commits": [], "notes": [], "tools": {}}
# The one difference from the contract's shapes that is written down (eval/session.py,
# KNOWN): the answer of note_append has a `vault` field.
KNOWN_SHAPE = ": note_append: unknown field 'vault'"
FAILURES = (AssertionError, RuntimeError, LookupError, TypeError, ValueError, AttributeError,
            OSError, subprocess.SubprocessError)


def check(label, got, expected):
    if got != expected:
        raise AssertionError(f"{label}: got {got!r}, expected {expected!r}")


def today():
    return datetime.date.today().isoformat()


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


def callers_of(org):
    """Every identity alone, and every agent acting for every other identity."""
    names = [*org["people"], *org["agents"]]
    return [(name,) for name in names] + [
        (first, agent) for first in names for agent in org["agents"] if agent != first]


@contextmanager
def session(binary, root, chain):
    """One server process for one caller. Every answer is checked against the contract's
    shapes. `reads` is what the model of 7.3 says the caller reads as the session starts."""
    server = mcp.Server(binary, root, flags(chain), check_shapes=True)
    server.reads = sorted(reach.reach(organisation(root), list(chain)))
    try:
        server.handshake(*CLIENT)
        yield server
    finally:
        status = server.close()
        server.proc.stdout.close()
    check(f"{chain} exit", status, 0)
    check(f"{chain} response shapes", [v for v in server.violations if not (
        v.startswith("note_append ") and v.endswith(KNOWN_SHAPE))], [])


def refusal_reason(org, chain):
    """Why a caller that reaches nothing gets no server: identities first, then the
    delegation between them (7.1, 7.3)."""
    names = identities(chain)
    for name, identity in zip(chain, names):
        if identity.startswith("person:"):
            if name not in org["people"]:
                return f"{identity} is not under [people]"
        elif name not in org["agents"]:
            return f'agent "{name}" is not listed under [agents]'
        elif reach.suspended(org, name):
            return f"{identity} is suspended"
    for agent in chain[1:]:
        if not reach.may_act_for(org, agent, chain[0]):
            return f"agent:{agent} may not act for {names[0]}"
    raise AssertionError(f"no reason to refuse {chain}")


def refused(binary, root, chain):
    """A caller that reaches nothing gets no server at all (7.3). The line it is told."""
    reason = refusal_reason(organisation(root), chain)
    done = subprocess.run([binary, "serve", "--root", root, *flags(chain)], input="",
                          text=True, capture_output=True, timeout=30)
    if done.returncode <= 0 or done.stdout or reason not in done.stderr:
        raise AssertionError(f"{chain} was not refused ({reason}): {done}")
    return next(line for line in done.stderr.splitlines() if reason in line)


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


def tree(root):
    """Every file, directory and link under a root, git's own included: the checksum of
    a file, and the kind of anything else."""
    return {path.relative_to(root).as_posix(): (
        "link" if path.is_symlink() else checksum(path.read_bytes()) if path.is_file() else "dir")
        for path in sorted(Path(root).rglob("*"))}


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


def search(server, query):
    """The whole answer of a literal search of the notes. It is complete, and covers
    exactly the vaults the caller reads."""
    page = call(server, "search", {"query": query, "scope": ["notes"], "mode": "literal",
                                   "limit": 50})
    if any(page.get(key) for key in ("more", "partial", "unindexed", "skipped", "cut")):
        raise AssertionError(f"incomplete search for {query!r}: {page}")
    check(f"vaults searched for {query!r}", page["vaults"], server.reads)
    for hit in page["hits"]:
        check(f"a hit for {query!r} is in reach", hit["loc"]["vault"] in server.reads, True)
    return page


def hits(page):
    """The hits of a search, as (vault, note, line id, actor, kind). A hit on a line that
    is no observation has no line id and no author."""
    return sorted((hit["loc"]["vault"], hit["loc"]["note"], hit["loc"].get("line_id", ""),
                   hit.get("by", {}).get("actor", ""), hit.get("by", {}).get("kind", ""))
                  for hit in page["hits"])


def find(server, query):
    return hits(search(server, query))


def check_hidden(server, vault, note):
    """A note out of reach answers as a vault that never existed (7.3): the same
    answer, whole, but for the vault's name. That answer."""
    ok, got, _ = server.call("read", {"vault": vault, "note": note})
    absent = server.call("read", {"vault": "team/nowhere", "note": note})
    check(f"{vault} hidden", (ok, got["error"]["code"]), (False, "not_found"))
    check(f"{vault} hidden as a vault that never existed", (False, json.dumps(got, sort_keys=True)),
          (absent[0], json.dumps(absent[1], sort_keys=True).replace("team/nowhere", vault)))
    return {"hidden": got}


def check_no_private_answer(label, answers):
    """No answer holds anything that only Alice's private vault holds: in the text of a
    note, and in everything else an answer carries (authors, sources, places, paths,
    line ids). No word is excused: what an answer rightly names of her (the vaults
    searched, the caller's own chain) is compared exactly elsewhere and left out here,
    by `rest` and `check_status`."""
    said = json.dumps(answers, ensure_ascii=False, sort_keys=True)
    for word in PRIVATE:
        if word in said:
            raise AssertionError(f"{label}: an answer holds {word!r}")


def outside(found):
    """The hits of every search that are not in Alice's own vault."""
    return [hit for page in found.values() for hit in page["hits"]
            if hit["loc"]["vault"] != "person/alice"]


def check_uncut(label, answer):
    """No object of an answer says that something was cut from it (contract 3.2)."""
    if isinstance(answer, dict):
        check(f"{label}: nothing cut", "cut" in answer, False)
    for part in answer.values() if isinstance(answer, dict) else answer if isinstance(
            answer, list) else []:
        check_uncut(label, part)


def rest(answer, reads):
    """An answer without its list of the vaults searched, which must be the caller's
    reach or, for one note, a vault of it."""
    answer = dict(answer)
    if "vaults" in answer:
        searched = answer.pop("vaults")
        if searched != reads and not (len(searched) == 1 and searched[0] in reads):
            raise AssertionError(f"vaults searched: got {searched!r}, the caller reads {reads!r}")
    return answer


def check_status(root, chain, status):
    """The caller the server says it serves is the whole chain, not its first link, in
    the organisation of the config; what it reads and may write is the model's. Nothing
    else status says holds a private word."""
    served = dict(status["server"])
    model = reach.reach(organisation(root), list(chain))
    writes = served.pop("write_vaults")
    check(f"{chain} served as",
          (served.pop("agent"), served.pop("chain"), served.pop("identity_trust"),
           served.pop("principal"), served.pop("vaults"), sorted(writes)),
          (chain[-1], identities(chain), "local", "example", sorted(model),
           sorted(vault for vault, mode in model.items() if mode == "rw")))
    # The vault a write with no vault named goes to comes first (7.6), if the caller
    # writes it.
    own = reach.default_vault(organisation(root), list(chain))
    check(f"{chain} default write vault", writes[:1] == [own], own in writes)
    check_no_private_answer(f"{chain} status", {**status, "server": served})


def read_team(server):
    return call(server, "read", {"vault": TEAM, "note": NOTE, "verbosity": "detailed"})


def view(binary, root, chain):
    """Everything one caller is answered about the shared note, the private note and the
    words of both, in a session of its own: the answers themselves, whole. For a caller
    that reaches nothing, the refusal."""
    if not reach.reach(organisation(root), list(chain)):
        return {"refused": refused(binary, root, chain)}
    with session(binary, root, chain) as server:
        status = call(server, "status", {})
        check_status(root, chain, status)
        seen = {"status": status["server"]}
        for name, vault in (("team", TEAM), ("private", "person/alice")):
            if vault not in server.reads:
                seen[name] = check_hidden(server, vault, NOTE)
                continue
            # The note as it is on disk, whole, and nothing with it.
            page = seen[name] = call(server, "read", {"vault": vault, "note": NOTE,
                                                      "verbosity": "detailed"})
            data = (root / "vaults" / vault / NOTE).read_bytes()
            check(f"{chain} reads {vault} whole",
                  (page["text"], page["truncated"], page["vaults"], page["loc"]),
                  (data.decode(), False, [vault],
                   {"vault": vault, "note": NOTE, "checksum": checksum(data)}))
            for line in page["lines"]:
                check(f"{chain} line of {vault}", (line["loc"]["vault"], line["loc"]["note"]),
                      (vault, NOTE))
        seen["found"] = {query: search(server, query) for query in SEARCHES}
        reads = server.reads
    if "person/alice" not in reads:
        # Whoever does not read her vault reads and finds nothing she kept: Alice
        # herself does, and an agent acting for her unless its ceiling keeps it out.
        check(f"{chain} private", list(seen["private"]), ["hidden"])
        for word in WORDS:
            check(f"{chain} search {word!r}", seen["found"][word]["hits"], [])
        check_no_private_answer(chain, [rest(seen["team"], reads), seen["private"], *(
            rest(page, reads) for page in seen["found"].values())])
    # What anyone is answered about the team's note holds nothing of hers, and nor
    # does any hit outside her vault, for her and her agents too.
    check_no_private_answer(f"{chain} team note", rest(seen["team"], reads))
    check_no_private_answer(f"{chain} hits", outside(seen["found"]))
    return seen


def reads_team(seen):
    return "lines" in seen.get("team", {})


def views(binary, root, callers):
    return {chain: view(binary, root, chain) for chain in callers}


def check_after_rebuild(binary, root, seen):
    """With the index deleted and built again, every caller is answered as before."""
    rebuild(binary, root)
    for chain, before in seen.items():
        check(f"{chain} after rebuild", view(binary, root, chain), before)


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
    answer and every byte that changed under vaults/ must be what was shown.
    `after_reading` names a private note to read first, which a control does."""
    before = tree(root / "vaults")
    earlier = [entry["order"] for entry in log_lines(root, TEAM)]
    note = shown.request["note"]
    file = root / "vaults" / TEAM / note
    old = file.read_bytes()
    started = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    with session(binary, root, ("alice",)) as server:
        if after_reading:
            call(server, "read", {"vault": "person/alice", "note": after_reading})
        body = call(server, "note_append", {**shown.request, "verbosity": "detailed"})
    ended = datetime.datetime.now(datetime.timezone.utc)
    new = file.read_bytes()
    after = tree(root / "vaults")
    check("served before the write", body["served"], NOTHING_SERVED)

    # The note gained the previewed line, as one whole line, and no other byte changed.
    added = (shown.line + "\n").encode()
    at = new.find(b"\n" + added) + 1
    check("the line is written once", (new.count(added), at > 0), (1, True))
    check("note after the write", new[:at] + new[at + len(added):], old)
    check("answer", body, {
        "note": note, "vault": TEAM, "checksum": checksum(new), "write_id": body["write_id"],
        "author": shown.author, "text": [shown.line], "served": NOTHING_SERVED,
        "written": [{"line": new[:at].count(b"\n") + 1, "line_id": shown.line_id}]})

    # The sharer's author record: written whole on her first share, untouched after.
    session_id, number = body["write_id"].split(".")
    check("the session's first write", (len(session_id), number), (12, "1"))
    record = f"{TEAM}/.exograph/authors/{shown.author['id']}.md"
    if record in before:
        check("author record", after[record], before[record])
    else:
        check("author record", (root / "vaults" / record).read_bytes(), "\n".join([
            "---", "type: author", f"id: {shown.author['id']}", "kind: human",
            "actor: person:alice", "chain: person:alice", "identity_trust: local",
            f"harness: {' '.join(CLIENT)}", "harness_trust: client-reported",
            f"created: {today()}", "---", ""]).encode())

    # The write log: one new file for the session, with one line, which is this write.
    # Under vaults/, git's own files included, nothing else is new or changed: the
    # note, that log file with the directories it needed, and the record when new.
    # Its month is that of the session's start, in UTC (`session_file` in writelog.rs).
    log = f"{TEAM}/.exograph/writes/{started:%Y-%m}/{session_id}.jsonl"
    made = {parent.as_posix() for parent in Path(log).parents} - set(before) - {"."}
    check("files changed", {path for path in after if after[path] != before.get(path)},
          {f"{TEAM}/{note}", log} | ({record} - set(before)) | made)
    check("files removed", set(before) - set(after), set())
    check("the log file is new", log in before, False)
    # Its bytes: the fields in the order of contract 5.2, the next order of the vault,
    # and a time within the call.
    logged = (root / "vaults" / log).read_bytes()
    entry = json.loads(logged)
    written_at = datetime.datetime.strptime(entry["time"], "%Y-%m-%dT%H:%M:%S%z")
    check("log order", entry["order"], max(earlier, default=0) + 1)
    check("log time", started <= written_at <= ended, True)
    check("write log", logged, (json.dumps({
        "v": 1, "id": body["write_id"], "order": entry["order"], "time": entry["time"],
        "session": session_id, "author": shown.author["id"], "vault": TEAM, "note": note,
        "before": shown.request["expected_checksum"], "after": checksum(new),
        "lines": [shown.line], "served": NOTHING_SERVED},
        separators=(",", ":"), ensure_ascii=False) + "\n").encode())
    check("the note that was previewed", checksum(old), shown.request["expected_checksum"])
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
            blue, unsourced=WHERE)]}, "invalid_line")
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
        sharer="alice", note=NOTE, line=BLUE, text=BLUE_WORDS, category="decision",
        date="2026-11-30", to_vault=TEAM, to_note=NOTE, where=WHERE, today=today(),
        client=" ".join(CLIENT)))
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
            "write_id": body["write_id"], "written": today(),
            "loc": {"vault": TEAM, "note": body["note"], "checksum": body["checksum"],
                    "line_id": shown.line_id, "lines": [line, line]}, **more}


def share(binary, root):
    sync(binary, root)
    before = files(root / "vaults")
    draft = Draft(sharer="alice", note=NOTE, line=BLUE, text=BLUE_WORDS, category="decision",
                  date="2026-11-30", to_vault=TEAM, to_note=NOTE, where=WHERE, today=today(),
                  client=" ".join(CLIENT))

    # Cancelled: a preview that is never confirmed leaves every file as it was, and the
    # team finds nothing.
    whole = tree(root)
    shown = preview(root, draft)
    check("preview blocks", shown.blocks, [])
    check("the words are the line's own", shown.words, "an excerpt of the selected line")
    for line, words in ((GREEN, "The green queue is retired once [[Vendor renewal]] closes"),
                        (RUNBOOK, "Queue changes follow the steps in [[Runbook]]")):
        # The words of the line, with a link to a private note, and with a link by
        # title, which the preview does not resolve as the server would.
        hidden = preview(root, dataclasses.replace(draft, line=line, text=words))
        check("hidden link", (hidden.ok, hidden.request, hidden.line, hidden.words),
              (False, None, None, "an excerpt of the selected line"))
    check("cancelled: the root, config, index and git included", tree(root), whole)
    with session(binary, root, ("bob",)) as server:
        check("cancelled: nothing to find", find(server, "blue queue"), [])
    check("cancelled: files", files(root / "vaults"), before)
    print("  cancelled: no file changed, nothing found")

    # A link by the path of a team note is shared, and opens that note for a reader.
    linked = preview(root, dataclasses.replace(
        draft, line=RUNBOOK, text="Queue changes follow the steps in [[runbook]]"))
    check("linked blocks", (linked.blocks, linked.links),
          ([], [{"link": "[[runbook]]", "opens": "runbook.md"}]))
    check("reworded", linked.words, "your own: they are not in the selected line as typed")
    confirm(binary, root, linked)
    with session(binary, root, ("bob",)) as server:
        links = call(server, "links", {"vault": TEAM, "note": NOTE, "direction": "out"})
        reads = server.reads
    check("the link opens the team's note for a reader",
          [(e["kind"], e["name"], e["by"], e["from"]["vault"], e["from"]["note"],
            e["from"]["line_id"], e["to"]["vault"], e["to"]["note"]) for e in links["edges"]],
          [("relation", "mentions", {"actor": "person:alice", "kind": "human"}, TEAM, NOTE,
            linked.line_id, TEAM, "runbook.md")])
    check_no_private_answer("links", rest(links, reads))
    # Controls: a link said to be written by her agent, and a list of vaults searched
    # that is not the caller's, are caught.
    wrong = json.loads(json.dumps(links))
    wrong["edges"][0]["by"]["actor"] = "agent:alice-assistant"
    must_fail("a private author on a link", lambda: check_no_private_answer(
        "control", rest(wrong, reads)), "an answer holds 'alice-assistant'")
    must_fail("another caller's vaults", lambda: rest(
        {**links, "vaults": [*reads, "person/alice"]}, reads), "vaults searched")

    # The note changed between the first preview and its confirmation, and changes
    # again in a colleague's hands: nothing is written, and a new preview is needed.
    stale = files(root / "vaults")
    with session(binary, root, ("alice",)) as server:
        error(server, "note_append", shown.request, "stale_checksum")
    check("a stale preview writes nothing", files(root / "vaults"), stale)
    shown = preview(root, draft)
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
    print("  linked and stale: a link by path opens the team's note, a note that "
          "changed is not written")

    # Confirmed. The same share a second time is blocked: the vault holds the line.
    body = confirm(binary, root, shown)
    again = preview(root, draft)
    check("the same line twice", (again.ok, again.request), (False, None))
    # So is the same share after the line was edited out of the note by hand: the
    # vault's write log still holds it (`written_twice` plays why that matters). This
    # is the log the server wrote, read by the preview.
    with tempfile.TemporaryDirectory(prefix="exograph-sharing-") as directory:
        edited = Path(directory) / "root"
        shutil.copytree(root, edited)
        note = edited / "vaults" / TEAM / NOTE
        note.write_text(note.read_text().replace(shown.line + "\n", ""))
        again = preview(edited, draft)
        check("a line the write log holds", (again.ok, again.request, "write log" in again.blocks[0]),
              (False, None, True))
        shutil.rmtree(edited / "vaults" / TEAM / ".exograph" / "writes")
        check("with no log it is a new line", preview(edited, draft).line, shown.line)
    check("the private vault is as it was", under(files(root / "vaults"), "person/alice"),
          under(before, "person/alice"))
    line = body["written"][0]["line"]
    expected = expected_line(shown, body)
    hit = (TEAM, NOTE, shown.line_id, "person:alice", "human")

    # Who reads it: exactly the callers the preview listed, alone or as a pair.
    org = organisation(root)
    listed = ({(p,) for p in shown.readers["people"]} | {(a,) for a in shown.readers["agents"]}
              | {(first, a) for a, firsts in shown.readers["acting"].items() for first in firsts})
    callers = callers_of(org)
    seen = views(binary, root, callers)
    check("readers", {chain for chain in callers if reads_team(seen[chain])}, listed)
    for chain in callers:
        got = seen[chain]
        if chain in listed:
            check(f"{chain} line", [o for o in got["team"]["lines"]
                                    if o["loc"]["line_id"] == shown.line_id], [expected])
            check(f"{chain} text", got["team"]["text"].split("\n")[line - 1], shown.line)
            # Alice, and an agent acting for her, also find her own notes.
            check(f"{chain} finds it", [h for h in hits(got["found"]["blue queue"]) if not (
                chain[0] == "alice" and h[0] == "person/alice")], [hit])
        elif "refused" not in got:
            check(f"{chain} finds nothing", got["found"]["blue queue"]["hits"], [])
    check_after_rebuild(binary, root, seen)
    # Control: a private place in the metadata of a line Bob is served, the note's text
    # unchanged, is caught.
    for place, caught in (("a talk with Dana", "Dana"), (f"Original {BLUE}", BLUE)):
        leaked = json.loads(json.dumps(seen[("bob",)]["team"]))
        leaked["lines"][0]["unsourced"] = place
        check("the control changes no text", leaked["text"], seen[("bob",)]["team"]["text"])
        must_fail("something private in an answer's metadata",
                  lambda: check_no_private_answer("control", leaked),
                  f"an answer holds {caught!r}")
    # Controls, for a caller who reads the vault of Alice's agent and not her own: a
    # hit said to be written by that agent, and a status that names somebody else or
    # holds a private word in a field no check names, are caught.
    proxy = ("alice", "build-bot")
    reads = sorted(reach.reach(org, list(proxy)))
    check("the control's caller", ("agent/alice-assistant" in reads, "person/alice" in reads),
          (True, False))
    page = json.loads(json.dumps(seen[proxy]["found"]["Peregrine"]))
    page["hits"][-1]["by"]["actor"] = "agent:alice-assistant"
    must_fail("a private author on a hit", lambda: check_no_private_answer(
        "control", rest(page, reads)), "an answer holds 'alice-assistant'")
    # The same on a team hit in an answer to Alice, who reads her own vault as well.
    found = json.loads(json.dumps(seen[("alice",)]["found"]))
    check_no_private_answer("alice hits", outside(found))
    team_hit = next(hit for hit in found["Peregrine"]["hits"]
                    if hit["loc"]["vault"] == TEAM and "by" in hit)
    team_hit["by"]["actor"] = "agent:alice-assistant"
    must_fail("a private author on a team hit for Alice", lambda: check_no_private_answer(
        "control", outside(found)), "an answer holds 'alice-assistant'")
    with session(binary, root, proxy) as server:
        status = call(server, "status", {})
    check_status(root, proxy, status)
    for change, caught in (({"principal": "Dana"}, "served as"), ({"agent": "alice-assistant"}, "served as"),
                           ({"note": "ask Dana"}, "an answer holds 'Dana'")):
        must_fail("a status that says more", lambda: check_status(root, proxy, {
            **status, "server": {**status["server"], **change}}), caught)
    served = [chain for chain in callers if "refused" not in seen[chain]]
    print(f"  shared: {len(listed)} callers read the line as previewed, "
          f"{len(served) - len(listed)} cannot tell it exists, "
          f"{len(callers) - len(served)} get no server, identical after rebuild")
    return draft, shown, expected, callers


def correct(binary, root, draft, shown, expected):
    team_before = under(files(root / "vaults"), TEAM)
    with session(binary, root, ("bob",)) as server:
        seen = read_team(server)

    # Alice corrects her private note. The team line does not change.
    with session(binary, root, ("alice",)) as server:
        mine = call(server, "read", {"vault": "person/alice", "note": NOTE})
        fixed = call(server, "note_append", {
            "note": NOTE, "expected_checksum": mine["loc"]["checksum"], "observations": [
                observation(f"{AMBER} [[Peregrine#^{BLUE}]]", category="supersedes",
                            unsourced="one-to-one with Dana 2026-12-12", date=today())]})
    check("a private correction leaves the team vault alone",
          under(files(root / "vaults"), TEAM), team_before)
    with session(binary, root, ("bob",)) as server:
        check("the team still reads the first line", read_team(server), seen)

    # Sharing the correction as it stands is blocked: it points at a private line, by
    # title or by path.
    private = files(root / "vaults")
    again = dataclasses.replace(draft, line=fixed["written"][0]["line_id"], date=today(),
                                category="supersedes", where="platform planning 2026-12-12")
    for text in (f"{AMBER} [[Peregrine#^{BLUE}]]", f"{AMBER} [[projects/peregrine#^{BLUE}]]",
                 f"{AMBER} [[runbook|#^{shown.line_id}]]", AMBER):
        # The last two point at no line: the server would write them, and they would
        # replace nothing.
        blocked = preview(root, dataclasses.replace(again, text=text))
        check("pointer to a private line", (blocked.ok, blocked.request), (False, None))
    # The line shared first is now one her notes point at: a preview of it says so.
    check("a selection that has been pointed at is flagged", [
        NOTE in warning for warning in preview(root, draft).warnings], [True])
    check("another is not", preview(root, dataclasses.replace(
        draft, line=GREEN, text="The green queue is retired in January")).warnings, [])
    # Pointing at the team line instead, it is an ordinary share.
    second = preview(root, dataclasses.replace(
        again, text=f"{AMBER} [[projects/peregrine#^{shown.line_id}]]"))
    check("correction blocks", second.blocks, [])
    check("correction link", second.links,
          [{"link": f"[[projects/peregrine#^{shown.line_id}]]", "opens": NOTE}])
    body = confirm(binary, root, second)
    check("the private vault is as it was", under(files(root / "vaults"), "person/alice"),
          under(private, "person/alice"))

    # The team sees both lines, and which one replaces which.
    new = expected_line(second, body, pointers=[{
        "type": "supersedes", "target": "projects/peregrine", "line_id": shown.line_id,
        "resolved": True}])
    old = dict(expected, superseded_by=[new["loc"]],
               valid={"from": expected["valid"]["from"], "to": today()},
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


def team_write(server, words, checksum_):
    return server.call("note_append", {
        "vault": TEAM, "note": "runbook.md", "expected_checksum": checksum_,
        "observations": [observation(words, unsourced="platform channel")]})


def write_on(root, server, words):
    """A write of a server that was running before its caller left: accepted, and in
    the team's note."""
    file = root / "vaults" / TEAM / "runbook.md"
    before = file.read_bytes()
    ok, body, _ = team_write(server, words, checksum(before))
    check(f"a running server writes {words!r}", ok, True)
    added = [line for line in file.read_text().split("\n") if words in line]
    check("the line landed, once", ([line_id(line) for line in added], words in before.decode()),
          ([body["written"][0]["line_id"]], False))


def depart(binary, root, seen, callers):
    private = under(files(root / "vaults"), "person/alice")

    # Bob keeps his own note of the decision, then leaves the team. A server of his
    # that was already running reads and writes on until it is closed.
    with session(binary, root, ("bob",)) as running:
        kept = call(running, "note_append", {"note": "kept.md", "title": "Kept", "observations": [
            observation(AMBER, unsourced="read in the platform notes")]})
        edit_config(root, '[people.bob]\nteams = ["platform"]\n', "[people.bob]\n")
        check("a running server reads on", read_team(running), seen)
        write_on(root, running, "Bob hands over the queue pager")
    sync(binary, root)
    # A new session of his writes nothing there: refused, in the words a vault that
    # never existed gets (7.8 row 36), and no file changes.
    with session(binary, root, ("bob",)) as server:
        call(server, "status", {})
        kept_files = tree(root / "vaults")
        current = checksum((root / "vaults" / TEAM / "runbook.md").read_bytes())
        ok, got, _ = team_write(server, "Bob writes after leaving", current)
        absent = server.call("note_append", {
            "vault": "team/nowhere", "note": "runbook.md", "expected_checksum": current,
            "observations": [observation("Bob writes after leaving", unsourced="platform channel")]})
        check("a new session of the reader who left cannot write", (ok, got["error"]["code"]),
              (False, "refused"))
        check("refused as for a vault that never existed", (False, json.dumps(got, sort_keys=True)),
              (absent[0], json.dumps(absent[1], sort_keys=True).replace("team/nowhere", TEAM)))
        check("the refused write changed nothing, git's files included",
              tree(root / "vaults"), kept_files)
    mine = [("person/bob", "kept.md", kept["written"][0]["line_id"], "person:bob", "human")]
    left = view(binary, root, ("bob",))
    check("bob after leaving", (left["status"]["vaults"], reads_team(left),
                                hits(left["found"]["amber queue"]),
                                hits(left["found"]["Peregrine"])),
          (["org", "person/bob"], False, mine, mine))
    check("bob is no longer listed", preview(root, Draft(
        sharer="alice", note=NOTE, line=BLUE, text=BLUE_WORDS, category="decision",
        to_vault=TEAM, to_note=NOTE, where=WHERE, today="2026-12-10")).readers["people"],
        ["alice", "cara"])

    # Alice leaves the organisation. Her line stays, as she wrote it. A server of hers
    # that was already running also reads and writes on until it is closed.
    with session(binary, root, ("alice",)) as running:
        edit_config(root, '[people.alice]\nteams = ["platform"]\n\n', "")
        check("a running server reads on", read_team(running), seen)
        write_on(root, running, "Alice hands over the export schedule")
        # Her own notes too: only new sessions are refused. (Read last: a team write
        # after it would put a read line in her vault's own log, contract 5.2.)
        check("a running server reads her private note on",
              call(running, "read", {"vault": "person/alice", "note": NOTE})["text"],
              (root / "vaults/person/alice" / NOTE).read_text())
    sync(binary, root)
    for chain in (("alice",), ("alice-assistant",), ("alice", "alice-assistant")):
        refused(binary, root, chain)
    with session(binary, root, ("cara",)) as server:
        check("the team reads what it read", read_team(server), seen)
        check_hidden(server, "person/alice", NOTE)
        # A new session of hers cannot correct it. A member of the team can.
        final = call(server, "note_append", {
            "vault": TEAM, "note": NOTE, "expected_checksum": seen["loc"]["checksum"],
            "observations": [observation(
                f"Peregrine exports go back to the blue queue "
                f"[[Peregrine#^{seen['lines'][-1]['loc']['line_id']}]]",
                category="supersedes", unsourced="platform stand-up")]})
        after = read_team(server)
    # Her append took nothing away: the note is what it was, and one line more.
    def kept(lines):
        return [(line["loc"]["line_id"], line["loc"]["lines"], line["category"], line["author"],
                 line.get("write_id")) for line in lines]
    check("the lines before stay, with their authors", kept(after["lines"][:-1]),
          kept(seen["lines"]))
    added = after["text"][len(seen["text"]):]
    check("the text before stays, with one line after it",
          (after["text"][:len(seen["text"])], added.count("\n"), added.endswith("\n"),
           line_id(added[:-1])),
          (seen["text"], 1, True, final["written"][0]["line_id"]))
    last = after["lines"][-2]
    check("superseded by a team member",
          ([loc["line_id"] for loc in last["superseded_by"]], last["author"],
           after["lines"][-1]["author"]["actor"]),
          ([final["written"][0]["line_id"]], seen["lines"][-1]["author"], "person:cara"))
    check("nobody wrote in the private vault", under(files(root / "vaults"), "person/alice"),
          private)

    # Whoever joins the team later reads every line shared before.
    check("before joining", reads_team(view(binary, root, ("ivy",))), False)
    edit_config(root, "[people.ivy]\n", '[people.ivy]\nteams = ["platform"]\n')
    sync(binary, root)
    check_no_private_words(root)

    # Every caller of the fixture, as things now stand, and again after a rebuild.
    final = views(binary, root, callers)
    readers = {chain for chain in callers if reads_team(final[chain])}
    check("who reads the team note now", readers, {
        chain for chain in callers if TEAM in reach.reach(organisation(root), list(chain))})
    check("people who read it now", sorted(c[0] for c in readers if len(c) == 1 and c[0] in PEOPLE),
          ["cara", "ivy"])
    for chain in readers:
        check(f"{chain} reads every line", final[chain]["team"], after)
    for chain in callers:
        if chain[0] in ("alice", "alice-assistant") or chain[-1] == "alice-assistant":
            check(f"{chain} gets no server", list(final[chain]), ["refused"])
    check_after_rebuild(binary, root, final)
    print("  departed: the reader loses the vault, the sharer's line and author stay, "
          "a later member reads them, identical after rebuild")


def check_rewritten(label, page, shown, first, second):
    """The rewritten line as a reader is served it: one line of that id, which is the
    line as previewed, whole, with nothing added to it and the FIRST write's id."""
    check(f"{label} reads the one line as the first write's",
          [line for line in page["lines"] if line["loc"]["line_id"] == shown.line_id],
          [expected_line(shown, {**second, "write_id": first["write_id"]})])


def written_twice(binary, root):
    """Why the preview blocks a line the write log already holds. Today a line that
    was written in a working session, edited out by hand and written again in a
    session of its own is served as the FIRST write's: with that write's id, and with
    the private note that session had read as its evidence, for whoever reads that
    note. Every other reader of the team vault is served the earlier id, no evidence
    (7.5) and nothing private."""
    sync(binary, root)
    draft = Draft(sharer="alice", note=NOTE, line=BLUE, text=BLUE_WORDS, category="decision",
                  date="2026-11-30", to_vault=TEAM, to_note=NOTE, where=WHERE, today=today(),
                  client=" ".join(CLIENT))
    shown = preview(root, draft)
    check("blocks", shown.blocks, [])
    note = root / "vaults" / TEAM / NOTE
    original, written = note.read_bytes(), shown.line.encode() + b"\n"
    with session(binary, root, ("alice",)) as server:
        private = call(server, "read", {"vault": "person/alice", "note": NOTE})["loc"]
        first = call(server, "note_append", shown.request)
    served = {entry["id"]: entry["served"] for entry in log_lines(root, TEAM)}
    check("the working session had been served", served[first["write_id"]]["redacted"], 1)
    check("written once", note.read_bytes(), original + written)

    # Edited out by hand, with another change: the note holds the line no more.
    edited = original.replace(b"# Peregrine\n", b"# Peregrine\n\nEdited by hand.\n")
    check("the edit is another note", written in edited or edited == original, False)
    note.write_bytes(edited)
    sync(binary, root)
    with session(binary, root, ("bob",)) as server:
        check("the line is gone", [line["loc"]["line_id"] for line in read_team(server)["lines"]
                                   if line["loc"]["line_id"] == shown.line_id], [])
    again = preview(root, draft)
    check("the preview blocks it", (again.ok, again.request, again.blocks),
          (False, None, [block for block in again.blocks if "in its write log" in block]))
    check("for the log alone", [shown.line.encode() in file.read_bytes() for file in (
        root / "vaults" / TEAM).rglob("*.md")].count(True), 0)

    # By hand it is written, once, in a session that had been served nothing.
    with session(binary, root, ("alice",)) as server:
        second = call(server, "note_append", {
            **shown.request, "expected_checksum": checksum(edited), "verbosity": "detailed"})
    check("written again", note.read_bytes(), edited + written)
    served = {entry["id"]: entry["served"] for entry in log_lines(root, TEAM)}
    check("a session of its own had been served nothing", served[second["write_id"]],
          NOTHING_SERVED)
    check("two writes of one line", (first["written"][0]["line_id"],
                                     second["written"][0]["line_id"],
                                     first["write_id"] != second["write_id"]),
          (shown.line_id, shown.line_id, True))
    sync(binary, root)
    # It is read back as the earlier write, by every caller who reads the team vault.
    # The evidence of that write, her private note, is an edge for those who read her
    # vault and for nobody else, in an answer that is whole; and whoever does not read
    # her vault is answered nothing private about the note or the line.
    org = organisation(root)
    readers = [chain for chain in callers_of(org) if TEAM in reach.reach(org, list(chain))]
    check("the readers asked", {("alice",), ("bob",), ("cara",)} <= set(readers), True)
    for chain in readers:
        with session(binary, root, chain) as server:
            page = read_team(server)
            check_rewritten(chain, page, shown, first, second)
            if chain == ("bob",):
                bobs = page
            check(f"{chain} reads the note whole", (page["text"].encode(), page["truncated"]),
                  (edited + written, False))
            links = call(server, "links", {"vault": TEAM, "note": NOTE, "direction": "out",
                                           "line_id": shown.line_id, "kind": ["evidence"]})
            theirs = "person/alice" in server.reads
            check_uncut(f"{chain} after the rewrite", [page, links])
            check(f"{chain} evidence, all of it",
                  (links["more"], "cursor" in links,
                   [(e["kind"], e["from"]["line_id"], e["to"]) for e in links["edges"]]),
                  (False, False, [("evidence", shown.line_id, private)] if theirs else []))
            if not theirs:
                answers = [rest(page, server.reads), rest(links, server.reads)]
                check_no_private_answer(f"{chain} after the rewrite", answers)
                # Nor where the private note is, nor its checksum.
                said = json.dumps(answers)
                check(f"{chain} is not told of the private note",
                      [mark for mark in ("person/alice", private["checksum"]) if mark in said], [])
    # Controls: an answer that says it was cut, and one that names the private note as
    # a source of the line, are caught.
    must_fail("a cut answer", lambda: check_uncut("control", [{"edges": [], "more": False,
                                                              "cut": True}]), "nothing cut")
    # The same check, on Bob's own answer with one thing changed in the line.
    for change in ({"sources": [{"target": "person/alice/" + NOTE, "resolved": False}]},
                   {"write_id": second["write_id"]}, {"unsourced": "one-to-one with Dana"}):
        wrong = {**bobs, "lines": [{**line, **change} if line["loc"]["line_id"] == shown.line_id
                                   else line for line in bobs["lines"]]}
        must_fail("a rewritten line that is not the one previewed", lambda: check_rewritten(
            "control", wrong, shown, first, second), "control reads the one line")
    must_fail("the rewritten line twice", lambda: check_rewritten("control", {
        **bobs, "lines": bobs["lines"] + bobs["lines"][-1:]}, shown, first, second),
        "control reads the one line")
    print("  written twice: a line edited out and written again is served as the first "
          "write's, which the preview blocks")


def evaluate(binary, directory):
    print("without the preview")
    hand = directory / "today"
    shutil.copytree(FIXTURE, hand)
    hand_copy(binary, hand)
    twice = directory / "twice"
    shutil.copytree(FIXTURE, twice)
    written_twice(binary, twice)
    print("with the preview")
    root = directory / "proposed"
    shutil.copytree(FIXTURE, root)
    draft, shown, expected, callers = share(binary, root)
    seen = correct(binary, root, draft, shown, expected)
    depart(binary, root, seen, callers)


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
