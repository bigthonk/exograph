#!/usr/bin/env python3
"""A client disappears during `note_append`: how does the next one know whether it landed?

    python3 eval/interrupted_writes/run.py [--binary target/release/exograph] [--jobs 12]
                                           [--out report.json] [--keep DIR]

Python standard library only. No model, no network, no key. Every root is a disposable copy
of one small synthetic one. README.md says what each part shows; `durable.py` works out the
expected answers from the files. Exits 1 when an answer differs from them.
"""

import argparse
import collections
import concurrent.futures
import contextlib
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import durable  # noqa: E402
import mcp  # noqa: E402
import session  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
VAULT, PRIVATE = "team/dock", "person/alice"
LOG, NEW = "berths/log.md", "berths/night.md"       # the note that is there, and one that is not
PILOT = {"flags": ["--as", "agent:pilot", "--for", "person:alice"],
         "reach": {"org", "team/dock", "person/alice", "agent/pilot"}}
BOB = {"flags": ["--as", "person:bob"], "reach": {"org", "team/dock", "person/bob"}}
CONFIG = """schema = 2
organisation = "harbour"

[people.alice]
teams = ["dock"]

[people.bob]
teams = ["dock"]

[agents.pilot]
kind = "ai"
owner = "person:alice"
"""
MODEL = "anthropic/claude-fable-5-2"
FIRST, WANTED = "The berth list is open", "Berth four takes the ferry"
WORDS = ["list", "ferry"]       # one of each of those, and in no title
TRIES = 5                       # of one write, or of one rebuild, before giving up
HELD = 2                        # seconds that a write is made to wait for its turn, at least
PATIENCE = 20                   # and at most, after those: the server gives up after 30


class NotIndexed(Exception):
    """The answer needs an index that is being rebuilt."""


# ---- a client ----

class Client:
    """One session. Every call has a deadline, after which the server is killed."""

    def __init__(self, evaluation, root, who, version="1"):
        self.who, self.deadline = who, evaluation.deadline
        self.server = mcp.Server(evaluation.binary, root, who["flags"])
        self.within(self.server.handshake, "harbour-app", version)

    def within(self, act, *args):
        timer = threading.Timer(self.deadline, self.server.proc.kill)
        timer.start()
        try:
            return act(*args)
        finally:
            timer.cancel()

    def call(self, tool, args):
        ok, body, _ = self.within(self.server.call, tool, args)
        if not ok and body["error"]["code"] == "not_indexed":
            raise NotIndexed(body["error"]["message"])
        return ok, body

    def send(self, tool, args):
        """Sends a call and does not wait for the answer."""
        message = {"jsonrpc": "2.0", "id": 10 ** 6, "method": "tools/call", "params": {"name": tool, "arguments": args}}
        self.server.proc.stdin.write((json.dumps(message) + "\n").encode())
        self.server.proc.stdin.flush()

    def kill(self):
        self.server.proc.kill()
        self.server.proc.wait()
        for pipe in (self.server.proc.stdin, self.server.proc.stdout):
            with contextlib.suppress(BrokenPipeError):
                pipe.close()

    def leave(self):
        """Goes away without ending the server: nobody reads its answers any more."""
        self.server.proc.stdout.close()
        self.server.proc.stdin.close()

    def read(self, note):
        """The note with its lines and who wrote them, or None when there is none."""
        ok, body = self.call("read", {"vault": VAULT, "note": note, "verbosity": "detailed"})
        if not ok and body["error"]["code"] == "not_found":
            return None
        if not ok:
            raise RuntimeError("read: %r" % body)
        return body

    def look(self, note):
        """`read`, once every line has its `write_id`. A line has none until the indexer has
        seen it, and one that was typed or changed by hand never gets one."""
        until = time.monotonic() + self.deadline
        while True:
            body = self.read(note)
            if body is None or all("write_id" in x for x in body["lines"]) or time.monotonic() > until:
                return body
            time.sleep(0.1)


def observe(client, note):
    """What this client is told about the note, in the form of `durable.expected`."""
    body = client.read(note)
    found = {}
    for word in WORDS:
        ok, hits = client.call("search", {"query": word, "scope": ["notes"], "vault": [VAULT], "limit": 100})
        if not ok or hits["more"]:
            raise RuntimeError("search: %r" % hits)
        found[word] = sorted(h["loc"]["lines"][0] for h in hits["hits"] if h["loc"]["note"] == note)
    evidence = []
    if body:
        ok, links = client.call("links", {"vault": VAULT, "note": note, "kind": ["evidence"], "direction": "out", "limit": 100})
        if not ok or links["more"]:
            raise RuntimeError("links: %r" % links)
        evidence = sorted((e["from"]["lines"][0], e["to"]["vault"], e["to"]["note"], e["to"]["checksum"])
                          for e in links["edges"])
    ok, status = client.call("status", {})
    if not ok:
        raise RuntimeError("status: %r" % status)
    return {
        "checksum": body and body["loc"]["checksum"],
        "text": body and body["text"],
        "lines": [(x["loc"]["lines"][0], x["loc"]["line_id"], x.get("write_id"), x["author"]["id"])
                  for x in (body["lines"] if body else [])],
        "found by search": found,
        "evidence": evidence,
        "lines counted by status": status["vault"]["lines"],
    }


