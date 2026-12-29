#!/usr/bin/env python3
"""Several workers hand their findings to one hosted Exograph at once, and answers get lost.

    python3 eval/hosted_writers/run.py [--binary rattle/rust/target/release/exograph]
                                       [--only TEXT] [--jobs 6] [--out report.json] [--keep DIR]

Python 3.9 or later, git, and the standard library. No model, no account, and no network but
this machine's loopback. Every root is temporary and every name in it is invented.

Each part has a root and a real `exograph serve --http` of its own, and a credential and an MCP
session for every worker. After a part the server is stopped, the files and the vault's Git
history are judged (`judge.py`), and a new server must read back the same lines. The parts run
side by side; then the latency is measured, alone. Exits 1 when anything does not hold.
"""

import argparse
import concurrent.futures
import contextlib
import dataclasses
import datetime
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import client  # noqa: E402
import dispute  # noqa: E402
import judge  # noqa: E402
import ledger  # noqa: E402
from client import Delivery, Handoff, Policy  # noqa: E402
from judge import durable  # noqa: E402
from mcp_http import Endpoint, Failure  # noqa: E402
from relay import FAULTS, Relay  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
BINARY = os.path.join(REPO_ROOT, "rattle", "rust", "target", "release", "exograph")
VAULT = "team/floor"
STATIONS = ["cutting", "drilling", "welding", "painting", "assembly", "inspection", "packing"]
OWNER = "person:alice"
SHARED = "handoffs/line-1.md"
HARNESS = "hosted-smoke-worker 1"       # the name mcp_http.py gives for a client labelled so
SERVING = re.compile(r"over HTTP at http://127\.0\.0\.1:(\d+)/mcp\n")
START, STOP = 30, 60        # seconds; a stopping server waits up to 35 for its calls (7.4)
HELD = 0.7                  # seconds that writes are made to wait together
QUIET = 4                   # seconds after which the server trusts the times of the files again
SLACK = 2.0                 # seconds a delivery may end after its time, on a busy machine
QUICK = Policy(total=60, call=5, pause=0.05)    # nothing here waits 30 seconds for its turn


