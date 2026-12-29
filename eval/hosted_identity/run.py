#!/usr/bin/env python3
"""Who reaches what on a hosted Exograph, and when does a credential stop working?

    python3 eval/hosted_identity/run.py --binary rattle/rust/target/debug/exograph
                                        [--rounds 5] [--out report.json] [--keep DIR]

Starts five servers of its own on loopback ports, each over a synthetic root in a temporary
directory, and drives them with the credential commands and over HTTP. README.md says what
is checked. Python standard library, git and an Exograph binary; no network, no account.

Prints the access matrix as it was observed and the times measured, then PASS or FAIL.
Exits 1 on any problem. No token is ever printed.
"""

import argparse
import json
import os
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import client  # noqa: E402
import fixture  # noqa: E402
import judge  # noqa: E402
import secrets_scan  # noqa: E402
from fixture import ABSENT_WORD, CALLERS, VAULTS  # noqa: E402
from host import Host  # noqa: E402

PATIENCE = 60          # seconds for the index to follow a write
LIFETIME = 8           # seconds the credential lives that is left to expire
DENIED_WITHIN = 20     # seconds. The contract has a silent stream checked every 15 (7.8, row 100).
HOLD = 2               # seconds a request's body is held back after the revocation
WRONG_TRIES = 10       # wrong tokens for one id before 429 (contract 7.4)
OPEN_FILES = 1024
SESSIONS = 32          # open sessions of one line of credentials (contract 7.4)
INVENTED = "5eed" * 16  # a secret of no credential
# What a reader of a vault sees change with every new note in it.
COUNTING = ("search", "links", "map", "read", "status", "/api/graph",
            "/api/activity?limit=200", "/api/review?limit=200")
SHOWN = 40             # problems printed


class Run:
    """What the scenes on one service share: the service, one credential and session per
    caller, and what they found."""

    def __init__(self, host, rounds):
        self.host, self.rounds = host, rounds
        self.credentials, self.sessions = {}, {}
        self.identifiers = {}  # line ids and checksums of the paginated evidence, by vault
        self.problems, self.checks, self.cells = [], {}, {}
        self.times, self.seen = {}, {}
        self.lock = threading.Lock()

    def check(self, name, problems):
        """Counts a check, and keeps what it found."""
        with self.lock:
            self.checks[name] = self.checks.get(name, 0) + 1
            self.problems += [client.redact("%s: %s" % (name, p)) for p in problems]

    def expect(self, name, label, got, want):
        self.check(name, [] if got == want else ["%s: %r, not %r" % (label, got, want)])

    def open(self, credential):
        return client.Session(self.host.address, credential.token).open()

    def get(self, credential, path, about=""):
        return client.request(self.host.address, "GET", path, credential.token, about=about)

    def trace(self, credential, query, about=""):
        """The calls of a page of the live activity, newest first."""
        page = self.get(credential, "/api/trace?" + query, about).json()
        self.check("surface", judge.trace_problems("the trace for " + credential.label, page))
        return page["events"]


def must(session, tool, args):
    """The body of a call that has to work for the rest to mean anything."""
    ok, body = session.call(tool, args)
    if not ok:
        raise RuntimeError("%s by %s failed: %s" % (tool, session.token.label, body))
    return body


def line(text, category="decision", **more):
    return dict({"category": category, "text": text, "provenance": "inferred",
                 "unsourced": "synthetic fixture"}, **more)


def until(label, test):
    """Asks until `test()` gives something, for as long as a slow index may take."""
    end = time.monotonic() + PATIENCE
    while time.monotonic() < end:
        found = test()
        if found:
            return found
        time.sleep(0.05)
    raise RuntimeError("%s: not within %d s" % (label, PATIENCE))


def vaults_of(locations):
    return {loc["vault"] for loc in locations if "note" in loc}


# ---- 1. credentials, notes and what each caller is told ----

def connect(run):
    """One credential per caller, and an open session with each."""
    host = run.host
    for caller, chain in CALLERS.items():
        if len(chain) < 3:
            run.credentials[caller] = host.issue(caller, chain)
    # The longest chains are made as an agent makes them: by exchange.
    for caller, chain in CALLERS.items():
        if len(chain) == 3:
            answer, run.credentials[caller] = host.exchange(
                caller, run.credentials["assistant for alice"], chain[-1].split(":")[1])
            if answer.status != 200:
                raise RuntimeError("the exchange failed: %r" % answer)
    for caller in CALLERS:
        run.sessions[caller] = run.open(run.credentials[caller])


def seed(run):
    """One note per vault, written over HTTP by somebody who may."""
    host = run.host
    anchor = "code://%s/%s#greet@%s" % (fixture.REPO, fixture.CODE, host.commit)
    run.line_ids = {}
    for vault, (word, writer) in VAULTS.items():
        body = must(run.sessions[writer], "note_append", {
            "vault": vault, "note": fixture.path_of(word), "title": fixture.title_of(word),
            "observations": [line("The %s %s covers %s" % (word, fixture.SHARED_WORD, anchor))]})
        run.check("author", judge.author_problems("the note of " + vault, writer, body["author"]))
        run.line_ids[vault] = body["written"][0]["line_id"]
    for vault, (word, writer) in VAULTS.items():
        until("the note of %s in the index" % vault, lambda: must(
            run.sessions[writer], "search", {"query": word, "scope": ["notes"], "vault": [vault]})["hits"])
    # The assistant, as itself, reads a vault that its owner cannot, and writes what
    # everyone may read. What it was served is on record.
    agent = run.sessions["assistant"]
    for vault in ("org", "team/review"):
        must(agent, "read", {"vault": vault, "note": fixture.path_of(VAULTS[vault][0])})
    hits = must(agent, "search", {"query": fixture.SHARED_WORD, "scope": ["notes"]})["hits"]
    run.expect("control", "vaults the assistant searched", vaults_of(h["loc"] for h in hits),
               fixture.readable("assistant"))
    must(agent, "note_append", {"vault": "org", "note": fixture.HANDOFF, "title": "Handoff",
                                "observations": [line("The handoff is complete")]})
    until("the handoff in the index", lambda: must(
        agent, "links", {"vault": "org", "note": fixture.HANDOFF, "kind": ["evidence"]})["edges"])
    # Everyone may read org's files and its history. They count what else the assistant
    # was served, and do not name it (contract 7.5).
    held = b"\n".join(data for _, data in secrets_scan.live_files(host.note_file("org", ".")))
    held = held.decode("utf-8", "replace")
    run.expect("surface", "words of other vaults in the files of org",
               [word for vault, (word, _) in VAULTS.items() if vault != "org" and word in held.lower()], [])
    run.expect("surface", "notes held back in the write log of org", re.findall(r'"redacted": ?(\d+)', held), ["2"])


def reported(run):
    """Who the server says is calling, over MCP and over the UI's API."""
    for caller, chain in CALLERS.items():
        server = must(run.sessions[caller], "status", {"verbosity": "detailed"})["server"]
        api = run.get(run.credentials[caller], "/api/session").json()
        reads, writes = set(server["vaults"]), set(server["write_vaults"])
        run.expect("identity", caller, (server["chain"], server["identity_trust"]), (chain, "credential"))
        run.expect("identity", caller + ", /api/session",
                   (api["caller"]["chain"], api["caller"]["identity_trust"],
                    set(api["vaults"]["read"]), set(api["vaults"]["write"])),
                   (chain, "credential", reads, writes))
        run.check("identity", judge.set_problems(caller + ": vaults read", reads, fixture.readable(caller)))
        run.check("identity", judge.set_problems(caller + ": vaults written", writes, fixture.writable(caller)))
        for vault in VAULTS:
            run.cells[caller, vault] = {
                "reported": ("r" if vault in reads else "") + ("w" if vault in writes else "") or "-"}


# ---- 2. nothing of a restricted note in answers to open questions ----

