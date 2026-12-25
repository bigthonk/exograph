#!/usr/bin/env python3
"""Checks the evaluation itself: the client's rule, the relay and the judge. No binary needed.

    python3 eval/hosted_writers/hosted_writers_test.py
"""

import copy
import json
import os
import random
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import client  # noqa: E402
import judge  # noqa: E402
import run  # noqa: E402
from client import Delivery, Policy  # noqa: E402
from judge import durable  # noqa: E402
from mcp_http import Failure  # noqa: E402
from relay import FAULTS, GATEWAY, Relay  # noqa: E402

NOTE = "handoffs/line-1.md"
DAY = "2026-12-02"
WELDING, PACKING = run.handoff("welding", NOTE), run.handoff("packing", NOTE)


def by(item):
    return judge.author(item.chain, {item.chain[-1]: run.OWNER}, run.HARNESS)


def line(item):
    return judge.line_of(item, by(item), DAY)


class Clock:
    """Time that passes only when somebody waits."""

    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Memory:
    """A server in memory with the one rule that counts: a write lands on the version it names."""

    def __init__(self, clock):
        self.clock, self.lines, self.under_way, self.faults = clock, None, [], []
        self.sent = 0

    def version(self):
        return None if self.lines is None else durable.checksum("\n".join(x for _, x in self.lines).encode())

    def add(self, item, version):
        if version != self.version():
            if version is None:
                return False, {"error": {"code": "invalid_argument", "field": "title"}}
            return False, {"error": {"code": "stale_checksum", "checksum": self.version()}}
        self.lines = (self.lines or []) + [(item, line(item))]
        return True, {"write_id": "w%d" % len(self.lines), "checksum": self.version()}

    def read(self):
        if self.lines is None:
            return False, {"error": {"code": "not_found"}}
        return True, {"truncated": False, "text": "\n".join(x for _, x in self.lines), "loc": {"checksum": self.version()},
                      "lines": [{"loc": {"lines": [n, n]}, "author": by(item), "write_id": "w%d" % n}
                                for n, (item, _) in enumerate(self.lines, 1)]}

    def connect(self, item):
        memory = self

        class One:
            def call(self, tool, arguments):
                memory.clock.now += 0.01
                fault = memory.faults.pop(0) if memory.faults else None
                if callable(fault):
                    fault = fault()
                if tool == "read":
                    if fault:
                        raise Failure("transport", fault, "")
                    return memory.read()
                memory.sent += 1
                write = lambda: memory.add(item, arguments.get("expected_checksum"))  # noqa: E731
                if fault == "held":
                    memory.under_way.append(write)
                elif fault == "internal":
                    return False, {"error": {"code": "internal"}}
                elif fault == "answer lost":
                    write()
                elif fault is None:
                    return write()
                raise Failure("transport", fault, "")

            def leave(self):
                pass
        return lambda until: One()