class Host:
    """A root, its credentials and the server on it."""

    def __init__(self, binary, folder, agents=STATIONS, commit_seconds=1):
        self.binary, self.folder, self.root = binary, folder, os.path.join(folder, "root")
        self.directory = os.path.join(self.root, "vaults", *VAULT.split("/"))
        self.agents, self.process, self.relays, self.days = list(agents), None, [], set()
        self.sessions = []      # every one that was opened, with its calls
        self.left = []          # the files as each server that was killed left them
        self.heads = []         # (vault, last commit), as each server that ended left them
        # A HOME of its own, so that nobody's git configuration takes part.
        self.env = {"HOME": folder, "LANG": "C.UTF-8", "TZ": "UTC", "PATH": os.environ.get("PATH", os.defpath)}
        os.mkdir(self.root, 0o700)
        self.configure(commit_seconds)
        self.tokens = {}
        for name in self.agents:
            issued = self.command("credential", "issue", "--root", self.root, "--as", "agent:" + name,
                                  "--for", OWNER, "--expires", "1h")
            self.tokens[name] = issued["token"]
        listed = self.command("credential", "list", "--root", self.root)
        rows = listed if isinstance(listed, list) else listed["credentials"]
        self.refs = {row["id"]: row["ref"] for row in rows}

    def configure(self, commit_seconds):
        with open(os.path.join(self.root, "exograph.toml"), "w") as f:
            f.write('schema = 2\norganisation = "example"\n\n[hosted]\ncommit_seconds = %d\n' % commit_seconds)
            f.write('\n[people.alice]\nteams = ["floor"]\n\n[people.bob]\nteams = ["floor"]\n')
            f.writelines('\n[agents.%s]\nkind = "ai"\nowner = "%s"\n' % (name, OWNER) for name in self.agents)

    def command(self, *args):
        done = subprocess.run([self.binary, *args], env=self.env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=START)
        if done.returncode:
            raise RuntimeError("exograph %s: %s" % (" ".join(args[:2]), done.stderr.strip()))
        return json.loads(done.stdout)

    def ref(self, name):
        return self.refs[self.tokens[name].split("_")[1]]

    def start(self):
        self.days.add(today())
        log = os.path.join(self.folder, "server.log")
        with open(log, "wb") as out:
            self.process = subprocess.Popen([self.binary, "serve", "--root", self.root, "--http", "127.0.0.1:0"],
                                            env=self.env, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                            start_new_session=True)
        self.port = int(said(log, SERVING, self.process).group(1))
        for relay in self.relays:
            relay.upstream = ("127.0.0.1", self.port)

    def stop(self):
        """Stops it as an operator does: it finishes its writes and commits once more."""
        self.process.send_signal(signal.SIGTERM)
        code = self.process.wait(STOP)
        self.days.add(today())
        self.heads += judge.heads(self.root)
        if code:
            raise RuntimeError("the server stopped with status %d" % code)

    def kill(self):
        self.process.kill()
        self.process.wait()
        self.left.append(whole_files(self.root))
        self.heads += judge.heads(self.root)

    def kept(self):
        """No restart took a commit away that an earlier server had made."""
        return [p for vault, old in dict.fromkeys(self.heads) for p in judge.check_kept(self.root, vault, old)]

    def relay(self):
        """A relay in front of this server, for one worker."""
        self.relays.append(Relay(("127.0.0.1", self.port)))
        return self.relays[-1]

    def close(self):
        for relay in self.relays:
            relay.close()
        if self.process and self.process.poll() is None:
            self.kill()

    # -- workers --

    def connect(self, name, policy=QUICK, relay=None):
        """What `Delivery` opens its sessions with, for this worker."""
        def opened(until):
            port = relay.port if relay else self.port
            one = ledger.Recorded("worker", Endpoint("127.0.0.1", port, "/mcp", None), self.tokens[name], policy.call)
            one.until, one.by, one.ref = until, author(name), self.ref(name)
            one.initialize()
            self.sessions.append(one)
            return one
        return opened

    def session(self, name, seconds=30):
        return self.connect(name, Policy(call=seconds))(None)

    def acting_alone(self, token):
        loopback = socket.inet_ntoa(socket.INADDR_LOOPBACK.to_bytes(4, "big"))
        reader = client.Session("worker", Endpoint(loopback, self.port, "/mcp", None), token, 30)
        reader.initialize()
        return reader

    @contextlib.contextmanager
    def held(self):
        """Holds the root's write lock, as a long write of another process would. Writes wait."""
        with open(os.path.join(self.root, ".lock"), "a") as turn:
            fcntl.flock(turn, fcntl.LOCK_EX)
            yield

    def content(self, note):
        try:
            with open(os.path.join(self.directory, note), "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def lines(self, handoff):
        """How often the marker stands in the note, on disk, now."""
        return (self.content(handoff.note) or b"").decode().count(handoff.attempt)


def said(log, pattern, process):
    """Waits until a server has written this to its log."""
    end = time.monotonic() + START
    while time.monotonic() < end and process.poll() is None:
        with open(log, errors="replace") as f:
            found = pattern.search(f.read())
        if found:
            return found
        time.sleep(0.01)
    raise RuntimeError("the server did not start")


def today():
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def author(name):
    return judge.author((OWNER, "agent:" + name), {"agent:" + name: OWNER}, HARNESS)


def handoff(name, note, what="finding"):
    """A finding of a worker. The marker is made of what it is, so that it is the same over a retry."""
    title = os.path.basename(note)[:-3].replace("-", " ").capitalize()
    attempt = "attempt:" + hashlib.sha256(("%s/%s/%s" % (name, note, what)).encode()).hexdigest()[:16]
    return Handoff(VAULT, note, title, (OWNER, "agent:" + name),
                   "%s reports a %s for %s" % (name.capitalize(), what, title), attempt)


class Part:
    """One part: its host, what should be in the notes at the end, and what went wrong."""

    def __init__(self, binary, work, name, **options):
        self.folder = tempfile.mkdtemp(dir=work, prefix="part-")
        self.host = Host(binary, self.folder, **options)
        self.name, self.expected, self.problems, self.facts = name, [], [], {}
        self.vaults = [VAULT]       # whose history is judged
        self.given = []             # files the evaluation put in the vault itself
        self.fragments = set()      # lines of the log that the evaluation cut short itself
        self.undone = set()         # ids of answered writes that it took apart again
        self.authors = [author(name) for name in self.host.agents]

    def check(self, what, got, wanted):
        if got != wanted:
            self.problems.append("%s: got %r, expected %r" % (what, got, wanted))
        return got == wanted

    def expect(self, item, times=1):
        name = item.chain[-1].partition(":")[2]
        self.expected.append((item, author(name), self.host.ref(name), times))
        return item

    def delivery(self, item, policy=QUICK, relay=None, meet=lambda: None, stay=False):
        name = item.chain[-1].partition(":")[2]
        return Delivery(self.host.connect(name, policy, relay), item, policy, meet, stay)

    def deliver(self, *args, **options):
        return self.delivery(*args, **options).run()

    def under_way(self, relays, seconds=30):
        """Waits until each relay has sent its worker's first write on to the server, and then a
        little for the server to take them up, which nobody here can see."""
        until = time.monotonic() + seconds
        passed = [r.forwarded.wait(max(0, until - time.monotonic())) for r in relays]
        self.check("first writes that were passed on to the server", sum(passed), len(relays))
        time.sleep(HELD)

    def together(self, items, policy=QUICK, through=lambda connect: connect):
        """Delivers all at once: all read the notes, then all send their first write while the
        root's write lock is held, so that all are under way before the first can land. `through`
        may change how the workers connect."""
        barrier, relays = threading.Barrier(len(items) + 1), [self.host.relay() for _ in items]
        with concurrent.futures.ThreadPoolExecutor(len(items)) as pool:
            try:
                with self.host.held():
                    all_of_them = [self.delivery(x, policy, r, lambda: barrier.wait(30)) for x, r in zip(items, relays)]
                    for d in all_of_them:
                        d.connect = through(d.connect)
                    jobs = [pool.submit(d.run) for d in all_of_them]
                    barrier.wait(30)
                    self.under_way(relays)
                    released = time.monotonic()
            except BaseException:
                barrier.abort()
                raise
            outcomes = [job.result() for job in jobs]
        firsts = [o.tries[0] for o in outcomes]
        self.check("first writes under way together", sum(t["sent"] < released < t["answered"] for t in firsts), len(items))
        return outcomes

    def begin_note(self, note=SHARED):
        """The note that a race starts from, as its first worker leaves it."""
        first = self.expect(handoff(self.host.agents[0], note, "start"))
        self.check("the note was begun", self.deliver(first).state, "written")

    def landed(self, note):
        """The log entries that landed in a note, first to last, from the files as they are now."""
        held = durable.files(self.host.root)
        entries, _ = durable.log(held)
        return durable.landed([e for e in entries if e["note"] == note], held.get("%s/%s" % (VAULT, note)))

    def versions(self, note):
        return [e["after"] for e in self.landed(note)]

    def version(self, note=SHARED):
        content = self.host.content(note)
        return content and durable.checksum(content)

    def write_ids(self, items, outcomes):
        """What each worker was told of its write, against the note as the files have it."""
        for item, outcome in zip(items, outcomes):
            mine = [e["id"] for e in self.landed(item.note) if item.attempt in e["lines"][0]]
            if outcome.state in ("written", "found"):
                self.check("%s: the write it names" % item.attempt, [outcome.write_id], mine)

    def finish(self):
        """Stops the server, judges the files and the history, and reads all back after a restart."""
        root = self.host.root
        self.host.stop()
        self.judge("after the server stopped")
        files = durable.files(root)
        self.host.start()
        reader = self.host.session(self.host.agents[-1])
        for vault, note in sorted({(item.vault, item.note) for item, _, _, _ in self.expected}):
            ok, body = reader.call("read", {"vault": vault, "note": note, "verbosity": "detailed"})
            if not ok:
                self.check("read %s" % note, body["error"]["code"], "not_found")
                body = None
            self.problems += ["after a restart: " + p for p in judge.check_read(root, vault, note, body)
                              + judge.check_authors(note, body, self.expected)]
        self.host.stop()
        self.judge("after a restart")
        self.check("the files are the same after a restart", durable.files(root) == files, True)

    def judge(self, when):
        root, host = self.host.root, self.host
        held = durable.files(root)
        ledger.learn(host.sessions, host.relays)
        found = [p for v in self.vaults for p in judge.check_files(root, v, self.expected, host.days)]
        found += self.histories() + host.kept() + ledger.check_calls(held, host.sessions, self.undone)
        for left in host.left:      # by a server that was killed: a note may have grown since, and nothing else
            found += ["%s is not as a killed server left it" % p for p, c in left.items()
                      if not (held.get(p, b"") == c or "/.exograph/" not in p and held.get(p, b"").startswith(c))]
        self.problems += ["%s: %s" % (when, p) for p in found]

    def histories(self):
        return [p for v in self.vaults
                for p in judge.check_history(self.host.root, v, self.authors, self.given, self.fragments)]


# ---- the parts: workers that finish together ----

def one_note(part, creating):
    """All on one checksum, or all creating the note: one is first, and the others look again."""
    if not creating:
        part.begin_note()
    common = part.version()
    items = [part.expect(handoff(name, SHARED)) for name in part.host.agents]
    outcomes = part.together(items, dataclasses.replace(QUICK, writes=len(items)))
    firsts = [o.tries[0] for o in outcomes]
    part.check("the version they all wrote on", {t["expected"] for t in firsts}, {common})
    part.check("the first writes", sorted(t["outcome"] for t in firsts), ["stale"] * (len(items) - 1) + ["written"])
    codes = {t["why"] for t in firsts if t["outcome"] == "stale"}
    part.check("what the others were told", codes, {"invalid_argument" if creating else "stale_checksum"})
    versions = part.versions(SHARED)[0 if creating else 1:]     # what the race made of the note
    [won] = [t["answer"]["checksum"] for t in firsts if t["outcome"] == "written"]
    part.check("the version the first one left", won, versions[0])
    if not creating:
        # One that was told late can meet a version of the second round already.
        told = {t["answer"]["error"]["checksum"] for t in firsts if t["outcome"] == "stale"}
        part.check("checksums the others were given that the note never had", told - set(versions), set())
    part.check("how they ended", {o.state for o in outcomes}, {"written"})
    part.write_ids(items, outcomes)
    part.facts["writes sent"] = sum(len(o.tries) for o in outcomes)


def ordered_creates(part, items):
    """Both creates reach their relays before either can land. Choose which gets through
    first, so the two runs actually reverse the order, whatever the thread scheduler does."""
    first, second = part.host.relay(), part.host.relay()
    first.wait_for = second.received
    second.wait_for = threading.Event()
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        later = pool.submit(part.deliver, items[1], Policy(), second)
        # If the other delivery ends before it can send a write, unblock the first
        # relay too. The missing attempt still fails the race below.
        later.add_done_callback(lambda _: first.wait_for.set())
        try:
            earlier = part.deliver(items[0], Policy(), first)
        finally:
            second.wait_for.set()
        outcomes = [earlier, later.result()]
    part.check("both creates in flight", all(o.tries for o in outcomes) and
               max(o.tries[0]["sent"] for o in outcomes) < min(o.tries[0]["answered"] for o in outcomes), True)
    return outcomes


def disagreement(part, ordered=False):
    """What happens to a contested lot? Inspection has no writer session or write answers."""
    host = part.host
    token = host.command("credential", "issue", "--root", host.root, "--as", "agent:inspection",
                         "--expires", "1h")["token"]

    def narrow(phase, baseline=None):
        # The reader acting for itself, without Alice's team membership.
        trace = part.facts[phase + " narrow"] = {}
        reader = host.acting_alone(token)
        replies = dispute.narrow(reader, VAULT, SHARED, trace, baseline)
        reader.close()
        if "boundary" in trace:
            part.problems.append(phase + ": narrow reader saw a different reply")
        return replies

    def observe(phase, want):
        trace = part.facts[phase] = {}
        reader = host.session("inspection")
        search, read = dispute.replies(reader, VAULT, SHARED, trace)
        reader.close()
        host.days.add(today())
        problems = dispute.assess(search, read, trace, part.expected, host.days, want)
        part.problems.extend(phase + ": " + problem for problem in problems)
        narrow(phase, absent)

    def decision(name, date, target):
        pointer = "[[%s#^%s]]" % (items[0].title, target.tries[-1]["answer"]["written"][0]["line_id"])
        item = dataclasses.replace(handoff("assembly", SHARED, name), category="supersedes", date=date,
                                   text=dispute.CLAIMS[name] + " " + pointer)
        outcome = part.deliver(part.expect(item))
        part.check(name, outcome.state, "written")
        return item, outcome

    absent = narrow("absent")
    choices = {"welding": "release", "packing": "hold"}
    items = [part.expect(dataclasses.replace(handoff(name, SHARED), text=dispute.CLAIMS[choices[name]]))
             for name in host.agents[:2]]
    outcomes = ordered_creates(part, items) if ordered else part.together(items)
    attempts = [[t["outcome"] for t in o.tries] for o in outcomes]
    part.facts["writes"] = attempts
    order = [["written"], ["stale", "written"]]
    if not ordered and attempts == order[::-1]:
        part.expected.reverse()
    elif not part.check("write order", attempts, order):
        return
    observe("before", "disputed")
    adoption, adopted = decision("adoption", "2026-12-02", outcomes[host.agents.index("packing")])
    observe("after", "release")
    decision("withdrawal", "2026-12-03", adopted)
    observe("withdrawn", "disputed")

    # Replay both the original request and a queue redelivery of the same attempt.
    writer = host.session("assembly")
    ok, reply = writer.call("note_append", adoption.call(adopted.tries[-1]["expected"]))
    writer.close()
    error = reply.get("error", {})
    stale = not ok and error.get("code") == "stale_checksum" and error.get("checksum") == part.version()
    again = part.deliver(adoption)
    found = again.state == "found" and again.write_id == adopted.write_id and not again.tries
    part.facts["duplicate"] = {"stale": stale, "found original without writing": found}
    part.check("delayed adoption refused on old checksum", stale, True)
    part.check("redelivery found the original adoption without writing", found, True)
    observe("replayed", "disputed")

    decision("replacement", "2026-12-04", outcomes[host.agents.index("welding")])
    observe("replaced", "hold")


def ordered_disagreement(part):
    disagreement(part, ordered=True)


def own_notes(part):
    """A note for each: nobody is in the way, so every first write lands."""
    items = [part.expect(handoff(name, "handoffs/%s.md" % name)) for name in part.host.agents]
    outcomes = part.together(items)
    part.check("the writes", [[t["outcome"] for t in o.tries] for o in outcomes], [["written"]] * len(items))
    part.write_ids(items, outcomes)


def two_writes_each(part, in_turn=False):
    """A worker that may write only twice can end without its line. It must then know that. How
    many do is up to the order in which they come back: `in_turn`, none has to."""
    part.begin_note()
    items = [handoff(name, SHARED) for name in part.host.agents]
    turn = threading.Lock()
    outcomes = part.together(items, dataclasses.replace(QUICK, writes=2),
                             (lambda connect: taking_turns(connect, turn)) if in_turn else lambda connect: connect)
    for item, outcome in zip(items, outcomes):
        part.expect(item, 1 if outcome.state == "written" else 0)
    if in_turn:
        part.check("how they ended, one after the other", [o.state for o in outcomes], ["written"] * len(items))
    two_each(part, outcomes)
    part.write_ids(items, outcomes)
    part.facts["not written"] = sum(o.state == "not written" for o in outcomes)


def taking_turns(connect, turn):
    """Sessions that look again after a write, and write again, one worker after the other."""
    def opened(until):
        one, wrote, mine = connect(until), [], []
        call = one.call

        def in_turn(tool, arguments):
            if tool == "read" and wrote and not mine:
                mine.append(turn.acquire(timeout=30))
            over = True
            try:
                answer = call(tool, arguments)
                over = tool == "note_append"
                return answer
            finally:
                if tool == "note_append":
                    wrote.append(1)
                if over and mine and mine.pop():
                    turn.release()
        one.call = in_turn
        return one
    return opened


def two_each(part, outcomes):
    """What holds in every order: one of the first writes lands, then at least one more."""
    part.check("ends that are neither", {o.state for o in outcomes} - {"written", "not written"}, set())
    part.check("first writes that landed", sum(o.tries[0]["outcome"] == "written" for o in outcomes), 1)
    part.check("a second one landed too", sum(o.state == "written" for o in outcomes) >= 2, True)


def delivered_twice(part):
    """The same attempt from two sessions at once, as a queue that delivers again does."""
    part.begin_note()
    item = part.expect(handoff("welding", SHARED))
    outcomes = part.together([item, item])
    part.check("how they ended", sorted(o.state for o in outcomes), ["found", "written"])
    part.write_ids([item, item], outcomes)


# ---- the parts: answers that are lost ----

def changed(part, what, body, creating):
    """The answer to a call whose note has moved on, while nobody writes."""
    error = body.get("error", {})
    if creating:
        part.check(what, (error.get("code"), error.get("field")), ("invalid_argument", "title"))
    else:
        part.check(what, (error.get("code"), error.get("checksum")), ("stale_checksum", part.version()))


def fault(part, name, creating):
    """One fault on the way of one write. The line is there once, and the client knows."""
    if not creating:
        part.begin_note()
    lands = FAULTS[name][0]
    late, silent = name == "request held back", "held back" in name
    item, relay = part.expect(handoff("welding", SHARED)), part.host.relay()
    relay.arm(name)
    # It stays in its session, so that nothing but the checksum is in the way of a late request.
    outcome = part.deliver(item, dataclasses.replace(QUICK, call=1.5) if silent else QUICK, relay, stay=True)
    first = outcome.tries[0]
    part.check("the first write, to the client", first["outcome"], "uncertain")
    # What it sees depends on the way the answer was lost, and not on whether the line landed.
    part.check("what the client saw", first["why"], "http_504" if "504" in name else "timeout" if silent else "connection_lost")
    part.facts["the client saw"] = first["why"]
    part.check("the armed fault struck", relay.armed, None)
    if late:        # it goes on only now, after the client has written again
        part.check("lines before the late request", part.host.lines(item), 1)
        relay.release.set()
        part.check("the late request was answered", relay.done.wait(10), True)
        changed(part, "the late request", ledger.told(relay.answer)[1], creating)
    part.check("how it ended", outcome.state, "found" if lands and not late else "written")
    part.check("writes sent", len(outcome.tries), 1 if lands and not late else 2)
    part.write_ids([item], [outcome])
    # The note has moved on, so the very same call can never land a second time.
    ok, body = part.host.session("welding").call("note_append", item.call(first["expected"]))
    changed(part, "the same call once more", body, creating)


def reads_lost(part):
    """The answer to the write is lost, and then those to the first three reads. Silence is not
    `not there`: the worker reads on, and does not write again."""
    part.begin_note()
    item, relay = part.expect(handoff("welding", SHARED)), part.host.relay()
    relay.arm("answer held back", then=3)
    outcome = part.deliver(item, dataclasses.replace(QUICK, call=1.5), relay)
    part.check("how it ended", (outcome.state, len(outcome.tries)), ("found", 1))
    part.check("its reads without an answer", outcome.lost_reads[:3], ["read: timeout"] * 3)
    part.write_ids([item], [outcome])


def no_memory(part):
    """The control. The server does not know attempts: on a fresh checksum it takes the same
    marker again, and in another note too. This client gets that checksum from the stale answer
    and never looks. The checks must see the line twice."""
    part.begin_note()
    item, relay = handoff("welding", SHARED), part.host.relay()
    version = judge.durable.checksum(part.host.content(SHARED))
    blind = part.host.connect("welding", relay=relay)(None)
    relay.arm("answer lost")
    try:
        blind.call("note_append", item.call(version))
        part.problems.append("the answer was not lost")
    except Failure:
        pass
    ok, stale = blind.call("note_append", item.call(version))
    part.check("the same call again", stale.get("error", {}).get("code"), "stale_checksum")
    part.check("the checksum it is told", stale["error"]["checksum"], part.version())
    ok, _ = blind.call("note_append", item.call(stale["error"]["checksum"]))
    part.check("the same marker on the checksum of the stale answer lands", ok, True)
    other = part.expect(dataclasses.replace(item, note="handoffs/line-2.md", title="Line 2"))
    ok, _ = blind.call("note_append", other.call(None))
    part.check("the same marker in another note lands", ok, True)
    once = part.expected + [(item, author("welding"), part.host.ref("welding"), 1)]
    found = judge.check_files(part.host.root, VAULT, once, part.host.days | {today()})
    part.check("the problems the checks see", [p.split(": ", 1)[1] for p in found], ["its line landed 2 times, not 1"])
    part.expect(item, 2)
    part.check("a client that looks now", part.deliver(item).state, "conflict")


def slow_turn(part):
    """A write that waits longer for its turn than the client waits for it. Another session sees
    nothing yet and cannot know. A read in the same session is answered after the write."""
    part.begin_note()
    item = part.expect(handoff("welding", SHARED))
    impatient = Policy(total=4, call=1.5, pause=0.05)
    with part.host.held():
        outcome = part.deliver(item, impatient)
        part.check("the client that gives up", outcome.state, "unknown")
        reader = part.host.session("packing")
        _, body = reader.call("read", {"vault": VAULT, "note": SHARED, "verbosity": "detailed"})
        part.check("another session while it waits", client.locate(body, item), None)
    until = time.monotonic() + 10
    while not part.host.lines(item) and time.monotonic() < until:
        time.sleep(0.02)
    part.check("lines after the client gave up", part.host.lines(item), 1)
    # The same again, with a client that stays: its read waits behind its write.
    second = part.expect(handoff("welding", SHARED, "second finding"))
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        with part.host.held():
            relay = part.host.relay()
            job = pool.submit(part.deliver, second, Policy(total=60, call=1.5, pause=0.05), relay)
            part.under_way([relay])
            time.sleep(1.5)     # until it no longer waits for the answer
        outcome = job.result()
    part.check("the client that stays", (outcome.state, len(outcome.tries)), ("found", 1))
    part.write_ids([second], [outcome])
    part.check("the first one, delivered again", part.deliver(item).state, "found")


def turn_never_comes(part):
    """The write lock stays taken for longer than the server waits. It answers `internal` after 30
    seconds, and that is not the end: the note decides."""
    part.begin_note()
    item = part.expect(handoff("welding", SHARED))
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        with part.host.held():
            relay = part.host.relay()
            waits = part.delivery(item, Policy(), relay)
            job = pool.submit(waits.run)
            part.under_way([relay])
            until = time.monotonic() + 45       # the client itself waits 40
            while "answered" not in waits.tries[0] and time.monotonic() < until:
                time.sleep(0.05)
            part.check("lines while the lock is taken", part.host.lines(item), 0)
        outcome = job.result()
    part.check("the writes", [t.get("why") for t in outcome.tries], ["internal", None])
    first = outcome.tries[0]
    waited = first["answered"] - first["sent"]
    part.check("it waited its 30 seconds (7.4)", waited >= 29.5, True)
    part.facts["seconds to `internal`"] = round(waited, 1)
    part.check("how it ended", outcome.state, "written")
    part.write_ids([item], [outcome])


# ---- the parts: a slow index ----

def slow_index(part, notes=4000):
    """After a write, a session builds its index of all notes anew on its next read. In a big
    vault that takes longer than an impatient client waits, who must not take silence for `not
    there`."""
    archive = os.path.join(part.host.directory, "archive")
    part.given.append("archive/")
    part.begin_note()
    part.host.stop()
    os.makedirs(archive)
    for i in range(notes):
        with open(os.path.join(archive, "day-%04d.md" % i), "w") as f:
            f.write("---\ntitle: Day %d\ntype: log\n---\n# Day %d\n\n## Observations\n\n" % (i, i))
            f.writelines("- [fact] Batch %d of day %d had %d parts #stated (by:floor) (unsourced) (2026-11-01)\n"
                         % (n, i, n + i) for n in range(20))
    part.host.start()
    probe, item = part.host.session("packing"), part.expect(handoff("welding", SHARED))

    def read():
        began = time.monotonic()
        _, body = probe.call("read", {"vault": VAULT, "note": SHARED, "verbosity": "detailed"})
        return time.monotonic() - began, body
    read()
    time.sleep(QUIET)
    relay, patient = part.host.relay(), Policy(total=30, call=30, pause=0.05)
    relay.arm("answer lost")
    outcome = part.deliver(item, patient, relay)
    part.check("a patient client whose answer is lost", (outcome.state, len(outcome.tries)), ("found", 1))
    part.check("a search, the first call after the write", hits(probe, item), 1)
    time.sleep(QUIET)
    other = part.expect(handoff("packing", SHARED, "second finding"))
    part.check("another write", part.deliver(other, patient).state, "written")
    slow, body = read()
    part.check("the first read after a write has the line", bool(client.locate(body, other)), True)
    second, _ = read()
    time.sleep(QUIET)
    read()
    part.facts.update({"notes": notes + 1, "first read after a write, ms": round(1000 * slow),
                       "the read after that, ms": round(1000 * second),
                       "a read when nothing changed, ms": round(1000 * read()[0])})
    # Someone else writes, so that every session's index is old, and the worker looks in a hurry.
    other = part.expect(handoff("packing", SHARED, "third finding"))
    part.check("one more write", part.deliver(other, patient).state, "written")
    outcome = part.deliver(item, dataclasses.replace(patient, call=slow / 3))
    part.check("a client that waits a third of that for an answer", (outcome.state, len(outcome.tries)), ("found", 0))
    # None, if this time the index was quick enough. Silence itself is tried in `reads_lost`.
    part.facts["its reads without an answer"] = outcome.lost_reads.count("read: timeout")


def hits(session, item):
    """How many lines a search for the marker finds."""
    _, body = session.call("search", {"query": item.attempt, "scope": ["notes"], "vault": [VAULT]})
    return len(body["hits"])


def indexer_stopped(part):
    """Another process holds the indexer lease and has stopped. Notes do not wait for it."""
    part.host.stop()
    args = [part.host.binary, "serve", "--root", part.host.root, "--as", OWNER]
    log = os.path.join(part.folder, "other.log")
    with open(log, "wb") as out:
        other = subprocess.Popen(args, env=part.host.env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=out)
    try:
        said(log, re.compile("as indexer"), other)      # it has the lease
        other.send_signal(signal.SIGSTOP)
        part.host.start()
        reader = part.host.session("packing")
        part.check("the role of the hosted server", reader.call("status", {})[1]["server"]["role"], "reader")
        part.begin_note()
        items = [part.expect(handoff(name, SHARED)) for name in part.host.agents[:3]]
        part.check("search before", [hits(reader, x) for x in items], [0] * 3)
        outcomes = part.together(items)
        part.check("how they ended", {o.state for o in outcomes}, {"written"})
        part.check("search, at once", [hits(reader, x) for x in items], [1] * 3)
        _, body = reader.call("read", {"vault": VAULT, "note": SHARED, "verbosity": "detailed"})
        part.check("read, at once", [bool(client.locate(body, x)) for x in items], [True] * 3)
    finally:
        other.kill()
        other.communicate()


# ---- the parts: restarts ----

def killed_waiting(part):
    """The server dies after every worker's write was passed on to it, and before any landed. How
    far it had come with each is not seen. The workers hold on over the restart: their sessions
    are gone, their credentials are not."""
    part.begin_note()
    items = [part.expect(handoff(name, SHARED)) for name in part.host.agents]
    relays = [part.host.relay() for _ in items]
    barrier = threading.Barrier(len(items) + 1)
    policy = dataclasses.replace(QUICK, writes=len(items) + 1)
    with concurrent.futures.ThreadPoolExecutor(len(items)) as pool:
        with part.host.held():
            deliveries = [part.delivery(x, policy, r, lambda: barrier.wait(30)) for x, r in zip(items, relays)]
            jobs = [pool.submit(d.run) for d in deliveries]
            barrier.wait(30)
            part.under_way(relays)
            part.host.kill()
        part.check("lines when it died", [part.host.lines(x) for x in items], [0] * len(items))
        part.host.start()
        outcomes = [job.result() for job in jobs]
    part.check("the first writes", {o.tries[0]["outcome"] for o in outcomes}, {"uncertain"})
    part.check("sessions that the restart ended", sum("read: session_lost" in o.lost_reads for o in outcomes), len(items))
    part.check("how they ended", {o.state for o in outcomes}, {"written"})
    part.write_ids(items, outcomes)


def killed_uncommitted(part):
    """The server dies after writes landed and before it committed them, and a git it ran left
    its lock behind. The next server commits them, and the workers find their lines."""
    part.begin_note()
    items = [part.expect(handoff(name, SHARED)) for name in part.host.agents[:3]]
    outcomes = part.together(items)
    lost = part.expect(handoff("packing", SHARED))
    relay = part.host.relay()
    relay.arm("answer held back")       # until the next server runs, so that the worker asks that one
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        job = pool.submit(part.deliver, lost, dataclasses.replace(QUICK, call=30), relay)
        part.check("the server answered", relay.passed.wait(30), True)
        part.host.kill()
        part.check("the history when it died", git_ids(part.host), [])
        with open(os.path.join(part.host.directory, ".git", "index.lock"), "w"):
            pass
        time.sleep(0.05)        # the lock must be older than the next server
        part.host.configure(1)
        part.host.start()
        until = time.monotonic() + 10
        while len(git_ids(part.host)) < 5 and time.monotonic() < until:
            time.sleep(0.05)
        part.check("writes in the history while the new server runs", len(git_ids(part.host)), 5)
        part.check("the files after that", whole_files(part.host.root) == part.host.left[-1], True)
        relay.release.set()
        last = job.result()
    part.check("the worker whose answer was lost", (last.state, len(last.tries)), ("found", 1))
    part.check("its session ended with the first server", "read: session_lost" in last.lost_reads, True)
    part.write_ids(items + [lost], outcomes + [last])


def git_ids(host):
    """The write ids the vault's history names."""
    return [x[len(judge.TRAILER):] for _, _, message in judge.history(host.directory)
            for x in message.split("\n") if x.startswith(judge.TRAILER)]


def whole_files(root):
    """The files under the vaults, without what a server had not yet renamed into place."""
    return {p: c for p, c in durable.files(root).items() if not durable.TEMPORARY.match(os.path.basename(p))}


def whole_line(text):
    try:
        return bool(json.loads(text))
    except ValueError:
        return not text


STATES = ["nothing", "author record not renamed", "author record", "half a log entry", "log entry without its line end",
          "log entry", "half a read line", "read line", "note not renamed", "note"]


def cut_short(part):
    """Every state a write can be in when its server dies (`cuts` of eval/interrupted_writes), under
    a restarted server. A log entry without its line is not a write, though the history names it."""
    part.begin_note()
    item, host = handoff("welding", SHARED), part.host
    # A write leaves a read line too when its session was served a note that not everyone who
    # reads the vault may read (5.2). Here that is one of the owner's own.
    worry = part.expect(dataclasses.replace(handoff("welding", "notes/worry.md", "worry"), vault=OWNER.replace(":", "/")))
    private, writer = worry.call(None), host.session("welding")
    ok, body = writer.call("note_append", private)
    part.check("the private note", ok, True)
    before = durable.files(host.root)
    ok, _ = writer.call("read", {"vault": private["vault"], "note": private["note"]})
    part.check("the private note is served", ok, True)
    ok, answer = writer.call("note_append", item.call(durable.checksum(host.content(SHARED))))
    part.check("the write that is taken apart", ok, True)
    host.stop()
    [entry] = [e for e in durable.log(durable.files(host.root))[0] if e["id"] == answer["write_id"]]
    part.check("notes of the owner's that its entry only counts", entry["served"].get("redacted"), 1)
    states = durable.cuts(before, durable.files(host.root), VAULT, SHARED)
    clean, facts, start, begun = os.path.join(part.folder, "clean"), {}, part.expected, list(host.sessions)
    part.vaults.append(private["vault"])        # its history has the read lines, which are no writes
    # `before` again: without the files of the write, the index, and the history that has it.
    for path in set(durable.files(host.root)) - set(before):
        os.remove(os.path.join(host.root, "vaults", path))
    durable.lay(host.root, before)
    shutil.rmtree(os.path.join(host.root, "index"))
    homes = [os.path.join("vaults", *v.split("/")) for v in (VAULT, private["vault"])]
    for home in homes:
        shutil.rmtree(os.path.join(host.root, home, ".git"))
    os.rename(host.root, clean)
    for name, changed in states:
        shutil.copytree(clean, host.root)
        for home in homes:      # the server does this only for a vault it creates itself
            judge.git(os.path.join(host.root, home), "init", "-q")
        durable.lay(host.root, changed)
        whole = name == "note"
        part.expected, host.sessions, part.undone = list(start), list(begun), set() if whole else {answer["write_id"]}
        host.heads = []         # the history before was taken away here, by the evaluation
        part.fragments = {x for p, c in changed.items() if p.endswith(".jsonl")
                          for x in c.decode().split("\n") if not whole_line(x)}
        part.expect(item)
        left = whole_files(host.root)
        host.start()
        until = time.monotonic() + 10       # what the dead server left is committed as it is
        homes_now = [os.path.join(host.root, home) for home in homes]
        while not all(map(judge.history, homes_now)) and time.monotonic() < until:
            time.sleep(0.05)
        part.problems += ["%s: committed as it was left: %s" % (name, p) for p in part.histories()]
        part.check("%s: what was left is still there" % name, whole_files(host.root) == left, True)
        heads = {v: judge.head(host.root, v) for v in part.vaults}
        outcome = part.deliver(item)
        part.check("%s: how the client ended" % name, outcome.state, "found" if whole else "written")
        host.stop()
        named = answer["write_id"] in git_ids(host)
        logged = STATES.index(name) >= STATES.index("log entry without its line end")
        part.check("%s: the history names the write that stopped" % name, named, logged)
        if named and not whole:
            facts[name] = "in the history, not in the note"
        host.start()
        count = len(part.problems)
        part.finish()
        part.problems += [p for v in part.vaults for p in judge.check_kept(host.root, v, heads[v])]
        part.problems[count:] = ["%s: %s" % (name, p) for p in part.problems[count:]]
        os.rename(host.root, os.path.join(part.folder, "after " + name))
    part.check("the states", [name for name, _ in states], STATES)
    part.facts["named by a commit though it never landed"] = len(facts)
    part.facts["states"] = len(states)
    part.done = True


# ---- the parts: what a worker cannot settle alone ----

def revoked(part):
    """The answer is lost and the credential ends before the worker can look."""
    part.begin_note()
    item, relay = part.expect(handoff("welding", SHARED)), part.host.relay()
    relay.arm("answer held back")
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        job = pool.submit(part.deliver, item, dataclasses.replace(QUICK, call=30), relay)
        part.check("the server answered", relay.passed.wait(30), True)
        ident = part.host.tokens["welding"].split("_")[1]
        subprocess.run([part.host.binary, "credential", "revoke", "--root", part.host.root, ident],
                       env=part.host.env, capture_output=True, check=True, timeout=START)
        relay.release.set()     # the connection ends without the answer, and the worker looks
        outcome = job.result()
    part.check("the worker", (outcome.state, outcome.why.split(":")[0]), ("unknown", "token_refused"))
    _, body = part.host.session("packing").call("read", {"vault": VAULT, "note": SHARED, "verbosity": "detailed"})
    part.check("someone else who looks finds it", bool(client.locate(body, item)), True)


def out_of_reach(part):
    """The answer is lost with the server, and the owner leaves the team before the next one runs.
    The credential is still good. The vault now reads as if the note were not there, and neither
    this delivery nor a later one must believe that."""
    part.begin_note()
    item, relay = part.expect(handoff("welding", SHARED)), part.host.relay()
    config = os.path.join(part.host.root, "exograph.toml")
    with open(config) as f:
        was = f.read()
    relay.arm("answer held back")
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        job = pool.submit(part.deliver, item, dataclasses.replace(QUICK, call=30), relay)
        part.check("the server answered", relay.passed.wait(30), True)
        part.host.kill()
        with open(config, "w") as f:
            f.write(was.replace('[people.alice]\nteams = ["floor"]', "[people.alice]"))
        part.host.start()
        relay.release.set()     # the connection ends without the answer, and the worker looks
        outcome = job.result()
    part.check("the delivery that lost its access", (outcome.state, len(outcome.tries)), ("unknown", 1))
    before = durable.files(part.host.root)
    outcome = part.deliver(item)
    part.check("a delivery without access", (outcome.state, outcome.why.split(":")[0]), ("unknown", "refused"))
    part.check("what it changed", durable.files(part.host.root) == before, True)
    with open(config, "w") as f:
        f.write(was)
    part.check("a delivery with access again", part.deliver(item).state, "found")


def never_taken(part):
    """Calls the server refuses for good: told at once, written nowhere, sent once."""
    base = handoff("welding", SHARED)
    cases = {
        "a note that is not .md": (dataclasses.replace(base, note="handoffs/7.jsonl"), "invalid_argument"),
        "a note under sources/": (dataclasses.replace(base, note="sources/line-1.md"), "refused"),
        "a stamp inside the words": (dataclasses.replace(base, text="Done (by:packing@01234567 2026-12-01)"), "invalid_line"),
        "a vault out of reach": (dataclasses.replace(base, vault="team/office"), "refused"),
    }
    part.begin_note()
    before = durable.files(part.host.root)
    for name, (item, code) in cases.items():
        outcome = part.deliver(item)
        state = "unknown" if code == "refused" else "refused"       # the same answer as out of reach
        part.check(name, (outcome.state, code in outcome.why.split(": "), len(outcome.tries)), (state, True, 1))
        part.facts[name] = outcome.why.split(": ")[0]
    part.check("what the refused calls changed", durable.files(part.host.root) == before, True)


def not_mine(part):
    """The marker in another line: quoted by a colleague it means nothing, and at the end of
    somebody else's words, or of other words, a person decides. A note cut by `read` too."""
    part.begin_note()
    item = handoff("welding", SHARED)
    quote = dataclasses.replace(handoff("packing", SHARED), text="Waiting for %s, see there" % item.attempt)
    part.check("a colleague's quote", part.deliver(part.expect(quote)).state, "written")
    part.check("the attempt after the quote", part.deliver(part.expect(item)).state, "written")
    other = dataclasses.replace(item, text="Welding now reports something else")
    part.check("the same attempt with other words", part.deliver(other).state, "conflict")
    taken = dataclasses.replace(item, chain=(OWNER, "agent:packing"))
    part.check("the same attempt from another worker", part.deliver(taken).state, "conflict")
    ok, _ = part.host.session("packing").call("note_append", part.expect(taken).call(durable.checksum(
        part.host.content(SHARED))))
    part.check("the server takes the attempt from another worker", ok, True)
    path = os.path.join(part.host.directory, "handoffs", "long.md")
    part.given.append("handoffs/long.md")
    with open(path, "w") as f:
        f.write("# Long\n" + "A line.\n" * client.MAX_LINES)
    part.check("a note longer than one read", part.deliver(handoff("welding", "handoffs/long.md")).state, "conflict")
    with open(path, "w") as f:
        f.write("# Long\n" + ("A line." * 1000 + "\n") * 1250)     # 8.75 MB, and not too many lines
    _, body = part.host.session("packing").call("read", {"vault": VAULT, "note": "handoffs/long.md", "verbosity": "detailed"})
    error = body.get("error", {})
    part.check("a read of a note over 8 MiB", (error.get("code"), "8 MiB" in error.get("message", "")), ("not_found", True))
    outcome = part.deliver(handoff("welding", "handoffs/long.md"))
    part.check("a delivery to it", (outcome.state, len(outcome.tries)), ("conflict", 0))
    os.remove(path)


def bounded(part):
    """However the service fails, the worker ends in time and says what it knows."""
    part.begin_note()
    policy, item, relay = Policy(total=4, call=1.5, pause=0.05), handoff("welding", SHARED), part.host.relay()

    def ends(what, state, policy=policy, stay=False):
        outcome = part.deliver(item, policy, relay, stay=stay)
        part.check(what, outcome.state, state)
        if outcome.seconds > policy.total + SLACK:
            part.problems.append("%s: it ended after %.1f seconds, not %g" % (what, outcome.seconds, policy.total))
    relay.silent = True
    ends("a service that never answers", "unknown")
    relay.silent = False
    working, relay.upstream = relay.upstream, None
    ends("a proxy with nothing behind it", "unknown")
    relay.upstream = working
    for stay, status, lines in ((False, b"404", 0), (True, b"200", 1)):
        relay.arm("request held back")
        ends("one write, never answered", "unknown", dataclasses.replace(policy, writes=1), stay)
        relay.release.set()     # only now does it come to the server
        relay.done.wait(10)
        what = "a write that comes after the client gave up, in a session it %s" % ("left open" if stay else "ended")
        part.check(what, (relay.answer.split(b" ")[1:2], part.host.lines(item)), ([status], lines))
    part.expect(item)


def one_credential(part):
    """One credential has 32 sessions at most, and fewer where a process may open few files (7.4).
    One worker more waits, and gets in when another ends its session."""
    part.begin_note()
    item, opened = part.expect(handoff("welding", SHARED)), []
    with contextlib.suppress(Failure):
        while len(opened) <= 32:
            opened.append(part.host.session("welding"))
    part.check("at most 32 sessions", 1 <= len(opened) <= 32, True)
    part.facts["sessions"] = len(opened)
    outcome = part.deliver(item, Policy(total=3, call=3, pause=0.05))
    part.check("one session too many", (outcome.state, set(outcome.lost_reads)), ("unknown", {"session: http_429"}))
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        job = pool.submit(part.deliver, item)
        time.sleep(0.5)
        opened.pop().close()
        outcome = job.result()
    part.check("after another ended its session", outcome.state, "written")
    part.check("a worker with its own credential", part.deliver(part.expect(handoff("packing", SHARED))).state, "written")


PARTS = {
    "disagreement: together": (disagreement, {"agents": ["welding", "packing", "assembly", "inspection"]}),
    **{"disagreement: %s first" % first: (ordered_disagreement, {"agents": [first, second, "assembly", "inspection"]})
       for first, second in (("welding", "packing"), ("packing", "welding"))},
    "seven workers, one note, one checksum": (lambda p: one_note(p, False), {}),
    "seven workers create one note": (lambda p: one_note(p, True), {}),
    "seven workers, a note each": (own_notes, {}),
    "seven workers with two writes each": (two_writes_each, {}),
    "seven workers with two writes each, in turn": (lambda p: two_writes_each(p, True), {}),
    "one attempt delivered twice at once": (delivered_twice, {}),
    **{"%s: %s" % ("a new note" if creating else "a note", name):
       (lambda p, n=name, c=creating: fault(p, n, c), {}) for creating in (False, True) for name in FAULTS},
    "a note: no answer to the write or to three reads": (reads_lost, {}),
    "control: the same marker, without looking": (no_memory, {}),
    "a write that waits longer than its client": (slow_turn, {}),
    "a write whose turn never comes": (turn_never_comes, {}),
    "an index slower than the client": (slow_index, {}),
    "another process holds the index and stopped": (indexer_stopped, {}),
    "killed after seven writes were passed on": (killed_waiting, {}),
    "killed before the writes were committed": (killed_uncommitted, {"commit_seconds": 3600}),
    "killed in the middle of a write": (cut_short, {}),
    "revoked before the worker could look": (revoked, {}),
    "out of the team before the worker could look": (out_of_reach, {}),
    "calls the server never takes": (never_taken, {}),
    "the marker on a line that is not mine": (not_mine, {}),
    "every wait ends": (bounded, {}),
    "more sessions than one credential may have": (one_credential, {}),
}


def run_part(binary, work, name):
    """Runs one part. What stops it is a problem like any other."""
    act, options = PARTS[name]
    redact = act in (disagreement, ordered_disagreement)
    before_checks = None
    began, part = time.monotonic(), None
    try:
        part = Part(binary, work, name, **options)
        part.host.start()
        act(part)
        before_checks = len(part.problems)
        if not getattr(part, "done", False):
            part.finish()
        if redact and len(part.problems) > before_checks:
            # The file and ledger diagnostics can quote author records and raw replies.
            part.problems[before_checks:] = ["file, history, restart or ledger checks failed"]
        problems, facts = part.problems, part.facts
    except Exception as e:
        if redact:
            problems = part.problems[:before_checks] if part else []
            problems.append("disagreement stopped before all checks finished")
        else:
            problems = (part.problems if part else []) + ["it stopped: %s: %s" % (type(e).__name__, e)]
        facts = part.facts if part else {}
    finally:
        if part:
            part.host.close()
    return {"part": name, "problems": problems, "facts": facts, "seconds": round(time.monotonic() - began, 1)}


# ---- latency ----

def measure(binary, work, counts, rounds):
    """How long the calls take when `n` workers finish together, each count on a new root. Not
    judged, but for the lines, which must all be there."""
    rows, problems = [], []
    for shared in (False, True):
        for n in counts:
            part = Part(binary, work, "latency", agents=["worker-%d" % i for i in range(n)])
            try:
                part.host.start()
                rows.append(burst(part, n, rounds, shared))
                part.finish()
                problems += part.problems
            except Exception as e:
                problems.append("latency, %d workers: %s: %s" % (n, type(e).__name__, e))
            finally:
                part.host.close()
    return rows, problems


def burst(part, n, rounds, shared):
    """`rounds` times: all at once, on one note or on a note each."""
    policy, writes, whole, sent = Policy(writes=4 * n + 4), [], [], 0
    with concurrent.futures.ThreadPoolExecutor(n) as pool:
        for r in range(rounds):
            barrier = threading.Barrier(n)
            note = "handoffs/%s-%d.md"
            items = [part.expect(handoff(name, note % ("shared" if shared else name, 0), "finding %d" % r))
                     for name in part.host.agents]
            outcomes = list(pool.map(lambda x: part.deliver(x, policy, None, lambda: barrier.wait(30)), items))
            part.check("round %d" % r, {o.state for o in outcomes}, {"written"})
            for o in outcomes:
                writes += [t["answered"] - t["sent"] for t in o.tries]
                whole.append(o.tries[-1]["answered"] - o.tries[0]["sent"])
                sent += len(o.tries)
    return {"workers": n, "notes": "one" if shared else "one each", "rounds": rounds, "writes_sent": sent,
            "write_ms": spread(writes), "landed_ms": spread(whole)}


def spread(seconds):
    ordered = sorted(1000 * s for s in seconds)
    return {"median": round(statistics.median(ordered), 1),
            "p95": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 1), "max": round(ordered[-1], 1)}