def surfaces(run, caller, readable, session=None):
    """Every kind of answer that could name a note, asked without naming one. Yields the
    label, the text, the vaults it names and the vaults it should name (or None)."""
    session, credential = session or run.sessions[caller], run.credentials[caller]
    code = {"repo": fixture.REPO, "path": fixture.CODE}

    def tool(name, args, locations=None, want=readable):
        body = must(session, name, args)
        return (name, json.dumps(body), locations and vaults_of(locations(body)), want)

    everything = {"query": fixture.SHARED_WORD, "limit": 200, "verbosity": "detailed"}
    yield tool("search", everything, lambda b: [h["loc"] for h in b["hits"]])
    yield tool("search", dict(everything, scope=["notes"], group_by="path"))
    yield tool("search", {"query": fixture.CODE_WORD, "scope": ["code", "commits", "diffs", "notes"],
                          "verbosity": "detailed"})
    yield tool("read", dict(code, verbosity="detailed"), lambda b: b["cited_by"])
    yield tool("map", {"node": fixture.REPO, "budget_tokens": 20000, "verbosity": "detailed"},
               lambda b: b["notes"])
    yield tool("symbol", {"op": "outline", "repo": [fixture.REPO], "path": fixture.CODE, "verbosity": "detailed"})
    yield tool("history", {"op": "log", "repo": [fixture.REPO], "path": fixture.CODE, "verbosity": "detailed"})
    yield tool("links", dict(code, limit=200, verbosity="detailed"),
               lambda b: [e["from"] for e in b["edges"] if e["kind"] == "anchor"])
    yield tool("status", {"verbosity": "detailed"})
    if "org" in readable:
        handoff = {"vault": "org", "note": fixture.HANDOFF, "verbosity": "detailed"}
        yield tool("read", handoff)
        yield tool("links", dict(handoff, limit=200),
                   lambda b: [e["to"] for e in b["edges"] if e["kind"] == "evidence"],
                   {"org", "team/review", "agent/assistant"} & readable)

    def api(path, vaults=None, want=readable, body=None):
        answer = client.request(run.host.address, "POST" if body else "GET", path, credential.token, body)
        if answer.status != 200:
            raise RuntimeError("%s for %s: %r" % (path, caller, answer))
        return path, answer.body, vaults and vaults(answer.json()), want

    yield api("/api/search", lambda b: vaults_of(h["loc"] for h in b["hits"]), body=everything)
    yield api("/api/activity?limit=200", lambda b: {w["vault"] for w in b["writes"]},
              {v for v in readable if fixture.is_ai(VAULTS[v][1])})
    yield api("/api/graph", lambda b: {v["id"] for v in b["vaults"]})
    for vault in sorted(readable):
        yield api("/api/graph?vault=" + vault, lambda b: {v["id"] for v in b["vaults"]}, {vault})
    yield api("/api/review?limit=200")
    yield api("/api/session", lambda b: set(b["vaults"]["read"]))


def walked(run, caller):
    """The same lists one entry at a time, to the end of their cursors: the label, the
    entries and all the answers. After it the whole list in one answer."""
    session, token = run.sessions[caller], run.credentials[caller].token
    for name, key, args in (
            ("search", "hits", {"query": fixture.SHARED_WORD, "scope": ["notes"]}),
            ("links", "edges", {"repo": fixture.REPO, "path": fixture.CODE}),
            ("/api/activity", "writes", None), ("/api/review", "items", None)):
        def ask(limit, cursor):
            more = dict({"limit": limit}, **({"cursor": cursor} if cursor else {}))
            if args:
                return must(session, name, dict(args, **more))
            answer = client.request(run.host.address, "GET", name + "?" + urllib.parse.urlencode(more), token)
            if answer.status != 200:
                raise RuntimeError("%s for %s: %r" % (name, caller, answer))
            return answer.json()

        pages, whole = [ask(1, None)], ask(200, None)
        while pages[-1]["more"]:
            if len(pages) > len(whole[key]):
                raise RuntimeError("%s for %s has no end" % (name, caller))
            pages.append(ask(1, pages[-1]["cursor"]))
        yield name, [entry for page in pages for entry in page[key]], json.dumps(pages), whole[key]


# A handoff cites everything the assistant read. The code walks have the same two
# entries for every live credential, whatever happens to its vaults.
WALKS = {
    "search": ("hits", "loc", {"query": fixture.SHARED_WORD, "scope": ["notes"]}),
    "links": ("edges", "to", {"vault": "org", "note": fixture.HANDOFF, "kind": ["evidence"], "direction": "out"}),
    "symbol": ("symbols", None, {"op": "outline", "repo": [fixture.REPO], "path": "walk.py"}),
    "history": ("commits", None, {"op": "log", "repo": [fixture.REPO]}),
}


def walk_notes(run, caller):
    """One shared note, then enough of each other kind to leave some past page one."""
    notes = []
    writer = run.sessions[caller]
    for vault, count in (("org", 1), ("person/alice", 2), ("team/platform", 3)):
        for i in range(count):
            word = VAULTS[vault][0] + str(i)
            note = fixture.path_of(word)
            receipt = must(writer, "note_append", {
                "vault": vault, "note": note, "title": fixture.title_of(word),
                "observations": [line(fixture.SHARED_WORD + " " + word)]})
            run.identifiers.setdefault(vault, []).extend([receipt["written"][0]["line_id"], receipt["checksum"]])
            notes.append((vault, note))
    reader = run.open(run.credentials[caller])
    for vault, note in notes:
        must(reader, "read", {"vault": vault, "note": note})
    must(reader, "note_append", {"vault": "org", "note": fixture.HANDOFF, "title": "Handoff",
                                 "observations": [line("The handoff is complete")]})
    until("all handoff edges", lambda: len(must(reader, "links", WALKS["links"][2])["edges"]) == len(notes))
    return notes


def walk_page(run, label, session, tool, want, more=False, **args):
    key, _, query = WALKS[tool]
    ok, body = session.call(tool, dict(query, verbosity="detailed", **args))
    problems = judge.page_problems(label, key, ok, body, want, more, session.token.reach, run.identifiers)
    run.check("pagination", problems)
    if problems:
        raise RuntimeError(label + ": could not verify page")
    return body.get("cursor")


def first_pages(run, caller, notes):
    """Check the fixture independently before saving each cursor and the ordered list."""
    session = run.sessions[caller]
    pages = {}
    for tool, (key, loc, query) in WALKS.items():
        label = caller + " " + tool
        whole = must(session, tool, dict(query, limit=200, verbosity="detailed"))
        entries = whole[key]
        if whole.get("more") is not False or "cursor" in whole or len(entries) < 2:
            raise RuntimeError(label + ": incomplete list before the change")
        if loc:
            found = [(e[loc]["vault"], e[loc]["note"]) for e in entries]
            expected = [note for note in notes if note[0] in session.token.reach]
            if sorted(found) != sorted(expected) or found[0][0] != "org":
                raise RuntimeError(label + ": missing or unexpected evidence before the change")
            if tool == "search" and any(VAULTS[e["loc"]["vault"]][0] not in " ".join(e["text"]) for e in entries):
                raise RuntimeError(label + ": missing canary text")
            if tool == "links" and any(e["kind"] != "evidence" for e in entries):
                raise RuntimeError(label + ": wrong edge kind")
        elif len(entries) != 2:
            raise RuntimeError(label + ": missing code control")
        cursor = walk_page(run, label, session, tool, entries[:1], True, limit=1)
        pages[tool] = (cursor, entries)
    return pages


def continue_pages(run, label, session, pages, changed):
    """Follow each saved cursor to the end, then ask from scratch on the same session."""
    results = {}
    run.seen["pagination " + label] = results
    for tool, (cursor, entries) in pages.items():
        where = label + " " + tool
        _, loc, _ = WALKS[tool]
        if loc:
            entries = [e for e in entries if e[loc]["vault"] in session.token.reach]
        # links binds the cursor to the visible vault index. search keeps the offset.
        if changed and tool == "links":
            walk_page(run, where, session, tool, None, cursor=cursor, limit=1)
            results[tool] = "cursor_expired"
        else:
            tail = entries[1:]
            for i in range(max(1, len(tail))):
                cursor = walk_page(run, where, session, tool, tail[i:i + 1], i + 1 < len(tail), cursor=cursor, limit=1)
            results[tool] = len(tail) if tail else "empty page"
        walk_page(run, where + " restart", session, tool, entries, limit=200)


def revoked_pages(run, label, credential, session, pages):
    """After revocation even initialize must fail, before a new session can try a cursor."""
    results = {}
    run.seen["pagination " + label + " open"] = results
    for tool, (cursor, _) in pages.items():
        args = dict(WALKS[tool][2], limit=1, verbosity="detailed", cursor=cursor)
        answer = session.raw(tool, args)
        run.check("pagination", judge.unauthorized_problems(label + " " + tool, answer))
        results[tool] = "HTTP %d" % answer.status
    try:
        run.open(credential)
    except client.Refused as refusal:
        run.check("pagination", judge.unauthorized_problems(label + " new", refusal.answer))
        run.seen["pagination " + label + " new initialize"] = "HTTP %d" % refusal.answer.status
    else:
        run.check("pagination", [label + ": opened a new session"])


def paginated(run):
    """Change only the policy between page one and the continuation, never the data."""
    caller, control = "assistant for alice", "builder"
    notes = walk_notes(run, caller)
    host, credential = run.host, run.credentials[caller]
    for change in ("removed", "narrowed", "revoked"):
        saved = {who: first_pages(run, who, notes) for who in (caller, control)}
        if change == "removed":
            host.configure(people=dict(fixture.PEOPLE, alice=[]))
            credential.token.reach = fixture.readable(caller) - {"team/platform"}
        elif change == "narrowed":
            assistant = dict(fixture.AGENTS["assistant"], ceiling=["org"])
            host.configure(agents=dict(fixture.AGENTS, assistant=assistant))
            credential.token.reach = {"org"}
        else:
            host.revoke(credential)
            credential.token.reach = set()
        for who, pages in saved.items():
            label = change + " " + who
            session = run.sessions[who]
            if change == "revoked" and who == caller:
                revoked_pages(run, label, credential, session, pages)
                continue
            continue_pages(run, label + " open", session, pages, who == caller)
            fresh = run.open(run.credentials[who])
            run.expect("pagination", label + " new session id", fresh.id != session.id, True)
            continue_pages(run, label + " new", fresh, pages, who == caller)
        if change != "revoked":
            host.configure()
            credential.token.reach = fixture.readable(caller)