# ---- the rule for a write that was not answered ----

def plain(request):
    """Whether the call adds one line, and one of the form that `written` looks for. The server
    writes others in another way: `superseded` as `[supersedes]`, a page without its `@`, and maybe an anchor in the text."""
    one, *more = request.get("observations") or [{}]
    source, *others = one.get("sources") or [{}]
    if "relations" in request or more or others or set(one) != set(observation("")) or set(source) != {"title", "at"}:
        return False
    return (one["category"] == "decision" and re.fullmatch("m[0-9]+", source["at"]) is not None
            and "@" not in one["text"] and "://" not in one["text"]
            and all(x == " ".join(x.split()) for x in (one["text"], source["title"])))


def written(line, observation, actor):
    """The author id in this line of a note, if the line is this observation written by this
    actor, or else None. The day of the write stands in the line too, and may be any."""
    [source] = observation["sources"]
    found = re.fullmatch(r"- \[%s\] %s #%s \(by:%s@([0-9a-f]{8}) \d{4}-\d\d-\d\d\) src:\[\[%s\]\] @%s \(%s\)" % tuple(
        re.escape(x) for x in (observation["category"], observation["text"], observation["provenance"],
                               actor.partition(":")[2], source["title"], source["at"], observation["date"])), line)
    return found and found[1]


def known(lines):
    """What tells these lines from ones added later: the write, or else the line itself."""
    return {x.get("write_id") or x["loc"]["line_id"] for x in lines}


def reconcile(client, request, seen):
    """Settles a write that may or may not have landed. `request` is the call exactly as it
    was sent and `seen` the `known` lines of the note when it was. Returns (end, write id):

    - The note still has the checksum the call was sent with, or is still not there: the
      write is not in it, so the same call goes again. Its checksum makes that safe even if
      the first one is still under way, since only one of the two can land.
    - The note changed, and has one new line with these words by this very author: taken as
      the write. Words alone prove nothing, as the same line may have been written before
      on purpose.
    - It has several, or one by the same actor under another author id, which a new version
      of the client gives, or a new line that stays without a write, which may be this one
      changed by hand: nothing the server says settles it. A person does.
    - It has none of these: the write is not in the note now. The call goes again on the new
      checksum.

    This is for a call whose line `written` knows, and no other is taken. A relation, for one,
    is a line that names no author."""
    if not plain(request):
        raise ValueError("not a call that this rule can settle: %r" % request)
    ok, status = client.call("status", {"verbosity": "detailed"})
    if not ok:
        raise RuntimeError("status: %r" % status)
    me = status["author"]
    if "model" in request and me.get("model_trust") != "configured":     # `status` cannot know it
        me = dict(me, model=request["model"], model_trust="client-reported")
    mine = session.author_id(me)
    for _ in range(TRIES):
        body = client.look(request["note"])
        now = body and body["loc"]["checksum"]
        if body is None and "expected_checksum" in request:
            raise RuntimeError("%s is gone" % request["note"])
        if now != request.get("expected_checksum"):
            text = body["text"].split("\n")
            new = [x for x in body["lines"] if not known([x]) <= seen]
            alike = [(by, x.get("write_id")) for x in new
                     for by in [written(text[x["loc"]["lines"][0] - 1], request["observations"][0], me["actor"])]
                     if by or "write_id" not in x]
            if alike:
                [(by, ident), *more] = alike
                return ("found", ident) if by == mine and ident and not more else ("ambiguous", None)
            seen = seen | known(new)
            request = {k: v for k, v in request.items() if k not in ("title", "type")}
            request["expected_checksum"] = now
        ok, answer = client.call("note_append", request)
        if ok:
            return "landed", answer["write_id"]
        if not refused_as_changed(answer):
            raise RuntimeError("note_append: %r" % answer)
    return "gave up", None


def refused_as_changed(answer):
    """Whether the answer says that the note is no longer what the call was made for: it has
    another checksum, or it was to be created and is there."""
    error = answer["error"]
    return error["code"] == "stale_checksum" or (error["code"], error.get("field")) == ("invalid_argument", "title")


# ---- a receipt after a correction, without a retry ----

def complete(body, note):
    """A whole scoped read of one of our append-only fixtures, including every observation."""
    if (not body or body.get("vaults") != [VAULT] or body.get("truncated") is not False
            or body.get("cut") or body.get("next") or not isinstance(body.get("text"), str)):
        return False
    loc = {"vault": VAULT, "note": note, "checksum": durable.checksum(body["text"].encode())}
    expected = [dict(loc, lines=[n, n], line_id=durable.line_id(row))
                for n, row in enumerate(body["text"].splitlines(), 1) if row.startswith("- [")]
    return (body.get("loc") == loc and bool(expected) and isinstance(body.get("lines"), list)
            and [x.get("loc") for x in body["lines"]] == expected)