class Rule(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        patch = mock.patch.object(client, "time", self.clock)
        patch.start()
        self.addCleanup(patch.stop)
        self.memory = Memory(self.clock)

    def deliver(self, item=WELDING, faults=(), **policy):
        self.memory.faults = list(faults)
        return Delivery(self.memory.connect(item), item, Policy(**policy)).run()

    def times(self, item=WELDING):
        return [x for x, _ in self.memory.lines or []].count(item)

    def test_a_write_and_its_repeat(self):
        self.assertEqual((self.deliver().state, self.times()), ("written", 1))
        again = self.deliver()
        self.assertEqual((again.state, again.write_id, self.times(), len(again.tries)), ("found", "w1", 1, 0))

    def test_an_answer_that_was_lost(self):
        outcome = self.deliver(faults=[None, "answer lost"])
        self.assertEqual((outcome.state, self.times(), len(outcome.tries)), ("found", 1, 1))

    def test_no_answer_and_no_write(self):
        for fault in ("request lost", "internal"):
            self.memory.lines = None
            outcome = self.deliver(faults=[None, fault])
            self.assertEqual((outcome.state, self.times(), len(outcome.tries)), ("written", 1, 2))
            self.assertEqual({t["expected"] for t in outcome.tries}, {None})

    def test_someone_else_first(self):
        def other():
            self.memory.add(PACKING, self.memory.version())
        outcome = self.deliver(faults=[None, other])
        self.assertEqual((outcome.state, self.times()), ("written", 1))
        self.assertEqual([t["outcome"] for t in outcome.tries], ["stale", "written"])

    def test_the_last_word_on_a_write_under_way(self):
        outcome = self.deliver(faults=[None, "held"], writes=1)
        self.assertEqual((outcome.state, self.times()), ("unknown", 0))
        self.memory.under_way.pop()()
        self.assertEqual(self.times(), 1)
        # A later delivery that cannot look, or not at a later version, knows no more than that.
        self.assertEqual(self.deliver(faults=["timeout"] * 10000).state, "unknown")
        # Once the note has moved on without it, it can never land, and the client may say so.
        def other():
            self.memory.add(PACKING, self.memory.version())
        self.memory.lines = [(PACKING, line(PACKING))]
        outcome = self.deliver(faults=[None, "held", other], writes=1)
        self.assertEqual((outcome.state, self.times()), ("not written", 0))
        self.memory.under_way.pop()()
        self.assertEqual(self.times(), 0)

    def test_a_note_that_was_out_of_reach_at_first(self):
        """The first look then says nothing about the version an earlier write was sent on."""
        self.memory.lines = [(PACKING, line(PACKING))]
        self.assertEqual(self.deliver(faults=[None, "held"], writes=1).state, "unknown")
        real, looks = self.memory.read, [(False, {"error": {"code": "not_found"}})]
        with mock.patch.object(self.memory, "read", lambda: looks.pop() if looks else real()):
            self.assertEqual(self.deliver(writes=1).state, "unknown")
        self.memory.under_way.pop()()
        self.assertEqual(self.times(), 1)

    def test_the_time_is_a_bound(self):
        outcome = self.deliver(faults=["timeout"] * 10000, total=60)
        self.assertEqual(outcome.state, "unknown")
        self.assertLessEqual(outcome.seconds, 60)
        self.assertLess(len(outcome.lost_reads), 40)

    def test_what_a_person_decides(self):
        other = copy.copy(WELDING)
        object.__setattr__(other, "text", "Other words")
        for lines in ([WELDING, WELDING], [other]):
            self.memory.lines = [(x, line(x)) for x in lines]
            self.assertEqual((self.deliver().state, self.memory.sent), ("conflict", 0))
        self.memory.lines = [(PACKING, line(WELDING))]      # the marker, in somebody else's line
        self.assertEqual((self.deliver().state, self.memory.sent), ("conflict", 0))

    def test_a_marker_inside_other_words_is_no_line(self):
        quote = copy.copy(PACKING)
        object.__setattr__(quote, "text", "Look at %s first" % WELDING.attempt)
        self.memory.lines = [(quote, line(quote))]
        self.assertEqual((self.deliver().state, self.times()), ("written", 1))

    def test_a_note_that_was_cut_or_went_away(self):
        self.memory.lines = [(PACKING, line(PACKING))]
        with mock.patch.object(self.memory, "read", lambda: (True, {"truncated": True, "text": "", "lines": []})):
            self.assertEqual((self.deliver().state, self.memory.sent), ("conflict", 0))

        def gone():
            self.memory.lines = None
            return "request lost"
        self.assertEqual(self.deliver(faults=[None, gone]).state, "unknown")

    def test_a_note_that_is_there_and_not_served(self):
        self.memory.lines = [(PACKING, line(PACKING))]
        with mock.patch.object(self.memory, "read", lambda: (False, {"error": {"code": "not_found"}})):
            outcome = self.deliver()
        self.assertEqual((outcome.state, self.memory.sent, self.times()), ("unknown", 1, 0))
        large = {"error": {"code": "not_found", "message": "the note is larger than 8 MiB"}}
        with mock.patch.object(self.memory, "read", lambda: (False, large)):
            self.assertEqual((self.deliver().state, self.memory.sent), ("conflict", 1))

    def test_who_may_not_look_does_not_know(self):
        def refused():
            raise Failure("permission", "token_refused", "", http_status=401)
        self.assertEqual(self.deliver(faults=[refused]).state, "unknown")
        self.assertEqual(self.deliver(faults=[None, "answer lost", refused]).state, "unknown")

    def test_refused_without_a_note_in_sight(self):
        no = {"error": {"code": "refused"}}
        with mock.patch.object(self.memory, "add", lambda *_: (False, no)):
            self.assertEqual(self.deliver().state, "unknown")
            self.memory.lines = [(PACKING, line(PACKING))]
            self.assertEqual(self.deliver().state, "refused")

    def test_two_deliveries_at_once(self):
        """The line is there once all the same. But one of the two cannot speak for the other."""
        self.memory.lines = [(PACKING, line(PACKING))]
        kept = {}

        def other():        # while B's first write is under way
            self.memory.add(PACKING, self.memory.version())
            now = self.memory.version()
            kept["A"] = lambda: self.memory.add(WELDING, now)
        self.assertEqual(self.deliver(faults=[None, other], writes=1).state, "not written")
        kept["A"]()
        self.assertEqual((self.times(), self.deliver().state, self.times()), (1, "found", 1))

    def test_random_faults(self):
        """Whatever is lost, held back or written in between: never two lines, and what the client
        says is true, also after everything that was held back has arrived."""
        ends = set()
        for seed in range(3000):
            dice = random.Random(seed)
            self.memory = Memory(self.clock)
            if dice.random() < 0.5:
                self.memory.add(PACKING, None)

            def fault():
                if dice.random() < 0.3:
                    self.memory.add(PACKING, self.memory.version())
                if self.memory.under_way and dice.random() < 0.3:
                    self.memory.under_way.pop(dice.randrange(len(self.memory.under_way)))()
                return dice.choice([None, None, "answer lost", "request lost", "held", "internal"])
            faults = [fault] * dice.randrange(1, 12)
            for _ in range(dice.randrange(1, 4)):       # deliveries of the one attempt
                state = self.deliver(faults=faults, writes=dice.randrange(1, 5), total=dice.choice([0.05, 1, 60])).state
                ends.add(state)
                if state in ("written", "found"):
                    self.assertEqual(self.times(), 1, seed)
                if state == "not written":      # whatever is still under way
                    later = copy.copy(self.memory.lines)
                    for write in self.memory.under_way:
                        write()
                    self.assertEqual(self.times(), 0, seed)
                    self.memory.lines = later
            while self.memory.under_way:
                self.memory.under_way.pop(dice.randrange(len(self.memory.under_way)))()
            self.assertLessEqual(self.times(), 1, seed)
        self.assertEqual(ends, {"written", "found", "not written", "unknown"})


class Wires(unittest.TestCase):
    """The relay, in front of a server that answers everything with the same bytes."""

    def setUp(self):
        self.got, self.answer = [], b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\ndone"
        self.server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.server.close)
        threading.Thread(target=self.serve, daemon=True).start()
        self.relay = Relay(self.server.getsockname())
        self.addCleanup(self.relay.close)

    def serve(self):
        while True:
            try:
                one, _ = self.server.accept()
            except OSError:
                return
            with one:
                self.got.append(one.recv(65536))
                one.sendall(self.answer)

    def ask(self, tool, seconds=5):
        body = json.dumps({"method": "tools/call", "params": {"name": tool}}).encode()
        with socket.create_connection(("127.0.0.1", self.relay.port), timeout=seconds) as one:
            one.sendall(b"POST /mcp HTTP/1.1\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
            out = b""
            while True:
                data = one.recv(65536)
                if not data:
                    return out
                out += data

    def test_each_fault_strikes_one_write_and_no_read(self):
        for fault, (lands, given) in FAULTS.items():
            if given in ("later", "never"):
                continue
            self.got.clear()
            self.relay.arm(fault)
            self.assertEqual(self.ask("read"), self.answer)
            want = {"nothing": b"", "half": self.answer[:len(self.answer) // 2], "504": GATEWAY}[given]
            self.assertEqual(self.ask("note_append"), want, fault)
            self.assertTrue(self.relay.done.wait(5))
            self.assertEqual(len(self.got), 1 + lands, fault)
            self.assertEqual(self.ask("note_append"), self.answer)

    def test_reads_without_an_answer(self):
        self.relay.mute = 1
        with self.assertRaises(socket.timeout):
            self.ask("read", 0.5)
        self.assertEqual((self.ask("read"), len(self.got)), (self.answer, 2))

    def test_what_a_tool_said(self):
        said = b'data: \nid: 0/0\n\ndata: {"result": {"structuredContent": {"error": {"code": "x"}}}}\nid: 1/0\n\n'
        raw = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n%x\r\n%s\r\n0\r\n\r\n" % (len(said), said)
        self.assertEqual(run.told(raw), {"error": {"code": "x"}})

    def test_held_back(self):
        for fault, before in (("request held back", 0), ("answer held back", 1)):
            self.got.clear()
            self.relay.arm(fault)
            with self.assertRaises(socket.timeout):
                self.ask("note_append", 0.5)
            self.assertEqual((len(self.got), self.relay.passed.is_set()), (before, bool(before)))
            self.relay.release.set()
            self.assertTrue(self.relay.done.wait(5))
            self.assertEqual((len(self.got), self.relay.answer), (1, self.answer))


class Judge(unittest.TestCase):
    """A vault written here as the contract says, with its history, and then spoiled."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.vault = os.path.join(self.root, "vaults", run.VAULT)
        os.makedirs(self.vault)
        judge.git(self.vault, "init", "-q")
        self.expected, self.ids, self.fragments = [], [], set()
        self.write(PACKING)
        self.commit()
        self.write(WELDING)
        self.commit()

    def put(self, path, content, mode="w"):
        path = os.path.join(self.vault, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, mode) as f:
            f.write(content)

    def note(self):
        try:
            with open(os.path.join(self.vault, NOTE)) as f:
                return f.read()
        except FileNotFoundError:
            return None

    def write(self, item, lands=True, **changes):
        who, before = by(item), self.note()
        after = (before or "# Line 1\n\n## Observations\n\n") + line(item) + "\n"
        entry = {"v": 1, "id": "%012x.1" % (len(self.ids) + 1), "order": len(self.ids) + 1,
                 "author": who["id"], "credential": "ref", "vault": run.VAULT, "note": NOTE,
                 "before": before and durable.checksum(before.encode()), "after": durable.checksum(after.encode()),
                 "lines": [line(item)], "served": {"notes": []}, **changes}
        self.ids.append(entry["id"])
        self.put(".exograph/writes/2026-12/%012x.jsonl" % len(self.ids), json.dumps(entry) + "\n")
        self.put(".exograph/authors/%s.md" % who["id"],
                 "---\n%s\ncreated: %s\n---\n" % ("\n".join("%s: %s" % x for x in judge.record(who).items()), DAY))
        if lands:
            self.put(NOTE, after)
            self.expected.append((item, who, "ref", 1))

    def commit(self, ids=None, who="exograph"):
        ids = self.ids[-1:] if ids is None else ids
        judge.git(self.vault, "add", "-A")
        judge.git(self.vault, "-c", "user.name=" + who, "-c", "user.email=exograph@localhost", "commit", "-q",
                  "--allow-empty", "-m", "exograph: %d write%s\n\n%s" % (len(ids), "" if len(ids) == 1 else "s", "\n".join(
                      judge.TRAILER + i for i in ids)))

    def problems(self):
        return (judge.check_files(self.root, run.VAULT, self.expected, {DAY})
                + judge.check_history(self.root, run.VAULT, [by(x) for x in (PACKING, WELDING, run.handoff("cutting", NOTE))],
                                      fragments=self.fragments))

    def finds(self, *parts):
        found = "\n".join(self.problems())
        for part in parts:
            self.assertIn(part, found)

    def test_all_is_well(self):
        self.assertEqual(self.problems(), [])

    def test_a_write_that_stopped_is_no_problem(self):
        self.write(run.handoff("cutting", NOTE), lands=False)
        self.commit()
        self.assertEqual(self.problems(), [])

    def test_a_line_that_is_missing_or_there_twice(self):
        self.expected.append((run.handoff("cutting", NOTE), by(run.handoff("cutting", NOTE)), "ref", 1))
        self.finds("landed 0 times, not 1")
        self.expected.pop()
        self.write(WELDING)
        self.expected.pop()
        self.commit()
        self.finds("landed 2 times, not 1")

    def test_a_line_nobody_was_to_write(self):
        self.expected.pop()
        self.finds("a line nobody was to write")

    def test_a_write_that_replaced_another(self):
        self.put(NOTE, self.note().replace(line(PACKING) + "\n", ""))
        self.commit([])
        self.finds("the log does not account for a note", "as no logged write left it")

    def test_attribution(self):
        item = run.handoff("cutting", NOTE)
        self.write(item, credential="another")
        self.commit()
        self.finds("and credential another")
        self.put(".exograph/authors/%s.md" % by(item)["id"], "---\ntype: author\n---\n")
        self.finds("its author record is")

    def test_what_was_read_elsewhere(self):
        private = {"vault": "person/alice", "path": "notes/worry.md", "checksum": "x"}
        self.write(run.handoff("cutting", NOTE), served={"notes": [private], "redacted": 0})
        self.commit()
        self.finds("names ['notes/worry.md'] of other vaults")

    def test_what_was_read_elsewhere_and_not_logged_there(self):
        self.write(run.handoff("cutting", NOTE), served={"notes": [], "redacted": 1})
        self.commit()
        self.finds("counts 1, and their logs have 0")

    def test_what_was_read_and_never_was_so(self):
        old = {"vault": run.VAULT, "path": NOTE, "checksum": durable.checksum(self.note().encode())}
        self.write(run.handoff("cutting", NOTE), served={"notes": [old]})
        self.commit()
        self.assertEqual(self.problems(), [])
        self.write(run.handoff("cutting", NOTE, "more"), served={"notes": [dict(old, checksum="x")]})
        self.commit()
        self.finds("was served %s of %s at x, which it never was" % (NOTE, run.VAULT))

    def test_a_line_that_comes_after_its_log_entry(self):
        text = self.note()
        self.write(run.handoff("cutting", NOTE))
        whole = self.note()
        self.put(NOTE, text)
        self.commit()
        self.put(NOTE, whole)
        self.commit([])
        self.finds("%s has the writes ['%s'], which an earlier commit logged" % (NOTE, self.ids[-1]))

    def test_strange_files_beside_the_notes(self):
        record = ".exograph/authors/%s.md" % by(WELDING)["id"]
        with open(os.path.join(self.vault, record)) as f:
            good = f.read()
        log = ".exograph/writes/2026-12/%012x.jsonl"
        with open(os.path.join(self.vault, log % 1)) as f:
            entry = f.read()
        for path, content, what in (
                (".exograph/authors/private-backup.md", "x", "no write made it"),
                (".exograph/authors/0123abcd.md", good, "not the record of a worker"),
                (record, good + "And more.\n", "not the record of a worker"),
                (record, good.replace("created: ", "made: "), "not the record of a worker"),
                (record, good.replace("created: %s\n" % DAY, ""), "not the record of a worker"),
                (".exograph/writes/more.jsonl", "", "no write made it"),
                (log % 9, entry, "not of its session"),
                (log % 9, '{"id": "00', "not of its session")):
            with self.subTest(path=path, what=what):
                self.put(path, content)
                self.commit([])
                self.finds("%s: " % path, what)
                judge.git(self.vault, "reset", "-q", "--hard", "HEAD~1")
        self.put(log % 9, '{"id": "00')
        self.commit([])
        self.fragments = {'{"id": "00'}
        self.assertEqual(self.problems(), [])

    def test_a_file_no_write_made(self):
        self.put("handoffs/unexpected.md", self.note())
        self.commit([])
        os.remove(os.path.join(self.vault, "handoffs/unexpected.md"))
        self.commit([])
        self.finds("it has handoffs/unexpected.md, which no write made")

    def test_a_commit_without_the_author(self):
        item = run.handoff("cutting", NOTE)
        self.write(item)
        path = os.path.join(self.vault, ".exograph/authors/%s.md" % by(item)["id"])
        with open(path) as f:
            record = f.read()
        os.remove(path)
        self.commit()
        self.put(".exograph/authors/%s.md" % by(item)["id"], record)
        self.commit([])
        self.finds("and no record of its author")

    def test_the_order(self):
        self.write(run.handoff("cutting", NOTE), order=2)
        self.finds("the write order is")

    def test_a_history_that_is_behind_or_wrong(self):
        self.write(run.handoff("cutting", NOTE))
        self.finds("the last commit is not what is on disk")
        self.commit([])
        self.finds("it names the writes []")

    def test_a_history_that_went_back_or_was_made_anew(self):
        whole, old = self.note(), judge.head(self.root, run.VAULT)
        self.assertEqual(judge.check_kept(self.root, run.VAULT, old), [])
        self.put(NOTE, whole.replace(line(WELDING) + "\n", ""))
        self.commit([])
        self.put(NOTE, whole)
        self.commit([])
        self.finds("it takes something away from " + NOTE)
        # A new history beside the old one, whose commits are still in the repository.
        env = ("-c", "user.name=exograph", "-c", "user.email=exograph@localhost")
        anew = judge.git(self.vault, *env, "commit-tree", "HEAD^{tree}", "-m", "anew").decode().strip()
        judge.git(self.vault, "update-ref", "HEAD", anew)
        self.assertEqual(len(judge.check_kept(self.root, run.VAULT, old)), 1)
        shutil.rmtree(os.path.join(self.vault, ".git"))
        judge.git(self.vault, "init", "-q")
        self.commit(self.ids)
        self.assertEqual(self.problems(), [])
        self.assertEqual(len(judge.check_kept(self.root, run.VAULT, old)), 1)

    def test_a_history_by_someone_else(self):
        self.write(run.handoff("cutting", NOTE))
        self.commit(who="mallory")
        self.finds("it is by mallory")

    def test_a_history_with_a_temporary_file_or_none(self):
        self.put("handoffs/.line-1.md.0123456789ab-0123456789abcdef.tmp", "half")
        self.commit([])
        self.finds("it has the temporary file")
        shutil.rmtree(os.path.join(self.vault, ".git"))
        judge.git(self.vault, "init", "-q")
        self.finds("the vault has no commit")

    def test_a_commit_with_half_a_write(self):
        text = self.note()
        self.write(run.handoff("cutting", NOTE))
        whole = self.note()
        self.put(NOTE, text + "- [fact] Cutt")
        self.commit()
        self.put(NOTE, whole)
        self.commit([])
        self.finds("as no logged write left it")

    def test_what_read_says(self):
        text = self.note()
        rows = [{"loc": {"lines": [n, n], "line_id": durable.line_id(x)}, "author": by(item), "write_id": ident}
                for n, x in enumerate(text.split("\n"), 1) for item, ident in ((PACKING, self.ids[0]), (WELDING, self.ids[1]))
                if x == line(item)]
        body = {"text": text, "loc": {"checksum": durable.checksum(text.encode())}, "lines": rows}

        def said(body):
            return judge.check_read(self.root, run.VAULT, NOTE, body) + judge.check_authors(NOTE, body, self.expected)
        self.assertEqual(said(body), [])
        for spoil in (lambda b: b.update(text="x"), lambda b: b["lines"].pop(),
                      lambda b: b["lines"][0].update(write_id=self.ids[1]),
                      lambda b: b["lines"][0]["author"].update(identity_trust="local")):
            other = copy.deepcopy(body)
            spoil(other)
            self.assertTrue(said(other))
        self.assertTrue(said(None))


if __name__ == "__main__":
    unittest.main()