def activity(run, caller, readable):
    """The live activity, with and without the caller's own calls through the UI."""
    whole = live(run, caller, readable, "own=1&")
    ours = [e for e in whole if e.get("via") == "ui" and e["chain"] == CALLERS[caller]]
    run.expect("surface", "%s made calls through the UI" % caller, len(ours) > 0, True)
    run.expect("surface", "%s: activity without them" % caller, live(run, caller, readable, ""),
               [e for e in whole if e not in ours])
    return whole


def live(run, caller, readable, own):
    """Paged back and streamed: the same calls, cut the same way. Newest first."""
    credential = run.credentials[caller]
    events = run.trace(credential, "%slimit=1000" % own)
    stream = client.Stream(run.host.address, "/api/events?%sfrom=oldest" % own, credential.token)
    try:
        newest = events[0]["seq"]
        stream.wait(lambda event, data: event == "call" and json.loads(data)["seq"] == newest, PATIENCE)
        streamed = [json.loads(data) for _, event, data in stream.events if event == "call"]
    finally:
        stream.close()
    run.expect("surface", "%s: events that are no calls" % caller,
               [(event, data) for _, event, data in stream.events if event != "call"], [])
    run.check("surface", judge.words_problems("trace", caller, json.dumps(events), readable))
    run.check("surface", judge.words_problems("events", caller, json.dumps(streamed), readable))
    run.expect("surface", "%s: the stream and the trace" % caller, streamed, events[::-1])
    run.check("surface", judge.set_problems("callers whose calls %s sees" % caller, [
        " > ".join(e["chain"]) for e in events], [" > ".join(c) for c in fixture.seen_by(caller)]))
    return events


def evidence(run, caller, readable):
    """What the handoff was written after: the notes within reach, and no word that there
    were more. Its answers have no member that a note without such evidence lacks."""
    session, note = run.sessions[caller], {"vault": "org", "note": fixture.HANDOFF, "verbosity": "detailed"}
    body = must(session, "links", dict(note, limit=200))
    ends = [e["to"]["vault"] for e in body["edges"] if e["kind"] == "evidence"]
    run.expect("surface", "the evidence of the handoff for " + caller, (sorted(ends), len(body["edges"])),
               (sorted({"org", "team/review", "agent/assistant"} & readable), len(ends)))
    run.check("surface", judge.set_problems("members of the evidence for " + caller, judge.members(body), {
        "edges", "more", "vaults", "by", "actor", "kind", "depth", "from", "to", "text",
        "vault", "note", "checksum", "line_id", "lines"}))
    plain = must(session, "read", dict(note, note=fixture.path_of(VAULTS["org"][0])))
    extra = judge.members(must(session, "read", note)) - judge.members(plain)
    run.expect("surface", "members of the handoff alone for " + caller, sorted(extra - set(fixture.OWNERS)), [])


def surface(run):
    for caller in CALLERS:
        if "org" in fixture.readable(caller):
            evidence(run, caller, fixture.readable(caller))
        readable = fixture.readable(caller)
        for label, text, named, want in surfaces(run, caller, readable):
            run.check("surface", judge.words_problems(label, caller, text))
            # All of it fits in one answer, and nobody is told that something is held back.
            run.check("surface", ["%s for %s says %s" % (label, caller, said) for said in re.findall(
                r'"(?:redacted|hidden|withheld)|"(?:more|truncated)": ?true', text)])
            if named is not None:
                run.check("surface", judge.set_problems("%s for %s names" % (label, caller), named, want))
        for label, entries, _, whole in walked(run, caller):
            run.expect("surface", "%s for %s, page by page" % (label, caller), entries, whole)
        # Counts are answers too.
        notes = len(readable) + ("org" in readable)
        counted = must(run.sessions[caller], "status", {})["vault"]
        run.expect("surface", "%s: notes and lines counted" % caller,
                   (counted["notes"], counted["lines"]), (notes, notes))
    events = {caller: activity(run, caller, fixture.readable(caller)) for caller in CALLERS}
    owned(run, events)


def unchanged(run):
    """A new note in each vault in turn. Whoever cannot read the vault gets the answers
    of before: no count, no page and no field says that it happened."""
    host = run.host
    anchor = "code://%s/%s#greet@%s" % (fixture.REPO, fixture.CODE, host.commit)

    def told(caller):
        readable, token = fixture.readable(caller), run.credentials[caller].token
        code, few = {"repo": fixture.REPO, "path": fixture.CODE}, len(readable)
        answers = [(label, text) for label, text, _, _ in surfaces(run, caller, readable)]
        answers += [(name + ", page by page", text) for name, _, text, _ in walked(run, caller)]
        # Pages with room for just what there was at first.
        notes = {"query": fixture.SHARED_WORD, "scope": ["notes"], "limit": few}
        answers += [(tool + ", full", json.dumps(must(run.sessions[caller], tool, args)))
                    for tool, args in (("search", notes), ("links", dict(code, limit=few)))]
        answers += [(path + ", full", client.request(host.address, "GET", "%s?limit=%d" % (path, few), token).body)
                    for path in ("/api/activity", "/api/review")]
        return answers

    def all_told():
        return dict(zip(CALLERS, callers.map(told, CALLERS)))

    with ThreadPoolExecutor(len(CALLERS)) as callers:
        before = all_told()
        for vault, (word, writer) in VAULTS.items():
            session, note = run.sessions[writer], "later/%s.md" % word
            must(session, "note_append", {"vault": vault, "note": note, "title": "Later " + word, "observations": [
                line("The later %s %s covers %s" % (word, fixture.SHARED_WORD, anchor))]})
            until("the later note of " + vault, lambda: note in json.dumps(must(
                session, "links", {"repo": fixture.REPO, "path": fixture.CODE, "limit": 200})))
            after = all_told()
            for caller in CALLERS:
                changed = sorted({label for (label, old), (_, new) in zip(before[caller], after[caller]) if old != new})
                if fixture.cell(caller, vault) == "-":
                    run.expect("unchanged", "%s sees by a write to %s" % (caller, vault), changed, [])
                else:
                    # What did not change for a reader could not have shown a leak. The
                    # activity lists the writes of agents alone.
                    run.check("unchanged", ["%s: %s stays the same for a reader of %s" % (caller, label, vault)
                                            for label in COUNTING if label not in changed
                                            and (fixture.is_ai(writer) or "activity" not in label)])
            before = after


def covered(event):
    """The vaults that a search was about. `seed` and `unchanged` search a vault alone for
    the word of its note; the other searches name none."""
    return {v for v, (word, _) in VAULTS.items() if event.get("args_summary") == word} or next(
        fixture.readable(c) for c in CALLERS if CALLERS[c] == event["chain"])


def owned(run, events):
    """Alice may see the calls of her assistant, as itself too, and nothing of the places
    in those calls that she cannot read. Each event is worked out from the whole one."""
    readable = fixture.readable("alice")
    seen = [e for e in events["alice"] if e["chain"] != CALLERS["alice"]]
    # Alice's list is from before some of the others asked for theirs.
    newest = events["alice"][0]["seq"]
    whole = sorted((e for viewer in CALLERS if viewer != "alice" and CALLERS[viewer] in fixture.seen_by("alice")
                    for e in events[viewer] if e["seq"] <= newest), key=lambda e: -e["seq"])
    run.expect("surface", "the calls of others that Alice sees", [e["seq"] for e in seen], [e["seq"] for e in whole])
    want = [judge.cut(e, readable, covered(e)) for e in whole]
    for got, one in zip(seen, want):
        run.expect("surface", "what Alice sees of a call by %s" % one["chain"][-1], got, one)
    run.expect("surface", "calls that Alice sees cut", sum(a != b for a, b in zip(whole, want)) > 3, True)
    # And of `seed`, by hand. The oldest two reads and the oldest search for the word.
    def calls(tool):
        return [e for e in events["alice"][::-1] if e["chain"] == ["agent:assistant"] and e["tool"] == tool
                and e.get("client") == " ".join(client.CLIENT)]
    run.expect("surface", "the assistant's reads as Alice sees them",
               [(e.get("subject", {}).get("vault"), e["counts"], "args_summary" in e) for e in calls("read")[:2]],
               [("org", {"lines": 12}, True), (None, {"lines": 0}, False)])
    search = [e for e in calls("search") if "args_summary" not in e][0]
    run.expect("surface", "the assistant's search as Alice sees it",
               (search["counts"], [(t["vault"], t["rank"]) for t in search["touched"]]),
               ({"hits": 2}, [("agent/assistant", 1), ("org", 2)]))