def correction(read, body, old):
    """One immediate replacement, agreed on in both directions. Never fall back to the old line."""
    by = old.get("superseded_by")
    n = old["loc"]["lines"][0]
    if (not isinstance(by, list) or len(by) != 1 or not isinstance(by[0], dict) or by[0].get("vault") != VAULT
            or [s.get("by") for s in body.get("superseded", []) if s.get("line") == n] != [by]):
        return None
    [ref] = by
    note = ref.get("note")
    if note not in (LOG, NEW):
        return None
    target = body if note == LOG else read(note)
    if not complete(target, note):
        return None
    matches = [x for x in target["lines"] if x["loc"] == ref]
    if len(matches) != 1:
        return None
    [new] = matches
    pointer = {"type": "supersedes", "target": "Log", "line_id": old["loc"]["line_id"], "resolved": True}
    if (new.get("category") != "supersedes" or new.get("pointers") != [pointer]
            or not mcp.WRITE_ID.fullmatch(new.get("write_id") or "") or new["write_id"] == old["write_id"]
            or old.get("valid") != {"from": "2026-12-01", "to": "2026-12-02"}
            or new.get("valid") != {"from": "2026-12-02"}
            or new.get("superseded_by")
            or any(s.get("line") == ref["lines"][0] for s in target.get("superseded", []))):
        return None
    return dict(ref, write_id=new["write_id"])


def receipt(read, prior, request):
    """The receiver has a scoped read function, the preceding acknowledgement in the same
    serial session and the call sent next. No access to the lost answer or the vault files."""
    unknown = {"delivery": "unknown", "action": "withhold"}
    if (not plain(request) or request.get("vault") != VAULT or request.get("note") != LOG
            or not prior or prior.get("vault") != VAULT or prior.get("note") != LOG
            or not prior.get("checksum") or prior["checksum"] != request.get("expected_checksum")
            or not (prior.get("author") or {}).get("id") or not prior["author"].get("actor")
            or not re.fullmatch(r"[0-9a-f]{12}\.[1-9][0-9]*", prior.get("write_id") or "")):
        return unknown
    try:
        body = read(LOG)
    except NotIndexed:
        return unknown
    if not complete(body, LOG):
        return unknown
    rows = body["lines"]
    previous = [x for x in rows if x.get("write_id") == prior["write_id"]]
    if len(previous) != 1 or previous[0].get("author") != prior.get("author"):
        return unknown
    at = previous[0]["loc"]
    n = at["lines"][0]
    text = body["text"].splitlines(keepends=True)
    if (prior.get("written") != [{"line": n, "line_id": at["line_id"]}]
            or durable.checksum("".join(text[:n]).encode()) != prior["checksum"]):
        return unknown
    if body["loc"]["checksum"] == prior["checksum"]:
        return {"delivery": "undelivered", "action": "withhold"}
    prefix, number = prior["write_id"].split(".")
    ident = "%s.%d" % (prefix, int(number) + 1)
    matches = [x for x in rows if x.get("write_id") == ident]
    if len(matches) != 1:
        return unknown
    [old] = matches
    author = prior["author"]
    if (old["loc"]["lines"][0] != n + 1 or old.get("author") != author
            or written(text[n].rstrip("\n"), request["observations"][0], author["actor"]) != author["id"]):
        return unknown
    result = {"delivery": "delivered", "original": dict(old["loc"], write_id=ident), "action": "withhold"}
    try:
        current = correction(read, body, old)
    except NotIndexed:
        return result
    if current:
        result.update(action="use correction", current=current)
    return result


# ---- the evaluation ----

def observation(text):
    return {"category": "decision", "text": text, "provenance": "stated", "date": "2026-12-01",
            "sources": [{"title": "Tide table", "at": "m1"}]}