def show(result):
    print("%-5s %s (%.1f s)%s" % ("FAIL" if result["problems"] else "ok", result["part"], result["seconds"], "".join(
        "\n      %s: %s" % x for x in result["facts"].items())))
    for problem in result["problems"]:
        print("      PROBLEM %s" % problem)
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default=BINARY, help="default: the release build in rattle/rust")
    parser.add_argument("--only", metavar="TEXT", help="only the parts with this in their name; `latency` for that")
    parser.add_argument("--jobs", type=int, default=6, help="parts run at once, each with a server of its own")
    parser.add_argument("--rounds", type=int, default=5, help="rounds of the latency measurement")
    parser.add_argument("--out", help="write the report as JSON")
    parser.add_argument("--keep", metavar="DIR", help="build the roots in this new directory and leave them there")
    args = parser.parse_args()
    if args.jobs < 1 or args.rounds < 1:
        parser.error("--jobs and --rounds are at least 1")
    names = [n for n in PARTS if not args.only or args.only in n]
    latency = not args.only or args.only == "latency"
    if not names and not latency:
        parser.error("no part has %r in its name" % args.only)
    binary = os.path.abspath(args.binary)
    try:
        version = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True, timeout=START).stdout.strip()
        out = open(args.out, "w") if args.out else None     # now, not after the work is done
        if args.keep:
            os.mkdir(args.keep, 0o700)
    except (OSError, subprocess.SubprocessError) as e:
        print("%s\nFAIL" % e)
        return 1
    print(version)
    work = os.path.abspath(args.keep) if args.keep else tempfile.mkdtemp(prefix="exograph-hosted-writers-")
    results, rows = [], []
    try:
        # The longest first, so that no core waits for them at the end.
        order = sorted(names, key=lambda n: n not in ("a write whose turn never comes", "killed in the middle of a write"))
        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            for job in concurrent.futures.as_completed([pool.submit(run_part, binary, work, n) for n in order]):
                results.append(job.result())
                show(results[-1])
        if latency:
            began = time.monotonic()
            rows, problems = measure(binary, work, (1, 2, 4, 8, 16), args.rounds)
            results.append({"part": "latency", "problems": problems, "facts": {}, "seconds": round(time.monotonic() - began, 1)})
            show(results[-1])
            print("      workers  notes     writes sent  one write, ms: median  p95  max   until landed, ms: median  p95  max")
            for row in rows:
                print("      %7d  %-8s  %11d  %21s %5s %5s  %24s %5s %5s" % (
                    row["workers"], row["notes"], row["writes_sent"], *row["write_ms"].values(), *row["landed_ms"].values()))
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    if out:
        with out:
            json.dump({"version": version, "parts": results, "latency": rows}, out, indent=1)
            out.write("\n")
    failed = any(r["problems"] for r in results)
    print("FAIL" if failed else "PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