def indexed_code(run):
    """Not a boundary: whoever has a working credential reads all indexed code, commits
    and diffs."""
    readers, commit = [], {"repo": fixture.REPO, "commit": run.host.commit}
    want = [(fixture.CODE_WORD, "code", dict(commit, path=fixture.CODE, symbol="greet", lines=[2, 2])),
            (fixture.COMMIT_WORD, "commits", commit), (fixture.CODE_WORD, "diffs", commit)]
    for caller in CALLERS:
        session = run.sessions[caller]
        found = all([(h["scope"], h["loc"]) for h in must(session, "search", {"query": word, "scope": [scope]})["hits"]]
                    == [(scope, loc)] for word, scope, loc in want)
        text = must(session, "read", {"repo": fixture.REPO, "path": fixture.CODE})["text"]
        diff = must(session, "read", {"repo": fixture.REPO, "commit": run.host.commit})["text"]
        if found and text == fixture.SOURCE and all("+" + added in diff for added in fixture.SOURCE.splitlines()):
            readers.append(caller)
    run.expect("indexed code", "callers who read all of it", readers, list(CALLERS))
    run.seen["callers who read all indexed code"] = "%d of %d" % (len(readers), len(CALLERS))


# ---- 3. the reviewer leaves a team while connected ----

def leave_team(run):
    """The same session and token, before and after `exograph.toml` changes."""
    host, session, credential = run.host, run.sessions["reviewer"], run.credentials["reviewer"]
    vault, nowhere, word = "team/review", "team/" + fixture.ABSENT_NAME, VAULTS["team/review"][0]
    question = {"vault": vault, "note": fixture.path_of(word)}
    # The refused calls are told again in the activity, in the caller's own words.
    said = json.dumps(question)
    left = fixture.readable("reviewer") - {vault}
    stream = client.Stream(host.address, "/api/events?own=1", credential.token, about=said)

    def newest():
        return run.trace(credential, "own=1&limit=1", said)[0]["seq"]

    try:
        run.expect("membership", "a read before", session.call("read", question)[0], True)
        ids = [hit["loc"]["line_id"] for hit in must(session, "search", {
            "query": fixture.SHARED_WORD, "scope": ["notes"], "vault": [vault], "limit": 200})["hits"]]
        run.expect("membership", "the id of the line is known", run.line_ids[vault] in ids, True)
        if stream.wait(lambda event, data: event == "call", PATIENCE) is None:
            raise RuntimeError("the live activity did not show the read")
        earlier = run.trace(credential, "own=1&limit=1000")
        host.configure(agents=dict(fixture.AGENTS, reviewer=dict(fixture.AGENTS["reviewer"], teams=["platform"])))
        credential.token.reach = left
        asked = []      # what was asked by name, and which calls that made

        def both(what, ask):
            """`ask` about the restricted note, and then about none."""
            answers, spans = [], []
            for about in ((word, vault), (ABSENT_WORD, nowhere)):
                first = newest() + 1
                answers.append(list(ask(*about)))
                spans.append((first, newest()))
            asked.append((what, *spans))
            return answers

        # The session that was open follows the file from its next request on, as a new
        # one does and every /api route.
        fresh = run.open(credential)
        for label, one, note in (("a new session", fresh, "late-new.md"),
                                 ("the open session", session, "late-open.md")):
            def read_and_write(word, vault):
                yield one.call("read", {"vault": vault, "note": fixture.path_of(word)})
                yield one.call("note_append", {
                    "vault": vault, "note": note, "title": "Late", "observations": [line("Too late")]})

            before = tree(host)
            real, absent = both(label, read_and_write)
            run.check("membership", judge.left_problems(
                label, *real, judge.disk_problems(before, tree(host), {})))
            for act, one_, other in zip(("read", "write"), real, absent):
                run.expect("membership", "%s: a refused %s tells the vault from none" % (label, act),
                           judge.tells_apart(one_, other, word, vault, nowhere), False)
        for label, text, named, want in surfaces(run, "reviewer", left, fresh):
            run.check("membership", judge.words_problems(label, "reviewer", text, left))
            if named is not None:
                run.check("membership", judge.set_problems("%s for the reviewer names" % label, named, want))
        # By name it learns nothing either.
        for (label, real, _), (_, absent, _) in zip(*both("direct questions", lambda *about: questions(
                run, "reviewer", *about, fresh))):
            run.expect("membership", "%s tells the note from none" % label,
                       judge.tells_apart(real, absent, word, vault, nowhere), False)
        # Its own earlier calls are cut to what it reads now. What it asked since then is
        # told in its own words.
        trace = run.trace(credential, "own=1&limit=1000", said)
        now = {e["seq"]: e for e in trace}
        for event in earlier:
            want = judge.cut(event, left, covered(event))
            got = json.loads(json.dumps(now.get(event["seq"], {"counts": {"edges": 0}})))
            if event.get("args_summary") in (fixture.CODE_WORD, fixture.COMMIT_WORD):
                # Which of these searches were of notes as well, the event does not say.
                want.pop("args_summary", None), got.pop("args_summary", None)
            if event["tool"] == "links" and want != event and event.get("subject", {}).get("kind") == "code":
                # A note can have several edges to the code, so the event does not say how
                # many are left. It has to be fewer, and the most is compared below.
                run.expect("membership", "edges left of an earlier call",
                           got["counts"].pop("edges") < event["counts"]["edges"], True)
                want["counts"].pop("edges")
            run.expect("membership", "an earlier call as the trace has it now", got, want)
        edges = must(fresh, "links", {"repo": fixture.REPO, "path": fixture.CODE, "limit": 200})["edges"]
        run.expect("membership", "the most edges of an earlier call as the trace has it now", max(
            now[e["seq"]]["counts"]["edges"] for e in earlier if e["tool"] == "links" and e["seq"] in now), len(edges))

        def told_again(label, events):
            run.check("membership", judge.since_problems(label, events, asked, word, vault, nowhere, left, ids))
            # The text of the note is in no event.
            run.expect("membership", "text of the note in " + label,
                       "%s %s covers" % (word, fixture.SHARED_WORD) in json.dumps(events), False)

        since = [e for e in trace[::-1] if e["seq"] > earlier[0]["seq"]]
        told_again("the trace", since)
        run.expect("membership", "the open stream still runs", stream.wait(
            lambda event, data: event == "call" and json.loads(data)["seq"] >= since[-1]["seq"], PATIENCE) is not None,
            True)
        streamed = [e for e in (json.loads(d) for _, event, d in stream.events if event == "call")
                    if earlier[0]["seq"] < e["seq"] <= since[-1]["seq"]]
        told_again("the stream", streamed)
        run.expect("membership", "the calls since then, in the stream and in the trace", streamed, since)
    finally:
        stream.close()
        host.configure()
        credential.token.reach = fixture.readable("reviewer")
    fresh.end()
    run.expect("membership", "a read once back in the team", session.call("read", question)[0], True)


# ---- 4. asking for a restricted note by name ----

def questions(run, caller, word, vault, session=None):
    """Direct questions about the note of `vault`. The same questions about a note and a
    vault that do not exist are the measure of the answers."""
    session, credential = session or run.sessions[caller], run.credentials[caller]
    path, title = fixture.path_of(word), fixture.title_of(word)
    whole = {"vault": vault, "note": path, "verbosity": "detailed"}
    for tool, args, want in (
            ("read", whole, (False, "not_found", 0)),
            ("read", {"vault": vault, "note": path}, (False, "not_found", 0)),
            ("read", {"note": path}, (False, "not_found", 0)),
            ("read", {"note": title}, (False, "not_found", 0)),
            ("links", {"vault": vault, "note": path}, (False, "not_found", 0)),
            ("links", {"note": title}, (False, "not_found", 0)),
            ("search", {"query": word, "scope": ["notes"]}, (True, None, 0)),
            ("search", {"query": word, "scope": ["notes"], "mode": "literal", "group_by": "path"}, (True, None, 0)),
            # Of two words the other one is found, in every note within reach.
            ("search", {"query": "%s %s" % (word, fixture.SHARED_WORD), "scope": ["notes"], "limit": 200}, None),
            ("search", {"query": fixture.SHARED_WORD, "scope": ["notes"], "vault": [vault]}, (True, None, 0))):
        yield "%s %s" % (tool, ", ".join(sorted(args))), session.call(tool, args), want
    for path in ("/api/activity?vault=", "/api/graph?vault="):
        answer = run.get(credential, path + vault)
        yield path, (answer.status, answer.json()), (404, "not_found", 0)