class Evaluation:
    def __init__(self, binary, work, deadline, kills):
        self.binary, self.work, self.deadline, self.kills = binary, work, deadline, kills
        self.base = os.path.join(work, "base")
        self.lock, self.made, self.repeated = threading.Lock(), 0, collections.Counter()

    # -- roots and sessions --

    def sync(self, root):
        """`exograph sync`: None, or why it failed."""
        done = subprocess.run([self.binary, "sync", "--root", root, "--no-fetch"],
                              capture_output=True, text=True, timeout=self.deadline)
        return " ".join((done.stdout + done.stderr).split()) if done.returncode else None

    def synced(self, root):
        why = self.sync(root)
        if why:
            raise RuntimeError("exograph sync failed: %s" % why)

    def rebuild(self, root):
        """Deletes `index/` and rebuilds it, as a person would with a server still open. That
        server can be writing there at that moment, and then the files come back or `sync`
        fails, and both commands are given again; or it takes the indexing over, and `sync`
        is refused. `repeated` counts these, and the report has them."""
        for n in range(TRIES):
            with contextlib.suppress(OSError):
                shutil.rmtree(os.path.join(root, "index"))
            if os.path.exists(os.path.join(root, "index")):
                why = "index/ was written to while it was deleted"
            else:
                why = self.sync(root)
                if why is None:
                    return
            taken = "is indexing this root" in why
            with self.lock:
                self.repeated["the open server rebuilt it" if taken else why] += 1
            if taken:
                return
        raise RuntimeError("the index could not be rebuilt: %s" % why)

    def make_base(self):
        for vault, title in ((VAULT, "Tide table"), (PRIVATE, "Private worry")):
            sources = os.path.join(self.base, "vaults", vault, "sources")
            os.makedirs(sources)
            with open(os.path.join(sources, "it.md"), "w") as f:
                f.write("---\ntitle: %s\ntype: source\n---\n# %s\n\nm1 Alice: high water is at nine.\n" % (title, title))
        with open(os.path.join(self.base, "exograph.toml"), "w") as f:
            f.write(CONFIG)
        self.synced(self.base)
        with self.client(self.base, PILOT) as client:
            ok, body = client.call("note_append", self.request(self.base, LOG, FIRST))
        if not ok:
            raise RuntimeError("note_append: %r" % body)
        self.synced(self.base)

    def copy(self, root):
        with self.lock:
            self.made += 1
            new = os.path.join(self.work, "root-%03d" % self.made)
        if root == self.base:
            shutil.copytree(root, new)
        else:       # a server may be writing its index
            shutil.copytree(root, new, ignore=shutil.ignore_patterns("index"))
            self.synced(new)
        return new

    @contextlib.contextmanager
    def client(self, root, who, version="1"):
        client = Client(self, root, who, version)
        try:
            yield client
        finally:
            client.kill()

    def request(self, root, note, text):
        """The call that adds `text` to the note as it is now, or creates the note."""
        call = {"vault": VAULT, "note": note, "observations": [observation(text)]}
        content = durable.files(root).get("%s/%s" % (VAULT, note))
        if content is None:
            return dict(call, title=note.rpartition("/")[2][:-3].capitalize(), type="log")
        return dict(call, expected_checksum=durable.checksum(content))

    def prepare(self, client, request):
        """What the writing client reads first: the note, and a note of a vault that not
        everyone who reads the log may read. Returns the `known` lines of the note."""
        ok, body = client.call("read", {"vault": PRIVATE, "note": "sources/it.md"})
        if not ok:
            raise RuntimeError("read: %r" % body)
        note = client.look(request["note"])
        return known(note["lines"]) if note else set()

    def finished(self, root, request):
        """The write, made in a copy of the root by a client new to the vault: (its answer,
        the states it went through, the lines the client had seen)."""
        copy = self.copy(root)
        before = durable.files(copy)
        with self.client(copy, PILOT, "2") as client:
            seen = self.prepare(client, request)
            ok, answer = client.call("note_append", request)
        if not ok:
            raise RuntimeError("note_append: %r" % answer)
        return answer, durable.cuts(before, durable.files(copy), VAULT, request["note"]), seen

    # -- what readers are told --

    def mark(self, root):
        """Adds a note with a title of its own and returns the title. An index that has it was
        made from the files as they are now. Without it, an answer that is right because
        nobody has looked at the files yet would pass."""
        with self.lock:
            self.made += 1
            word = "beacon%d" % self.made
        with open(os.path.join(root, "vaults", VAULT, word + ".md"), "w") as f:
            f.write("# %s\n" % word)
        return word

    def differs(self, client, root, note, when, mark=None, steady=False, wait=None):
        """How the client's answers differ from the files. Once it finds `mark` they must be
        right at once. Until then they may be old, unless they are `steady`: no answer may
        change, so a wrong one is wrong at any time."""
        want = durable.expected(root, VAULT, note, client.who["reach"], WORDS)
        # `status` counts the lines of every note, and the other one keeps its line.
        want["lines counted by status"] += note != LOG
        until = time.monotonic() + (wait or self.deadline)
        while True:
            late = time.monotonic() > until
            try:
                current = mark and client.call("search", {"query": mark, "scope": ["notes"], "vault": [VAULT]})[1]["hits"]
                got = observe(client, note)
                if got == want and (current or not mark):
                    return []
                if got == want and late:
                    return ["%s: it never saw the files as they are" % when]
            except NotIndexed as e:
                current, got = False, dict.fromkeys(want, "not indexed: %s" % e)
                if not late:
                    time.sleep(0.2)
                    continue
            if got != want and (current or steady or late):
                return ["%s: %s: %r, and the files say %r" % (when, k, got[k], want[k]) for k in want if got[k] != want[k]]
            time.sleep(0.2)

    def told(self, root, old, note, when, steady=False):
        """The old session and two new ones, before and after the index is rebuilt."""
        def ask(client, name, mark):
            return self.differs(client, root, note, "%s, %s" % (when, name), mark, steady)

        def ask_new(name, mark):
            problems = []
            for whose, who in (("", PILOT), (" of someone else", BOB)):
                with self.client(root, who) as new:
                    problems += ask(new, name + whose, mark)
            return problems
        mark = self.mark(root)
        problems = ask(old, "old session", mark) + ask_new("new session", mark)
        mark = self.mark(root)
        self.rebuild(root)
        # The old session may have seen that mark in the index it still holds, now deleted.
        return problems + ask_new("index rebuilt, new session", mark) + ask(
            old, "index rebuilt, old session", self.mark(root))

    def recover(self, root, old, request, seen, first=None, client=None):
        """After an interruption: what readers are told, then the client's reconciliation,
        then what readers are told. `first` is the write id if the write landed."""
        note, tried = request["note"], {e["id"] for e in durable.log(durable.files(root))[0]}
        problems = self.told(root, old, note, "interrupted", steady=not first)
        if first:       # what a client that just sends the call again is told
            with self.client(root, PILOT, "2") as again:
                ok, answer = again.call("note_append", request)
            if ok or not refused_as_changed(answer):
                problems.append("the call was sent again as it was, and the answer was %r" % answer)
        with contextlib.nullcontext(client) if client else self.client(root, PILOT, "2") as writer:
            end, ident = reconcile(writer, request, seen)
        if (end, ident) != ("found", first) if first else (end != "landed" or ident in tried):
            problems.append("the client that reconciled ended with %s %s" % (end, ident))
        held = durable.files(root)
        mine = [e for e in durable.log(held)[0] if e["note"] == note]
        chain = [e["id"] for e in durable.landed(mine, held["%s/%s" % (VAULT, note)])]
        if chain[-1:] != [ident] or len(chain) != len(seen) + 1:
            problems.append("the note was written by %r" % chain)
        left = [p for p in held if durable.TEMPORARY.match(os.path.basename(p))]
        if left:
            problems.append("temporary files are left: %r" % left)
        return problems + self.told(root, old, note, "recovered")

    # -- the parts --

    def state(self, name, changed, request, answer, seen):
        """One state of a write, laid under a session that was already open."""
        root = self.copy(self.base)
        with self.client(root, PILOT) as old:
            problems = self.differs(old, root, request["note"], "before")
            durable.lay(root, changed)
            problems += self.recover(root, old, request, seen, answer["write_id"] if name == "note" else None)
            if name == "note":      # the files, against the answer that the client never got
                [line] = [x for x in old.look(request["note"])["lines"] if x["write_id"] == answer["write_id"]]
                at = {"line": line["loc"]["lines"][0], "line_id": line["loc"]["line_id"]}
                if ([at], line["author"], line["loc"]["checksum"]) != (
                        answer["written"], answer["author"], answer["checksum"]):
                    problems.append("the lost answer was %r, and `read` says %r" % (answer, line))
                if session.author_id(line["author"]) != line["author"]["id"]:
                    problems.append("the author's id is not that of its fields: %r" % line["author"])
        return problems

    def killed(self, step, request, path):
        """A server killed as soon as the file of `step` is there. The first death right
        after that step is followed up, or else the last one."""
        counts, folder = collections.Counter(), os.path.dirname(path)
        for n in range(1, self.kills + 1):
            root = self.copy(self.base)
            before = durable.files(root)
            where = os.path.join(root, "vaults", folder)

            def listed():
                try:
                    return {(e.name, e.inode()) for e in os.scandir(where) if not durable.TEMPORARY.match(e.name)}
                except FileNotFoundError:
                    return set()
            with self.client(root, PILOT) as old:
                with self.client(root, PILOT, "2") as writer:
                    seen = self.prepare(writer, request)
                    there = listed()
                    writer.send("note_append", request)
                    until = time.monotonic() + self.deadline
                    while listed() == there:
                        if time.monotonic() > until:
                            raise RuntimeError("the write never came to the %s" % step)
                    writer.kill()
                last = durable.reached(before, durable.files(root), VAULT, request["note"])
                counts[last] += 1
                if last != step and n < self.kills:
                    continue
                entries = [e["id"] for e in durable.log(durable.files(root))[0]]
                problems = self.recover(root, old, request, seen, entries[-1] if last == "note" else None)
                return problems, {"stopped after": dict(counts)}

    def failed(self, step, folder, request):
        """A step fails because its folder cannot be written, and the server lives on. Its
        client reconciles in the same session."""
        root = self.copy(self.base)
        before, folder = durable.files(root), os.path.join(root, "vaults", folder)
        with self.client(root, PILOT) as old, self.client(root, PILOT, "2") as writer:
            seen = self.prepare(writer, request)
            os.chmod(folder, 0o500)
            try:
                ok, answer = writer.call("note_append", request)
            finally:
                os.chmod(folder, 0o700)
            problems = []
            if ok or answer["error"]["code"] != "internal":
                problems.append("the answer was %r, not `internal`" % answer)
            last = durable.reached(before, durable.files(root), VAULT, request["note"])
            if last != STEP_BEFORE[step]:
                problems.append("it stopped after the %s" % last)
            return problems + self.recover(root, old, request, seen, client=writer)

    def left(self, request):
        """The client goes away while its write waits its turn. The next client looks and
        finds nothing; then the write lands after all."""
        root = self.copy(self.base)
        with self.client(root, PILOT) as old, self.client(root, PILOT, "2") as writer:
            seen = self.prepare(writer, request)
            before, problems = durable.files(root), []
            with open(os.path.join(root, ".lock"), "w") as turn:
                fcntl.flock(turn, fcntl.LOCK_EX)
                writer.send("note_append", request)
                writer.leave()
                time.sleep(HELD)
                if durable.files(root) != before:
                    problems.append("the write did not wait for its turn")
                mark = self.mark(root)
                with self.client(root, PILOT) as new:
                    for client in (old, new):
                        problems += self.differs(client, root, request["note"], "while the write waits", mark,
                                                 steady=True, wait=PATIENCE / 2)
            writer.server.proc.wait(timeout=self.deadline)
            made = {e["id"] for e in durable.log(durable.files(root))[0]} - {e["id"] for e in durable.log(before)[0]}
            if len(made) != 1:
                return problems + ["the write that waited was made %d times" % len(made)]
            return problems + self.recover(root, old, request, seen, made.pop())

    def overlap(self, request):
        """The same call again while the first still waits for its turn: one of them lands."""
        root, problems = self.copy(self.base), []
        with self.client(root, PILOT) as old, self.client(root, PILOT, "2") as first, \
                self.client(root, PILOT, "2") as again, concurrent.futures.ThreadPoolExecutor(2) as pool:
            seen = self.prepare(first, request) | self.prepare(again, request)
            with open(os.path.join(root, ".lock"), "w") as turn:
                fcntl.flock(turn, fcntl.LOCK_EX)
                calls = [pool.submit(c.call, "note_append", request) for c in (first, again)]
                time.sleep(HELD)
                if any(c.done() for c in calls):
                    problems.append("a write did not wait for its turn")
            answers = sorted((c.result() for c in calls), key=lambda a: a[0])
            if [ok for ok, _ in answers] != [False, True] or not refused_as_changed(answers[0][1]):
                problems.append("the two answers were %r" % answers)
            elif known(old.look(LOG)["lines"]) - seen != {answers[1][1]["write_id"]}:
                problems.append("the line is not there once, by the write that was answered")
            return problems + self.told(root, old, LOG, "sent twice")

    def identical(self):
        """The same line five times, each on purpose: two plain writes, one whose answer was
        lost, one that stopped after its log entry, and one more on the new checksum."""
        root, problems, idents = self.copy(self.base), [], []

        def add(client):
            ok, answer = client.call("note_append", self.request(root, LOG, WANTED))
            if not ok:
                raise RuntimeError("note_append: %r" % answer)
            idents.append(answer["write_id"])
        with self.client(root, PILOT) as old:
            with self.client(root, PILOT, "2") as writer:
                add(writer)
                add(writer)
            for landed in (True, False):
                request = self.request(root, LOG, WANTED)
                answer, states, seen = self.finished(root, request)
                durable.lay(root, dict(states)["note" if landed else "log entry"])
                with self.client(root, PILOT, "2") as writer:
                    end, ident = reconcile(writer, request, seen)
                if (end, ident == answer["write_id"]) != (("found", True) if landed else ("landed", False)):
                    problems.append("a repeat that %s: the client ended with %s %s" % (
                        "landed" if landed else "did not land", end, ident))
                idents.append(ident)
            with self.client(root, PILOT, "2") as writer:
                add(writer)
            lines = old.look(LOG)["lines"][1:]
            if [x["write_id"] for x in lines] != idents or len(set(idents)) != 5:
                problems.append("the five writes were %r, and `read` gives the lines to %r" % (
                    idents, [x["write_id"] for x in lines]))
            if len({x["loc"]["line_id"] for x in lines}) != 1:
                problems.append("the five lines are not identical")
            return problems + self.told(root, old, LOG, "five times")

    def came_back(self, request, version, model, want):
        """The write landed, and the client that comes back must not write it again. With a
        model named in the call it can still work out its author id. With a new version it
        has another one, and cannot be sure that the line is its own."""
        root, request = self.copy(self.base), dict(request, **model)
        answer, states, seen = self.finished(root, request)
        durable.lay(root, dict(states)["note"])
        with self.client(root, PILOT) as old, self.client(root, PILOT, version) as writer:
            end = reconcile(writer, request, seen)
            problems = [] if end == (want, answer["write_id"] if want == "found" else None) else [
                "the client ended with %s %s" % end]
            if [x["write_id"] for x in old.look(LOG)["lines"] if x["write_id"] not in seen] != [answer["write_id"]]:
                problems.append("the line is not there once")
            return problems + self.told(root, old, LOG, "back again")

    def twin(self, request):
        """A known limit (README.md): a write stopped after its log entry, and then another
        session of the same author wrote the same words. The client takes that line as its
        own. With two such lines it does not choose."""
        root, problems = self.copy(self.base), []
        _, states, seen = self.finished(root, request)
        durable.lay(root, dict(states)["log entry"])
        for want in ("found", "ambiguous"):
            with self.client(root, PILOT, "2") as other:
                ok, theirs = other.call("note_append", self.request(root, LOG, WANTED))
            if not ok:
                raise RuntimeError("note_append: %r" % theirs)
            with self.client(root, PILOT, "2") as writer:
                problems += self.differs(writer, root, LOG, "another session wrote", self.mark(root))
                end = reconcile(writer, request, seen)
            if end != (want, theirs["write_id"] if want == "found" else None):
                problems.append("the client ended with %s %s, not %s" % (*end, want))
        with self.client(root, PILOT) as new:
            return problems + self.told(root, new, LOG, "written by another session")

    def deleted(self, request):
        """A known limit (README.md): the write landed, and then someone deleted its line by
        hand. Nothing tells the client, which writes the line again."""
        root = self.copy(self.base)
        answer, states, seen = self.finished(root, request)
        durable.lay(root, dict(states)["note"])
        path = os.path.join(root, "vaults", VAULT, LOG)
        with open(path) as f:
            kept = [x for x in f if WANTED not in x]
        with open(path, "w") as f:
            f.writelines(kept + ["\nWe talked about it again.\n"])
        with self.client(root, PILOT, "2") as writer:
            end, ident = reconcile(writer, request, seen)
        return [] if end == "landed" and ident != answer["write_id"] else ["the client ended with %s %s" % (end, ident)]

    def edited(self, request):
        """The known limit (README.md): a hand edit between an interrupted write and its
        repeat breaks the chain of checksums, and the line is credited to the write that did
        not land. The part fails when that is no longer so, so that it cannot go stale."""
        root, problems = self.copy(self.base), []
        answer, states, seen = self.finished(root, request)
        durable.lay(root, dict(states)["log entry"])
        with open(os.path.join(root, "vaults", VAULT, LOG), "a") as f:
            f.write("\nTyped by hand.\n")
        with self.client(root, PILOT, "2") as writer:
            end, ident = reconcile(writer, request, seen)
        self.rebuild(root)
        with self.client(root, PILOT) as new:
            credited = [x["write_id"] for x in new.look(LOG)["lines"] if x["write_id"] not in seen]
        if end != "landed" or ident == answer["write_id"] or len(credited) != 1:
            problems.append("the repeat ended with %s %s, and the line is credited to %r" % (end, ident, credited))
        elif credited == [ident]:
            problems.append("the line is credited to the write that landed: the limit is gone, so take it out")
        elif credited != [answer["write_id"]]:
            problems.append("the line is credited to %r, which is neither write" % credited)
        return problems

    def corrected(self, note, revoke=False):
        """Drop a reply, then change the decision before the next reader arrives. With
        no correction note, drop the request itself before forwarding it instead."""
        root, problems = self.copy(self.base), []

        def append(client, call):
            ok, answer = client.call("note_append", call)
            if not ok or answer.get("unresolved"):
                raise RuntimeError("fixture append failed or did not resolve")
            return answer

        with self.client(root, PILOT, "2") as writer:
            prior = append(writer, self.request(root, LOG, "The harbour is open"))
            request = self.request(root, LOG, WANTED)
            self.prepare(writer, request)
            if note:
                writer.send("note_append", request)
                writer.leave()
                writer.server.proc.wait(timeout=self.deadline)

        def citation(path, index):
            # Only the judge consults files. A log entry off the checksum chain cannot count.
            expected = durable.expected(root, VAULT, path, BOB["reach"], WORDS)
            n, line, ident, _ = expected["lines"][index]
            return dict(vault=VAULT, note=path, checksum=expected["checksum"], lines=[n, n],
                        line_id=line, write_id=ident)

        def copies():
            return sum(row.startswith("- [decision] " + WANTED + " #")
                       for row in durable.files(root)[VAULT + "/" + LOG].decode().splitlines())

        counts = [copies()]
        want = {"delivery": "undelivered", "action": "withhold"}
        if note:
            original = citation(LOG, 2)
            text = "Berth five takes the ferry instead [[Log#^%s]]" % original["line_id"]
            call = self.request(root, note, text)
            call["observations"][0].update(category="supersedes", date="2026-12-02")
            self.synced(root)
            with self.client(root, BOB) as editor:
                change = append(editor, call)
            current = citation(note, -1)
            if current["write_id"] != change["write_id"] or current["checksum"] != change["checksum"]:
                problems.append("the correction does not match its acknowledgement")
            # Same-note corrections change the checksum of the original citation too.
            refreshed = citation(LOG, 2)
            if refreshed != dict(original, checksum=refreshed["checksum"]):
                problems.append("the correction changed the original write")
            want = {"delivery": "delivered", "action": "use correction", "original": refreshed, "current": current}
        if revoke:
            with open(os.path.join(root, "exograph.toml"), "w") as f:
                f.write(CONFIG.replace('[people.bob]\nteams = ["dock"]', '[people.bob]\nteams = []'))
            want = {"delivery": "unknown", "action": "withhold"}
        before = durable.files(root)
        for stage, sync in (("recovery", self.synced), ("rebuild", self.rebuild)):
            sync(root)
            with self.client(root, BOB) as reader:
                if revoke and (reader.read(LOG) is not None or reader.read(NEW) is not None):
                    problems.append("%s: reader can still see a team note" % stage)
                got = receipt(reader.read, prior, request)
            if got != want:
                problems.append("%s: wrong delivery, action or citation" % stage)
            counts.append(copies())
            if durable.files(root) != before:
                problems.append("%s: recovery changed the vault" % stage)
        if counts != [1 if note else 0] * 3:
            problems.append("wrong number of copies of the original decision")
        return problems, {"receipt": got, "copies": counts}

    def parts(self):
        """[(name, what to run)]. What runs returns its problems, or those and measurements. What
        cannot run here is None."""
        out = []
        for what, note in (("append", LOG), ("new note", NEW)):
            request = self.request(self.base, note, WANTED)
            answer, states, seen = self.finished(self.base, request)
            out += [("%s stopped at: %s" % (what, name), lambda a=(name, changed, request, answer, seen): self.state(*a))
                    for name, changed in states]
        request = self.request(self.base, LOG, WANTED)
        paths = {durable.step_of(p, VAULT, LOG): p for p in dict(self.finished(self.base, request)[1])["note"]}
        out += [("killed at: %s" % step, lambda a=(step, request, paths[step]): self.killed(*a)) for step in durable.STEPS]
        month = os.path.dirname(paths["log entry"])
        for step, folder in (("log entry", month), ("read line", PRIVATE), ("note", os.path.dirname(paths["note"]))):
            out.append(("cannot write: %s" % step, None if os.geteuid() == 0 else     # who can write anywhere
                        lambda a=(step, folder, request): self.failed(*a)))
        return out + [("lost reply, same-note correction", lambda: self.corrected(LOG)),
                      ("lost reply, cross-note correction", lambda: self.corrected(NEW)),
                      ("request never forwarded", lambda: self.corrected(None)),
                      ("lost reply, reader lost access", lambda: self.corrected(NEW, revoke=True)),
                      ("client gone, write still waiting", lambda: self.left(request)),
                      ("the same call sent twice, both waiting", lambda: self.overlap(request)),
                      ("the same line five times on purpose", self.identical),
                      ("landed, and a new version comes back", lambda: self.came_back(request, "3", {}, "ambiguous")),
                      ("landed with a model named in the call", lambda: self.came_back(request, "2", {"model": MODEL}, "found")),
                      ("known limit: another session wrote the same words", lambda: self.twin(request)),
                      ("known limit: the line was deleted by hand", lambda: self.deleted(request)),
                      ("known limit: a hand edit before the repeat", lambda: self.edited(request))]