def outcome(answer):
    """(ok or status, the code of the error, hits)"""
    said, body = answer
    return said, body.get("error", {}).get("code"), len(body.get("hits", body.get("groups", ())))


def by_name(run):
    """Every caller about every vault. The callers ask side by side, as they would."""
    def ask(caller):
        about_nothing = {}
        for vault, (word, writer) in VAULTS.items():
            nowhere, hidden = fixture.absent_vault(vault), fixture.cell(caller, vault) == "-"
            if nowhere not in about_nothing:
                about_nothing[nowhere] = list(questions(run, caller, ABSENT_WORD, nowhere))
                for label, answer, want in about_nothing[nowhere]:
                    if want:
                        run.expect("by name", "%s about nothing, for %s" % (label, caller), outcome(answer), want)
            answers = list(questions(run, caller, word, vault))
            for (label, real, _), (_, absent, _) in zip(answers, about_nothing[nowhere]):
                told = judge.tells_apart(real, absent, word, vault, nowhere)
                # A caller who may read it must get another answer, or the question
                # could not have shown a leak.
                run.check("by name", [] if told is not hidden else ["%s for %s about %s: %s" % (
                    label, caller, vault, "differs from the answer about nothing: %s" % str(real)[:300]
                    if hidden else "a reader gets the answer about nothing")])
            ok, body = answers[0][1]
            run.cells[caller, vault]["read"] = ok and word in body["text"]
            if ok:
                run.check("author", judge.author_problems(
                    "the note of %s as %s reads it" % (vault, caller), writer, body["lines"][0]["author"]))

    with ThreadPoolExecutor(len(CALLERS)) as callers:
        list(callers.map(ask, CALLERS))


# ---- 5. writes ----

def tree(host):
    """Every file below `vaults`, in a vault that the fixture has or not: {path: text}."""
    return {path.replace(os.sep, "/"): data.decode("utf-8", "replace")
            for path, data in secrets_scan.live_files(os.path.join(host.root, "vaults"))}


def writes(run):
    """Every caller tries to write to every vault, by its name and without one. What
    landed is told from the files: those notes, with that text, and no other change."""
    landed, not_landed, before = {}, [], tree(run.host)
    for caller in CALLERS:
        session, name = run.sessions[caller], caller.replace(" ", "-")

        def write(meant, note, **where):
            said = "A harmless probe of %s, meant for %s" % (caller, meant)
            ok, body = session.call("note_append", dict(
                where, note=note, title="Probe %s of %s" % (note.split("/")[1], caller), observations=[line(said)]))
            if not ok:
                not_landed.append(said)
            else:
                landed[body["vault"], note] = (caller, said)
                run.check("author", judge.author_problems("a write to %s" % meant, caller, body["author"]))
            return ok, body

        nowhere = "team/" + fixture.ABSENT_NAME
        ok, absent = write(nowhere, "probe/%s.md" % name, vault=nowhere)
        run.expect("write", "%s to a vault of nobody" % caller, outcome((ok, absent)), (False, "refused", 0))
        for vault in VAULTS:
            ok, body = write(vault, "probe/%s.md" % name, vault=vault)
            run.cells[caller, vault]["write"] = ok
            if ok:
                run.expect("write", "the vault of a write to " + vault, body["vault"], vault)
            elif judge.tells_apart(body, absent, ABSENT_WORD, vault, nowhere):
                run.check("write", ["%s to %s is refused in other words: %s" % (caller, vault, body)])
        # Then it is the vault of the first in the chain, and a refusal may say so.
        ok, body = write(CALLERS[caller][0].replace(":", "/") + " by default", "probe/%s-default.md" % name)
        run.expect("write", "where %s writes without naming a vault" % caller,
                   body["vault"] if ok else body["error"]["code"], fixture.DEFAULT[caller] or "refused")
        # Nobody names an author but the credential.
        for claim in ("author", "agent", "chain", "principal"):
            ok, body = session.call("note_append", {
                "note": "claim.md", "title": "Claim", "observations": [line("Not mine")], claim: "person:dana"})
            run.expect("author", "%s claims %s" % (caller, claim), outcome((ok, body)), (False, "invalid_argument", 0))
    after = tree(run.host)
    run.check("write", judge.disk_problems(before, after, landed))
    for (vault, note), (caller, said) in landed.items():
        run.expect("write", "probes in %s, %s" % (vault, note),
                   re.findall(r"- \[decision\] (.*?) #inferred", after.get("%s/%s" % (vault, note), "")), [said])
    everything = "\n".join(after.values())
    run.expect("write", "refused probes in any file of a vault", [said for said in not_landed if said in everything], [])
    # Everyone who reads the vault is told the same author.
    for (vault, note), (caller, _) in landed.items():
        for reader in CALLERS:
            if fixture.cell(reader, vault) != "-":
                body = must(run.sessions[reader], "read", {"vault": vault, "note": note, "verbosity": "detailed"})
                run.check("author", judge.author_problems(
                    "%s in %s as %s reads it" % (caller, vault, reader), caller, body["lines"][0]["author"]))
    run.check("matrix", judge.matrix_problems(run.cells))


def pointers(run):
    """A line that corrects a restricted line by its id, and one that corrects a line
    that does not exist. Only someone who may read the first may be told of it."""
    word, vault = VAULTS["team/review"][0], "team/review"
    for caller, want in (("builder", None), ("assistant", [vault])):
        entries = []
        for target, line_id in ((word, run.line_ids[vault]), (ABSENT_WORD, "0" * 12)):
            body = must(run.sessions[caller], "note_append", {
                "vault": "org", "note": "correction-%s-%s.md" % (caller, target),
                "title": "Correction by %s, %s" % (caller, target),
                "observations": [line("Replaces [[%s#^%s]]" % (fixture.title_of(target), line_id), "supersedes")]})
            # All of the answer counts, but for what is new with every write.
            text = json.dumps(body)
            for own in (body["checksum"], body["write_id"], body["written"][0]["line_id"], line_id):
                text = text.replace('"%s"' % own, '"<id>"')
            entries.append(json.loads(text))
        real, absent = entries
        told, = real["unresolved"]
        run.expect("pointer", "%s is told of the line in" % caller,
                   [e["vault"] for e in told["elsewhere"]] if "elsewhere" in told else None, want)
        run.expect("pointer", "%s can tell the line from none" % caller,
                   judge.tells_apart(real, absent, word, vault, "team/" + fixture.ABSENT_NAME), want is not None)


# ---- 6. a credential's life ----

class Watch:
    """Asks the same harmless question over and over in one session, until a request that
    began after the cutoff is refused. That takes two refusals at most: after one that
    began earlier it waits for the cutoff to be known and asks once more."""

    def __init__(self, session, cutoff=None):
        self.session, self.answers, self.stopped, self.error = session, [], False, None
        self.known = threading.Event()
        if cutoff is not None:
            self.cut(cutoff)
        self.thread = threading.Thread(target=self.ask, daemon=True)
        self.thread.start()

    def cut(self, at):
        self.cutoff = at
        self.known.set()

    def ask(self):
        try:
            while not self.stopped:
                answer = self.session.raw("status", {})
                self.answers.append(answer)
                if answer.status != 200:
                    self.known.wait(client.DEADLINE)
                    if answer.began >= self.cutoff:
                        return
                    time.sleep(max(0, self.cutoff - time.time()))
                    continue
                if not self.session.result(answer)[0]:
                    raise RuntimeError("status failed: %r" % answer)
                time.sleep(0.01)
        except Exception as e:      # reported by `finish`, on the scene's own thread
            self.error = e

    def finish(self, seconds):
        self.thread.join(seconds)
        self.stopped = True
        self.thread.join(client.DEADLINE)
        if self.error:
            raise self.error
        return self.answers


def afterwards(run, name, caller):
    """A harmless call by `caller`, made once another credential for the same chain has
    ended. A live stream of that one shows the caller's calls and may not be sent this one.
    Gives the words by which to know it."""
    words = "asked after the end of a credential"
    must(run.sessions[caller], "search", {"query": words, "scope": ["notes"]})
    run.expect(name, "the call after the end is in the live activity",
               words in [e.get("args_summary") for e in run.trace(run.credentials[caller], "own=1&limit=1000")], True)
    return words


def refused_everywhere(run, name, label, credential, session):
    """Every way back in, for a credential that no longer works. With the refusal that
    came before, these are fewer tries than bring a 429."""
    address, token = run.host.address, credential.token
    tries = {
        "the open session on its open connection": lambda: session.raw("status", {}),
        "the open session after a reconnect": lambda: (session.reconnect(), session.raw("status", {}))[1],
        "the last answer again": session.resume,
        "the session's event stream": lambda: client.request(
            address, "GET", "/mcp", token, headers=dict(session.headers(), Accept="text/event-stream")),
        "a new session": lambda: client.Session(address, token).post(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": client.PROTOCOL, "capabilities": {},
                "clientInfo": {"name": "again", "version": "1"}}}),
        "an exchange": lambda: client.request(address, "POST", client.EXCHANGE, token, {"agent": "relay"}),
        "/api/session": lambda: client.request(address, "GET", "/api/session", token),
        "/api/trace": lambda: client.request(address, "GET", "/api/trace", token),
    }
    for way, attempt in tries.items():
        run.check(name, judge.unauthorized_problems("%s, %s" % (label, way), attempt()))


def works(run, name, label, session):
    """A call goes through, and the server says that it reaches what it should."""
    answer = session.raw("status", {})
    ok, body = session.result(answer) if answer.status == 200 else (False, {})
    run.expect(name, label, (ok, sorted(body["server"]["vaults"]) if ok else answer.status),
               (True, sorted(session.token.reach)))


def refused(run, name, label, session):
    run.check(name, judge.unauthorized_problems(label, session.raw("status", {})))


def unknown(run, name, label, session, token=None):
    """Neither a call nor the last answer again: the server says what it says of a
    session that never was, which is nothing against the token."""
    never = client.Session(session.address, token or session.token)
    never.id, never.last_event = "00000000-0000-4000-8000-000000000000", session.last_event
    for way, ask in (("a call", lambda s: s.raw("status", {}, token)), ("its last answer", lambda s: s.resume(token))):
        got, want = ask(session), ask(never)
        run.expect(name, "%s, %s" % (label, way), (got.status, got.body), (404, want.body))
        run.expect(name, "a session that never was, " + way, want.status, 404)


def revocation(run):
    """`credential revoke` while the credential is in use, several times over."""
    host, rounds = run.host, []
    for n in range(run.rounds):
        credential = host.issue("revoked %d" % n, CALLERS["builder"])
        session = run.open(credential)
        stream = client.Stream(host.address, "/api/events?own=1", credential.token)
        standing = client.Stream(host.address, "/mcp", credential.token, session.headers())
        run.expect("revocation", "the streams are served", (stream.status, standing.status), (200, 200))
        run.expect("revocation", "the session's stream says it is open",
                   standing.wait(lambda event, data: not data, PATIENCE) is not None, True)
        watch = Watch(session)
        until("answers before the revocation", lambda: len(watch.answers) >= 5 or watch.error)
        stream.wait(lambda event, data: event == "call", PATIENCE)
        run.expect("revocation", "the session's stream had ended before",
                   (standing.ended, standing.broken), (None, None))
        before = time.time()
        gone = host.revoke(credential)
        after = time.time()
        late = afterwards(run, "revocation", "builder")
        watch.cut(after)
        answers = watch.finish(10)
        run.expect("revocation", "state", gone["state"], "revoked")
        run.check("revocation", judge.cutoff_problems("round %d" % n, answers, before, after))
        if n == 0:
            time.sleep(max(0, after + 1 - time.time()))
            run.seen["the open MCP event stream of a session, 1 s after the revocation"] = (
                "closed" if standing.ended else "open, nothing sent")
        stream.closed_within(DENIED_WITHIN + 5)
        run.check("revocation", judge.denied_problems(
            "round %d" % n, stream.events, stream.ended, (before, after), DENIED_WITHIN, late))
        denied = [at for at, event, _ in stream.events if event == "denied"]
        served = [a.began for a in answers if a.status == 200]
        rounds.append({
            "command": after - before,
            "last request served, from the command's start": served[-1] - before,
            "live stream denied, from the command's end": denied[0] - after if denied else None})
        if n == 0:
            refused_everywhere(run, "revocation", "revoked", credential, session)
            again = host.revoke(credential)
            run.expect("revocation", "the time of the first revocation is kept", again["revoked"], gone["revoked"])
        run.expect("revocation", "the session's stream said", [d for _, _, d in standing.events if d], [])
        run.expect("revocation", "reading the session's stream failed", standing.broken, None)
        standing.close()
        stream.close()
        session.reconnect()
    run.times["revocation"] = {key: spread([r[key] for r in rounds if r[key] is not None]) for key in rounds[0]}


def spread(values):
    return {"min": round(min(values), 3), "max": round(max(values), 3), "n": len(values)} if values else None


def held(run):
    """A request that began before the revocation and ends after it. The server looks at
    the credential when it has the head. What happens then is written down, not judged:
    the contract speaks of the next request."""
    host, credential = run.host, run.host.issue("held", CALLERS["builder"])
    session = run.open(credential)
    call = client.HeldCall(session, "note_append", {
        "vault": "team/platform", "note": "held.md", "title": "Held",
        "observations": [line("Sent before the revocation, finished after it")]})
    time.sleep(1)       # for the head to be read
    host.revoke(credential)
    after = time.time()
    time.sleep(HOLD)
    answer = call.finish()
    refused(run, "revocation", "a new request beside it", session)
    landed = os.path.exists(host.note_file("team/platform", "held.md"))
    if answer.status == 200:
        ok, body = session.result(answer, call.number)
        run.expect("revocation", "the held write is served and lands", (ok, landed), (True, True))
        run.check("author", judge.author_problems("the held write", "builder", body["author"]))
        said = "served, and the note was written"
    else:
        run.check("revocation", judge.unauthorized_problems("the held write", answer))
        run.expect("revocation", "the refused held write left a note", landed, False)
        said = "refused"
    run.seen["a write whose head came before the revocation, its body %.0f s after" % (
        answer.began - after)] = said


def expiry(run):
    """A short credential and two exchanged from it, all in use when their time is over."""
    host, asked = run.host, int(time.time())
    parent = host.issue("short", CALLERS["alice"], "%ds" % LIFETIME)
    if not asked + LIFETIME <= parent.expires <= time.time() + LIFETIME:
        raise RuntimeError("a credential for %d s ends %.0f s after it was asked for" % (
            LIFETIME, parent.expires - asked))
    _, child = host.exchange("short child", parent, "assistant")
    _, grandchild = host.exchange("short grandchild", child, "relay")
    line_ = [parent, child, grandchild]
    run.expect("expiry", "exchanged credentials end with their parent",
               [c.expires for c in line_], [parent.expires] * 3)
    sessions = [run.open(c) for c in line_]
    stream = client.Stream(host.address, "/api/events?own=1", parent.token)
    run.expect("expiry", "the stream is served", stream.status, 200)
    watches = [Watch(s, parent.expires) for s in sessions]
    time.sleep(max(0, parent.expires - time.time()))
    late = afterwards(run, "expiry", "alice")
    firsts = []
    for credential, watch in zip(line_, watches):
        answers = watch.finish(max(0, parent.expires - time.time()) + 10)
        run.check("expiry", judge.cutoff_problems(credential.label, answers, parent.expires, parent.expires))
        firsts += [a.began - parent.expires for a in answers if a.status == 401][:1]
    stream.closed_within(DENIED_WITHIN + 5)
    run.check("expiry", judge.denied_problems(
        "live activity", stream.events, stream.ended, (parent.expires, parent.expires), DENIED_WITHIN, late))
    denied = [at for at, event, _ in stream.events if event == "denied"]
    stream.close()
    refused_everywhere(run, "expiry", "expired", parent, sessions[0])
    refused_everywhere(run, "expiry", "expired with its parent", child, sessions[1])
    refused_everywhere(run, "expiry", "expired with the parent of its parent", grandchild, sessions[2])
    listed = host.credentials()
    run.expect("expiry", "states", [listed[c.id]["state"] for c in line_], ["expired"] * 3)
    run.times["expiry"] = {"first refused request, from the expiry": spread(firsts),
                           "live stream denied, from the expiry": spread([d - parent.expires for d in denied])}
    # From a credential without an end, an exchange lives an hour.
    began = int(time.time())
    _, child = host.exchange("an hour", run.credentials["alice"], "assistant")
    run.expect("expiry", "an exchanged credential lives an hour from its exchange",
               began + 3600 <= child.expires <= time.time() + 3600, True)