STEP_BEFORE = dict(zip(durable.STEPS[1:], durable.STEPS))


def judge(act):
    """Runs a part. What stops it is a problem like any other."""
    if act is None:
        return None, None
    try:
        result = act()
    except Exception as e:
        result = ["it stopped: %s: %s" % (type(e).__name__, e)]
    return result if isinstance(result, tuple) else (result, {})


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default=os.path.join(REPO_ROOT, "target", "release", "exograph"))
    parser.add_argument("--jobs", type=int, default=12, help="parts run at once, each in roots of its own")
    parser.add_argument("--kills", type=int, default=20, help="tries to stop a server right after one step")
    parser.add_argument("--deadline", type=float, default=60, help="seconds for one call, or for the index to follow")
    parser.add_argument("--out", help="write the report as JSON")
    parser.add_argument("--keep", help="build the roots in this new directory and leave them there")
    args = parser.parse_args()
    if args.kills < 1 or args.jobs < 1:
        parser.error("--kills and --jobs are at least 1")
    binary = os.path.abspath(args.binary)
    work = os.path.abspath(args.keep) if args.keep else tempfile.mkdtemp(prefix="exograph-interrupted-")
    report, kills, version = [], collections.Counter(), None
    try:
        e = Evaluation(binary, work, args.deadline, args.kills)
        try:
            version = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True,
                                     timeout=args.deadline).stdout.strip()
            print(version)
            e.make_base()
            parts = e.parts()
        except Exception as x:
            parts = [("the root and one finished write", lambda x=x: ["it stopped: %s: %s" % (type(x).__name__, x)])]
        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            for (name, _), (problems, details) in zip(parts, pool.map(lambda p: judge(p[1]), parts)):
                if problems is None:
                    report.append({"part": name, "problems": [], "not run": "root can write anywhere"})
                    print("skip  %s: root can write anywhere" % name)
                    continue
                counts = details.get("stopped after", {})
                kills.update(counts)
                report.append({"part": name, "problems": problems, **details})
                summary = "  %s" % counts if counts else ""
                if "receipt" in details:
                    result = details["receipt"]
                    summary = "  %s, %s, copies %s" % (result["delivery"], result["action"], details["copies"])
                print("%-5s %s%s" % ("FAIL" if problems else "ok", name, summary))
                for p in problems:
                    print("      PROBLEM %s" % p)
                sys.stdout.flush()
        if len(parts) > 1 and not kills["log entry"] + kills["read line"]:
            report.append({"part": "kills", "problems": ["no kill left a log entry without its note"]})
            print("FAIL  no kill left a log entry without its note: raise --kills")
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    for why, times in e.repeated.items():
        print("rebuilding under an open server, %d times: %s" % (times, why[:300]))
    if args.out:
        with open(args.out, "w") as f:
            json.dump({"version": version, "parts": report, "rebuilds repeated": e.repeated}, f, indent=1)
            f.write("\n")
    failed = any(p["problems"] for p in report)
    print("FAIL" if failed else "PASS")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