def replacement(run):
    """A worker's credential is replaced while it works: issue, move over, revoke."""
    host, note = run.host, {"vault": "team/platform", "note": "rotation.md"}
    old = host.issue("old", CALLERS["builder"])
    first = run.open(old)
    _, helper = host.exchange("exchanged from the old", old, "relay")
    helping = run.open(helper)
    works(run, "replacement", "what was exchanged from the old one", helping)
    before = must(first, "note_append", dict(note, title="Rotation", observations=[line("Written with the old one")]))
    new = host.issue("new", CALLERS["builder"])
    # A session belongs to the credential that opened it, whoever that names.
    unknown(run, "replacement", "the old session with the new token", first, new.token)
    second = run.open(new)
    works(run, "replacement", "the old one beside the new one", first)
    works(run, "replacement", "the new one beside the old one", second)
    after = must(second, "note_append", dict(note, expected_checksum=must(second, "read", note)["loc"]["checksum"],
                                             observations=[line("Written with the new one")]))
    host.revoke(old)
    refused_everywhere(run, "replacement", "the old one once revoked", old, first)
    refused_everywhere(run, "replacement", "what was exchanged from it", helper, helping)
    works(run, "replacement", "the new one once the old one is revoked", second)
    run.expect("replacement", "the author's id", after["author"]["id"], before["author"]["id"])
    lines = must(second, "read", dict(note, verbosity="detailed"))["lines"]
    for entry in lines:
        run.check("author", judge.author_problems("a line across the replacement", "builder", entry["author"]))
    run.expect("replacement", "lines kept", len(lines), 2)
    # The host can still tell which credential wrote what.
    log = {}
    for name, data in secrets_scan.live_files(host.note_file("team/platform", ".exograph/writes")):
        for text in data.decode().splitlines():
            entry = json.loads(text)
            log[entry.get("id")] = entry.get("credential")
    listed, refs = host.credentials(), [judge.reference(c.token.text) for c in (old, new)]
    run.expect("replacement", "credentials in the write log", [log[before["write_id"]], log[after["write_id"]]], refs)
    run.expect("replacement", "references in the list", [listed[c.id]["ref"] for c in (old, new)], refs)
    run.expect("replacement", "states", [listed[c.id]["state"] for c in (old, new)], ["revoked", "live"])


def descendants(run):
    """Revoking a credential ends what was exchanged from it, and nothing else."""
    host = run.host
    parent = host.issue("parent", CALLERS["alice"])
    _, child = host.exchange("child", parent, "assistant")
    _, sibling = host.exchange("sibling", parent, "relay")
    _, grandchild = host.exchange("grandchild", child, "relay")
    sessions = {c.label: run.open(c) for c in (parent, child, sibling, grandchild)}
    host.revoke(child)
    for label, check in (("child", refused), ("grandchild", refused), ("sibling", works), ("parent", works)):
        check(run, "descendants", "%s once the child is revoked" % label, sessions[label])
    host.revoke(parent)
    for label in ("sibling", "parent"):
        refused(run, "descendants", "%s once the parent is revoked" % label, sessions[label])
    # Again with every link between the revoked one and the last still good by itself.
    root = host.issue("root", CALLERS["alice"])
    _, middle = host.exchange("middle", root, "assistant")
    _, last = host.exchange("last", middle, "relay")
    below = [(c, run.open(c)) for c in (last, middle)]
    for _, session in below:
        works(run, "descendants", "a session before the root is revoked", session)
    stream = client.Stream(host.address, "/api/events?own=1", last.token)
    until("a call in the live activity", lambda: (
        works(run, "descendants", "the last before the root is revoked", below[0][1]),
        any(event == "call" for _, event, _ in stream.events))[1])
    cut = [time.time()]
    host.revoke(root)
    cut.append(time.time())
    late = afterwards(run, "descendants", "relay for alice")
    for credential, session in below:
        refused_everywhere(run, "descendants", "%s once the root is revoked" % credential.label, credential, session)
    stream.closed_within(DENIED_WITHIN + 5)
    run.check("descendants", judge.denied_problems(
        "the last one's live activity", stream.events, stream.ended, cut, DENIED_WITHIN, late))
    stream.close()
    works(run, "descendants", "another credential of the same person", run.sessions["alice"])
    for agent in ("assistant", "builder"):
        answer, _ = host.exchange("not to be", run.credentials["dana"], agent)
        run.expect("descendants", "dana exchanges for %s" % agent,
                   (answer.status, answer.json().get("error", {}).get("code")), (403, "refused"))


def person_leaves(run):
    """Alice is taken out of `exograph.toml`, and put back. No credential is touched."""
    host = run.host
    host.configure(people={k: v for k, v in fixture.PEOPLE.items() if k != "alice"})
    try:
        for caller, chain in CALLERS.items():
            # The assistant itself passes to the first team it is in (contract 7.1).
            check = refused if "person:alice" in chain else works
            check(run, "membership", "%s once alice left" % caller, run.sessions[caller])
    finally:
        host.configure()
    for caller in CALLERS:
        works(run, "membership", "%s once alice is back" % caller, run.sessions[caller])


def reconnects(run):
    """A dropped connection, an ended session and a restarted server."""
    host, credential = run.host, run.credentials["builder"]
    session = run.open(credential)
    first = session.raw("status", {})
    session.result(first)
    session.reconnect()
    again = session.resume()
    run.expect("reconnect", "the last answer again",
               [d for _, _, d in client.frames(again.body) if d], [d for _, _, d in client.frames(first.body) if d])
    works(run, "reconnect", "the session on a new connection", session)
    run.expect("reconnect", "ending the session", session.end().status, 202)
    unknown(run, "reconnect", "the ended session", session)
    gone = host.issue("revoked before a restart", CALLERS["builder"])
    kept, lost = run.open(credential), run.open(gone)
    works(run, "reconnect", "a session before the restart", kept)
    host.revoke(gone)
    run.expect("reconnect", "exit of the server", host.stop(), 0)
    host.start()
    for one in (kept, lost):
        one.address = host.address
        one.connection = client.connect(host.address)
    unknown(run, "reconnect", "a session of before the restart", kept)
    works(run, "reconnect", "a new session with the same token", run.open(credential))
    refused(run, "reconnect", "a credential revoked before the restart", lost)


# ---- 7. tokens that never worked ----

def invalid(run):
    host = run.host
    address, other = host.address, host.issue("other", CALLERS["reviewer"])
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    accept = {"Accept": "application/json, text/event-stream"}
    # A good credential for each way in, so that none is locked out here.
    api, bare, inside = (host.issue(label, CALLERS["builder"]) for label in ("good", "good, bare", "good, inside"))
    session = run.open(inside)
    works(run, "invalid", "the session to try them in", session)
    for good, way, attempt in (
            (api, "/api/session", lambda value: client.request(address, "GET", "/api/session", value)),
            (bare, "/mcp", lambda value: client.request(address, "POST", "/mcp", value, ping, accept)),
            (inside, "an open session", lambda value: client.request(
                address, "POST", "/mcp", value, session.message("tools/call", {"name": "status", "arguments": {}}),
                session.headers()))):
        for label, value in not_good(host, good, other):
            run.check("invalid", judge.unauthorized_problems("%s, %s" % (label, way), attempt(value)))
        works(run, "invalid", "the right token after them", run.open(good))
    works(run, "invalid", "the session they were tried in", session)


def not_good(host, good, other):
    """`Authorization` values that must not work, made after a credential that does. The
    secret they need is invented where it can be."""
    text = good.token.text
    head, secret = text.rsplit("_", 1)
    with open(os.path.join(host.root, "credentials", good.id + ".json")) as f:
        stored = json.load(f)["token_sha256"]
    return (
        ("no header", None),
        ("another scheme", "Basic " + INVENTED),
        ("an empty token", "Bearer "),
        ("not a token", "Bearer builder"),
        ("an unknown id", "Bearer exg_%s_%s" % ("0" * 12, INVENTED)),
        ("a wrong secret", "Bearer %s_%s" % (head, INVENTED)),
        ("the stored hash", "Bearer %s_%s" % (head, stored)),
        ("half a secret", "Bearer " + text[:-32]),
        ("the id alone", "Bearer " + head),
        ("another's secret", "Bearer %s_%s" % (other.token.text.rsplit("_", 1)[0], secret)))


def retries(run):
    """A worker that goes on with a revoked token beside one that works, and somebody
    guessing at the working one, all from one address."""
    host = run.host
    good, gone = (host.issue(label, CALLERS["builder"]) for label in ("working", "retrying"))
    session = run.open(good)
    host.revoke(gone)
    run.check("retries", judge.lockout_problems("a revoked token", [
        client.request(host.address, "GET", "/api/session", gone.token) for _ in range(WRONG_TRIES + 2)],
        WRONG_TRIES))
    works(run, "retries", "the working one beside it", session)
    guess = "Bearer %s_%s" % (good.token.text.rsplit("_", 1)[0], INVENTED)

    def guesses(tries):
        return [client.request(host.address, "GET", "/api/session", guess) for _ in range(tries)]

    run.check("retries", judge.lockout_problems("guesses at the working one", guesses(WRONG_TRIES + 2), WRONG_TRIES))
    works(run, "retries", "the right token of a locked id", session)
    run.check("retries", judge.lockout_problems(
        "guesses once the right token cleared the count", guesses(WRONG_TRIES + 1), WRONG_TRIES))


def sessions_left_open(run):
    """A worker that reconnects without ending its sessions uses up its places, which it
    shares with what was exchanged from its credential. A new one has places of its own."""
    host = run.host
    parent = host.issue("leaving sessions open", CALLERS["builder"])
    _, child = host.exchange("sharing its places", parent, "relay")
    opened = [run.open(child)]
    try:
        while len(opened) <= SESSIONS:
            opened.append(run.open(parent))
    except client.Refused:
        pass
    run.expect("sessions", "sessions at once", len(opened), SESSIONS)
    for credential in (parent, child):
        try:
            run.open(credential)
            refusal = None
        except client.Refused as e:
            refusal = (e.answer.status, e.answer.json()["error"]["code"])
        run.expect("sessions", "one more, " + credential.label, refusal, (429, "refused"))
    run.expect("sessions", "different ids", len({s.id for s in opened}), SESSIONS)
    for n, session in enumerate(opened, 1):
        works(run, "sessions", "number %d of them" % n, session)
    works(run, "sessions", "a new credential beside them",
          run.open(host.issue("with places of its own", CALLERS["builder"])))
    run.expect("sessions", "ending one", opened[0].end().status, 202)
    works(run, "sessions", "the place it left", run.open(parent))
    for session in opened[1:]:
        session.end()


# ---- 8. tokens stay secret ----

def look_at_processes(run):
    """The command lines as the system lists them, and the server's environment."""
    host = run.host
    listed = secrets_scan.command_lines()
    run.expect("secrets", "the server is in the list of processes", host.root.encode() in listed, True)
    run.check("secrets", ["%s in the arguments of a process" % l
                          for l in secrets_scan.found_in(listed, host.tokens, strangers=False)])
    started = secrets_scan.environment(host.process.pid)
    if started is not None:
        run.check("secrets", ["%s in the server's environment" % l
                              for l in secrets_scan.found_in(started, host.tokens)])


def look_at_files(run, work):
    """Everything the service left behind, with the server stopped."""
    host, seen, history = run.host, 0, b""
    run.check("secrets", ["%s in the name of a file" % l
                          for l in secrets_scan.found_in(secrets_scan.names(work), host.tokens)])
    for path, data in secrets_scan.files(work):
        seen += 1
        run.check("secrets", ["%s in %s" % (l, path) for l in secrets_scan.found_in(data, host.tokens)])
    for path, data in secrets_scan.git_objects(host.root, host.env):
        history += data
        run.check("secrets", ["%s in git, %s" % (l, path) for l in secrets_scan.found_in(data, host.tokens)])
    run.expect("secrets", "the scan sees the message of a commit", fixture.COMMIT_WORD.encode() in history, True)
    if run.cells:
        run.expect("secrets", "the scan sees a note in its vault's history",
                   VAULTS["org"][0].encode() in history, True)
    for name in os.listdir(os.path.join(host.root, "credentials")) if host.tokens else ():
        mode = os.stat(os.path.join(host.root, "credentials", name)).st_mode & 0o777
        run.expect("secrets", "mode of a credential's file", oct(mode), oct(0o600))
    run.seen["tokens looked for"], run.seen["files looked through"] = len(host.tokens), seen


def fit_to_keep(work):
    """Whether what a run leaves in `work` may stay there: no token is in any file or
    name, nor in the history of any repository. A look that fails is a no."""
    env = {"PATH": os.environ["PATH"], "HOME": work, "GIT_CONFIG_NOSYSTEM": "1"}
    try:
        for looks in (secrets_scan.files(work), secrets_scan.git_objects(work, env), [("", secrets_scan.names(work))]):
            if any(secrets_scan.found_in(data, client.known) for _, data in looks):
                return False
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return False
    return True


def surfaced(what, token, status, sent, received):
    """Watches everything that anyone is sent, headers, stray events and errors too:
    nothing in it may be of a vault out of the token's reach, but for the words of the
    request itself. Who is refused, or comes without a token, has no reach at all."""
    readable = token.reach if token and status == 200 else set()
    for problem in judge.words_problems(what, token.label if token else "nobody", received, readable, sent):
        if problem not in out_of_reach:
            out_of_reach.append(problem)


out_of_reach = []


# ---- the run ----

def serve(run):
    run.host.start()


# Each group has a service of its own, so they run side by side, and each starts with no
# refused tokens on its count.
GROUPS = {
    "access": (seed, reported, surface, unchanged, indexed_code, leave_team, by_name, writes, pointers),
    "pagination": (paginated,),
    "revocation": (revocation, held, replacement),
    "expiry": (expiry, descendants, person_leaves, reconnects),
    "refusals": (invalid, retries, sessions_left_open),
}


def play(binary, work, scenes, rounds):
    """The scenes in order, on a service made for them. One that breaks down is a
    problem and the next still runs, but nothing can without the first of them."""
    os.mkdir(work)
    run = Run(Host(binary, work, paged=paginated in scenes), rounds)
    try:
        for scene in (serve, connect) + scenes:
            try:
                scene(run)
            except Exception as e:
                at = [f for f in traceback.extract_tb(e.__traceback__) if f.filename == os.path.abspath(__file__)]
                run.problems.append("%s broke down at line %d: %s" % (scene.__name__, at[-1].lineno, client.safe(e)))
                if scene in (serve, connect, seed):
                    break
        else:
            look_at_processes(run)
    finally:
        run.expect("server", "exit", run.host.stop(), 0)
    try:
        look_at_files(run, work)
    except Exception as e:
        run.problems.append("the look at the files broke down: " + client.safe(e))
    return run


def merged(runs):
    """One report of all groups."""
    whole = Run(None, 0)
    for run in runs:
        whole.problems += run.problems
        whole.cells.update(run.cells)
        whole.times.update(run.times)
        for name, count in run.checks.items():
            whole.checks[name] = whole.checks.get(name, 0) + count
        for name, value in run.seen.items():
            whole.seen[name] = whole.seen.get(name, 0) + value if isinstance(value, int) else value
    whole.expect("secrets", "answers and commands that held a token", client.leaked, [])
    whole.expect("surface", "out of reach in anything sent", out_of_reach, [])
    whole.expect("surface", "headers that tell something", client.uneven(), [])
    return whole


def report(run, out):
    text = []
    if all(len(c) == 3 for c in run.cells.values()) and run.cells:
        cells = judge.observed(run.cells)
        text += ["Access, as reads and writes went through:", "", fixture.matrix(cells), ""]
        out["matrix"] = {c: {v: cells[c, v] for v in VAULTS} for c in CALLERS}
    for what, times in run.times.items():
        text += ["%s: %s: %s" % (what, label, t and "%(min).3f to %(max).3f s (%(n)d)" % t)
                 for label, t in times.items()]
    text += ["seen: %s: %s" % item for item in run.seen.items()]
    text += ["checks: " + ", ".join("%s %d" % item for item in sorted(run.checks.items()))]
    text += ["problem: " + p for p in run.problems[:SHOWN]]
    if len(run.problems) > SHOWN:
        text.append("and %d problems more; --out has them all" % (len(run.problems) - SHOWN))
    out.update(times=run.times, seen=run.seen, checks=run.checks, problems=run.problems)
    return "\n".join(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True, help="an exograph built from rattle/rust")
    parser.add_argument("--rounds", type=int, default=5, help="revocations to time (5)")
    parser.add_argument("--out", help="write the report as JSON")
    parser.add_argument("--keep", metavar="DIR",
                        help="leave the roots and the servers' logs in DIR, which must not exist")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds is 1 or more")
    binary = os.path.abspath(args.binary)
    if args.keep:
        os.mkdir(args.keep, 0o700)
    # A server with few file descriptors allows fewer sessions, and may (contract 7.4).
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if resource.RLIM_INFINITY != hard < OPEN_FILES:
        parser.error("this needs %d open files, and the limit here is %d" % (OPEN_FILES, hard))
    if resource.RLIM_INFINITY != soft < OPEN_FILES:
        resource.setrlimit(resource.RLIMIT_NOFILE, (OPEN_FILES, hard))
    # Ended like this, it still stops its servers.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    work = os.path.abspath(args.keep) if args.keep else tempfile.mkdtemp(prefix="exograph-identity-")
    out = {}
    client.readers.append(surfaced)
    try:
        with ThreadPoolExecutor(len(GROUPS)) as pool:
            runs = list(pool.map(lambda name: play(binary, os.path.join(work, name), GROUPS[name], args.rounds),
                                 GROUPS))
        run = merged(runs)
        text = report(run, out)
        out["result"] = "FAIL" if run.problems else "PASS"
        # The last word on the output itself: nothing with a token in it is shown.
        shown = text + json.dumps(out)
        if secrets_scan.found_in(shown.encode(), client.known):
            print("FAIL: the report held a token, so it is not shown")
            return 1
        print(text)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(out, f, indent=1, sort_keys=True)
                f.write("\n")
        print(out["result"])
        return 1 if run.problems else 0
    except Exception as e:
        print("FAIL: the run broke down: " + client.safe(e))
        return 1
    finally:
        if args.keep and not fit_to_keep(work):
            print("a token was found in %s, or it could not be searched: it is not kept" % args.keep)
            args.keep = None
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
            if os.path.exists(work):
                print("%s could not be removed. Look at it before you share it" % work)


if __name__ == "__main__":
    sys.exit(main())
