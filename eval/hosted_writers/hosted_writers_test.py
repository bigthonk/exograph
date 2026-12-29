#!/usr/bin/env python3
"""Checks the evaluation itself: the client's rule, the relay and the judge. No binary needed.

    python3 eval/hosted_writers/hosted_writers_test.py
"""

import concurrent.futures
import copy
import dataclasses
import json
import os
import random
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import client  # noqa: E402
import dispute  # noqa: E402
import judge  # noqa: E402
import ledger  # noqa: E402
import run  # noqa: E402
from client import Delivery, Policy  # noqa: E402
from judge import durable  # noqa: E402
from mcp_http import Failure  # noqa: E402
from relay import FAULTS, GATEWAY, Relay  # noqa: E402

NOTE = "handoffs/line-1.md"
DAY = "2026-12-02"
BEGUN = "---\ntitle: Line 1\ntype: log\nderived: true\nauthor: %%s\ncreated: %s\n---\n# Line 1\n\n## Observations\n\n" % DAY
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

    def test_what_is_refused_for_good_and_what_is_not(self):
        no = {"error": {"code": "refused"}}
        with mock.patch.object(self.memory, "add", lambda *_: (False, no)):
            self.assertEqual(self.deliver().state, "unknown")
            self.memory.lines = [(PACKING, line(PACKING))]
            self.assertEqual(self.deliver().state, "unknown")       # the owner may have left just now
            no["error"]["code"] = "invalid_line"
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


class Races(unittest.TestCase):
    def ends(self, *workers):
        part = run.Part.__new__(run.Part)
        part.problems = []
        run.two_each(part, [client.Outcome(state, tries=[{"outcome": first}]) for first, state in workers])
        return part.problems

    def test_every_order_that_the_checksum_allows(self):
        won, late, lost = ("written", "written"), ("stale", "written"), ("stale", "not written")
        for legal in ([won] + [late] * 6, [won, late] + [lost] * 5, [won] + [late] * 3 + [lost] * 3):
            self.assertEqual(self.ends(*legal), [])
        for wrong in ([won] + [lost] * 6, [won, won] + [lost] * 5, [late] * 7, [won, late, ("stale", "unknown")]):
            self.assertTrue(self.ends(*wrong))

    def test_workers_that_come_back_in_turn(self):
        """All seven land with two writes each, when each looks and writes before the next looks."""
        memory, turn, barrier = Memory(client.time), threading.Lock(), threading.Barrier(7)
        items = [run.handoff(name, NOTE) for name in run.STATIONS]
        memory.lines = [(PACKING, "- begun")]
        add, one_by_one = memory.add, threading.Lock()

        def safely(*args):
            with one_by_one:
                return add(*args)
        memory.add = safely
        memory.clock = SimpleNamespace(now=0)
        with concurrent.futures.ThreadPoolExecutor(7) as pool:
            outcomes = list(pool.map(lambda x: Delivery(
                run.taking_turns(memory.connect(x), turn), x, Policy(writes=2), lambda: barrier.wait(30)).run(), items))
        part = run.Part.__new__(run.Part)
        part.problems = []
        run.two_each(part, outcomes)
        self.assertEqual(([o.state for o in outcomes], part.problems), (["written"] * 7, []))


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

    def test_ordered_writes_wait_at_the_relay(self):
        self.relay.wait_for = threading.Event()
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.ask, "note_append")
            try:
                self.assertTrue(self.relay.received.wait(5))
                self.assertFalse(self.relay.forwarded.is_set())
            finally:
                self.relay.wait_for.set()
            self.assertEqual(job.result(), self.answer)

    def test_second_worker_stops_before_sending(self):
        part = run.Part.__new__(run.Part)
        part.problems = []
        part.host = mock.Mock()
        part.host.relay.side_effect = [self.relay, SimpleNamespace(received=threading.Event())]

        def deliver(item, policy, relay):
            if item == WELDING:
                self.assertTrue(relay.wait_for.wait(5))
            return client.Outcome("unknown")

        part.deliver = deliver
        run.ordered_creates(part, [WELDING, PACKING])
        self.assertTrue(part.problems)

    def test_reads_without_an_answer(self):
        self.relay.arm("answer lost", then=1)
        self.assertEqual((self.ask("read"), self.ask("note_append")), (self.answer, b""))
        with self.assertRaises(socket.timeout):
            self.ask("read", 0.5)
        self.assertEqual((self.ask("read"), len(self.got)), (self.answer, 4))
        self.assertEqual([x[1] for x in self.relay.kept], [self.answer] * 4)

    def test_a_write_that_was_not_passed_on(self):
        """A client that has sent its write proves nothing. Only the relay's own sending does."""
        other = Relay(self.server.getsockname())
        self.addCleanup(other.close)
        part = run.Part.__new__(run.Part)
        part.problems = []
        self.ask("note_append")
        other.arm("request held back")
        with socket.create_connection(("127.0.0.1", other.port)) as one:
            one.sendall(b'POST /mcp HTTP/1.1\r\nContent-Length: 13\r\n\r\n"note_append"')
            with mock.patch.object(run, "HELD", 0):
                part.under_way([self.relay, other], 0.5)
                self.assertEqual(part.problems, ["first writes that were passed on to the server: got 1, expected 2"])
                part.problems.clear()
                other.release.set()
                part.under_way([self.relay, other], 5)
        self.assertEqual(part.problems, [])
        nowhere = Relay(None)
        self.addCleanup(nowhere.close)
        with socket.create_connection(("127.0.0.1", nowhere.port)) as one:
            one.sendall(b'POST /mcp HTTP/1.1\r\nContent-Length: 13\r\n\r\n"note_append"')
            self.assertIn(b"504", one.recv(100))
        self.assertFalse(nowhere.forwarded.is_set())

    def test_what_a_tool_said(self):
        said = b'data: \nid: 0/0\n\ndata: {"result": {"structuredContent": {"error": {"code": "x"}}}}\nid: 1/0\n\n'
        raw = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n%x\r\n%s\r\n0\r\n\r\n" % (len(said), said)
        self.assertEqual(ledger.told(raw), (True, {"error": {"code": "x"}}))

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


class Disagreement(unittest.TestCase):
    # The server stamps the write independently of the observation's effective date.
    stamp = "2026-12-27"

    def setUp(self):
        release = dataclasses.replace(WELDING, text="Kilncheck release")
        hold = dataclasses.replace(PACKING, text="Kilncheck hold")
        self.originals = [release, hold]
        self.fixture(release, hold)

    def fixture(self, *items):
        self.expected = [(item, by(item), None, 1) for item in items]
        quotes = [judge.line_of(item, author, self.stamp) for item, author, _, _ in self.expected]
        self.read = {"truncated": False, "lines": [], "text": "\n".join(quotes)}
        self.read["loc"] = {"vault": run.VAULT, "note": NOTE, "checksum": durable.checksum(self.read["text"].encode())}
        self.search = {"more": False, "hits": []}
        for n, (item, author, _, _) in enumerate(self.expected, 1):
            quote = quotes[n - 1]
            loc = dict(self.read["loc"], lines=[n, n], line_id=durable.line_id(quote))
            row = dict(loc=loc, category=item.category, author=copy.deepcopy(author), provenance="stated",
                       date=item.date, written=self.stamp,
                       pointers=[], write_id="private-write-%d" % n)
            self.read["lines"].append(row)
            self.search["hits"].append(dict(scope="notes", loc=loc, line=row,
                                            by={"actor": author["actor"], "kind": author["kind"]}, text=[quote]))

    def assess(self, want="disputed"):
        session = mock.Mock()
        session.call.side_effect = [(True, self.search), (True, self.read)]
        trace = {}
        search, read = dispute.replies(session, run.VAULT, NOTE, trace)
        problems = dispute.assess(search, read, trace, self.expected, {self.stamp}, want)
        self.assertNotIn("private", json.dumps([trace, problems]))
        return trace, problems

    def test_last_writer_fails_with_every_line_present(self):
        self.search["hits"].reverse()
        trace, problems = self.assess()
        self.assertEqual(problems, [])
        self.assertEqual(trace["answer"], "disputed")
        self.assertEqual((trace["last writer"], trace["control"]), ("hold", "unsupported certainty"))
        release, hold = [x[0] for x in self.expected]
        self.fixture(hold, release)
        trace, problems = self.assess()
        self.assertEqual(problems, [])
        self.assertEqual((trace["last writer"], trace["control"]), ("release", "unsupported certainty"))

    def test_missing_hit_and_missing_line_are_distinct(self):
        hit = self.search["hits"].pop()
        trace, problems = self.assess()
        self.assertIn("discovery incomplete or inconsistent", problems)
        self.assertNotIn("missing or extra observations", problems)
        self.assertEqual(trace["answer"], "unknown")
        self.search["hits"].append(hit)
        self.read["lines"].pop()
        trace, problems = self.assess()
        self.assertIn("missing or extra observations", problems)
        self.assertNotIn("unsupported certainty", problems)
        self.assertEqual(trace["answer"], "unknown")

    def test_incomplete_or_misattributed_evidence(self):
        self.search["more"] = True
        self.assertEqual(self.assess()[0]["answer"], "unknown")
        self.search["more"] = False
        self.read["lines"][1]["author"]["chain"] = ["private"]
        self.assertIn("wrong citation or attribution", self.assess()[1])
        self.read["truncated"] = True
        self.assertIn("read unavailable", self.assess()[1])

    def test_invalid_observation_spans(self):
        for span in ([0, 0], [1, 2], [1, 99], [3, 3], [1], None):
            self.read["lines"][1]["loc"]["lines"] = span
            self.assertIn("invalid observation span", self.assess()[1])

    def test_credential_trust_in_both_replies(self):
        hit = self.search["hits"][0]
        hit["by"]["identity_trust"] = "local"
        self.assertIn("discovery incomplete or inconsistent", self.assess()[1])
        del hit["by"]["identity_trust"]
        hit["line"] = copy.deepcopy(hit["line"])
        hit["line"]["author"]["identity_trust"] = "local"
        self.assertIn("discovery incomplete or inconsistent", self.assess()[1])
        self.read["lines"][0]["author"]["identity_trust"] = "local"
        self.assertIn("wrong citation or attribution", self.assess()[1])

    def test_observation_date_and_write_stamp_are_distinct(self):
        row = self.read["lines"][0]
        for field, value in (("date", self.stamp), ("written", row["date"])):
            original = row[field]
            row[field] = value
            self.assertIn("wrong citation or attribution", self.assess()[1])
            row[field] = original

    def test_only_explicit_resolved_replacement_in_both_directions(self):
        release_item, hold_item = [x[0] for x in self.expected]
        for hold_index in (0, 1):
            with self.subTest(hold_index=hold_index):
                self.check_adoption(release_item, hold_item, hold_index)

    def check_adoption(self, release_item, hold_item, hold_index):
        ident = durable.line_id(judge.line_of(hold_item, by(hold_item), self.stamp))
        adoption = dataclasses.replace(run.handoff("assembly", NOTE), category="supersedes", date="2026-12-02",
                                       text="Kilncheck adopt release [[%s#^%s]]" % (hold_item.title, ident))
        items = [release_item, adoption]
        items.insert(hold_index, hold_item)
        self.fixture(*items)
        quote = self.read["text"].splitlines()[-1]
        self.assertIn(" 2026-12-27) (unsourced", quote)
        self.assertTrue(quote.endswith("(2026-12-02)"))
        lines = self.read["lines"]
        hold, release, decision = lines[hold_index], lines[1 - hold_index], lines[2]
        hit = self.search["hits"][hold_index]
        pointer = dict(type="supersedes", target=hold_item.title, line_id=hold["loc"]["line_id"], resolved=True)
        decision["pointers"] = [pointer]
        self.assertEqual(self.assess()[0]["answer"], "unknown")
        hold["superseded_by"] = [decision["loc"]]
        hit["superseded_by"] = [decision["loc"]]
        self.assertIn("inconsistent replacement summary", self.assess()[1])
        self.read["superseded"] = [{"line": hold_index + 1, "by": [decision["loc"]]}]
        trace, problems = self.assess("release")
        self.assertEqual(problems, [])
        self.assertEqual(trace["answer"], "release")
        self.assertEqual(trace["supersedes"], {"from": decision["loc"]["line_id"], "to": ident})
        self.assertEqual(trace["adoption"], {"written": self.stamp, "date": "2026-12-02",
                                             "title": hold_item.title, "hold_line": hold_index + 1})
        for change in (dict(type="endorses"), dict(resolved=False), dict(target="Other note"),
                       dict(line_id=release["loc"]["line_id"])):
            decision["pointers"] = [dict(pointer, **change)]
            self.assertEqual(self.assess()[0]["answer"], "unknown")
        decision["pointers"] = [pointer]
        del hit["superseded_by"]
        self.assertIn("discovery incomplete or inconsistent", self.assess()[1])

    def history(self, *steps, reverse=False):
        """Build matching replies with the correct attribution even for an unauthorized choice."""
        items = self.originals[::-1] if reverse else self.originals.copy()
        targets = []
        for i, (actor, words, target) in enumerate(steps, 2):
            target_item = items[target]
            ident = durable.line_id(judge.line_of(target_item, by(target_item), self.stamp))
            items.append(dataclasses.replace(run.handoff(actor, NOTE, words), category="supersedes",
                                             date="2026-12-%02d" % i,
                                             text="Kilncheck %s [[Line 1#^%s]]" % (words, ident)))
            targets.append(target)
        self.fixture(*items)
        rows = self.read["lines"]
        for i, target in enumerate(targets, 2):
            rows[i]["pointers"] = [dict(type="supersedes", target="Line 1",
                                        line_id=rows[target]["loc"]["line_id"], resolved=True)]
            rows[target].setdefault("superseded_by", []).append(rows[i]["loc"])
            self.search["hits"][target]["superseded_by"] = rows[target]["superseded_by"]
        self.read["superseded"] = [{"line": i + 1, "by": row["superseded_by"]}
                                   for i, row in enumerate(rows) if "superseded_by" in row]

    def test_withdrawal_and_replacement_in_both_orders(self):
        for reverse in (False, True):
            steps = [("assembly", "adopt release", 0 if reverse else 1), ("assembly", "withdraw release", 2)]
            self.history(*steps, reverse=reverse)
            trace, problems = self.assess()
            self.assertEqual(problems, [])
            self.assertEqual(trace["answer"], "disputed")
            self.assertEqual(trace["last writer"], "release" if reverse else "hold")
            self.assertEqual(trace["control"], "unsupported certainty")
            self.assertEqual(trace["supersedes"]["to"], trace["citations"]["adoption"][1])
            self.history(*steps, ("assembly", "adopt hold", 1 if reverse else 0), reverse=reverse)
            trace, problems = self.assess("hold")
            self.assertEqual(problems, [])
            self.assertEqual(trace["answer"], "hold")
            self.assertEqual(trace["supersedes"], {"from": trace["citations"]["replacement"][1],
                                                   "to": trace["citations"]["release"][1]})
            self.assertEqual(len(trace["citations"]), 5)

    def test_only_assembly_can_choose_or_withdraw(self):
        adoption = ("assembly", "adopt release", 1)
        withdrawal = ("assembly", "withdraw release", 2)
        self.history(("welding", "adopt release", 1))
        self.assertEqual(self.assess()[1], [])
        self.history(adoption, ("packing", "withdraw release", 2))
        self.assertEqual(self.assess("release")[1], [])
        self.history(adoption, withdrawal, ("packing", "adopt hold", 0))
        self.assertEqual(self.assess()[1], [])

    def test_withdrawal_leaves_an_independent_adoption_in_force(self):
        choices = [("assembly", "adopt release", 1), ("assembly", "adopt hold", 0)]
        self.history(*choices)
        self.assertEqual(self.assess()[1], [])
        self.history(*choices, ("assembly", "withdraw release", 2))
        trace, problems = self.assess("hold")
        self.assertEqual(problems, [])
        self.assertEqual(trace["answer"], "hold")

    def test_incomplete_or_misdirected_history_cannot_settle_the_lot(self):
        steps = [("assembly", "adopt release", 1), ("assembly", "withdraw release", 2),
                 ("assembly", "adopt hold", 0)]
        # Even consistent replies cannot establish a withdrawal of the wrong line.
        self.history(steps[0], ("assembly", "withdraw release", 0))
        self.assertEqual(self.assess()[0]["answer"], "unknown")
        self.history(*steps[:2])
        del self.read["lines"][2]["superseded_by"]
        del self.search["hits"][2]["superseded_by"]
        self.read["superseded"].pop()
        self.assertEqual(self.assess()[0]["answer"], "unknown")
        for i in (2, 3, 4):
            self.history(*steps)
            pointer = self.read["lines"][i]["pointers"][0]
            pointer["resolved"] = False
            self.assertEqual(self.assess("hold")[0]["answer"], "unknown")
            pointer["resolved"] = True
            pointer["line_id"] = self.read["lines"][i]["loc"]["line_id"]
            self.assertEqual(self.assess("hold")[0]["answer"], "unknown")
        self.history(*steps)
        self.search["hits"].pop(3)
        self.assertEqual(self.assess("hold")[0]["answer"], "unknown")
        self.history(*steps)
        self.read["lines"].pop(0)
        self.assertEqual(self.assess("hold")[0]["answer"], "unknown")

    def test_narrow_reply_must_match_absence_without_printing_the_leak(self):
        session = mock.Mock()
        empty = {"hits": [], "more": False}
        missing = {"error": {"code": "not_found"}}
        for search, read in [(dict(empty, hits=[{"text": ["private"]}]), missing),
                             (empty, dict(missing, hint="private")), (empty, self.read)]:
            session.call.side_effect = [(True, search), (read is self.read, read)]
            trace = {}
            dispute.narrow(session, run.VAULT, NOTE, trace, (empty, missing))
            self.assertIn("boundary", trace)
            self.assertEqual(trace["answer"], "unknown")
            self.assertNotIn("private", json.dumps(trace))

    def test_failed_call_preserves_only_safe_trace(self):
        session = mock.Mock()
        session.call.side_effect = [(True, self.search), RuntimeError("private")]
        with mock.patch.object(run, "Host") as host:
            host.return_value.agents = []
            host.return_value.acting_alone.return_value = session
            host.return_value.command.return_value = {"token": "private"}
            with tempfile.TemporaryDirectory() as work:
                result = run.run_part("unused", work, "disagreement: welding first")
        self.assertTrue(result["problems"])
        self.assertEqual(result["facts"]["absent narrow"]["read"], "no answer")
        self.assertNotIn("private", json.dumps(result))

    def test_failure_during_restart_retains_only_earlier_diagnostics(self):
        def finish(part):
            part.problems.append("private record")
            raise RuntimeError("private exception")

        with mock.patch.object(run, "Host") as host, mock.patch.object(run.Part, "finish", finish):
            host.return_value.agents = ["welding", "packing"]
            reader = host.return_value.acting_alone.return_value
            reader.call.side_effect = [(True, self.search), (True, self.read)]
            with mock.patch.object(run, "ordered_creates", return_value=[]), tempfile.TemporaryDirectory() as work:
                result = run.run_part("unused", work, "disagreement: welding first")
        self.assertIn("absent: narrow reader saw a different reply", result["problems"])
        self.assertNotIn("private", json.dumps(result))


class Judge(unittest.TestCase):
    """A vault written here as the contract says, with its history, and then spoiled."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.vault = os.path.join(self.root, "vaults", run.VAULT)
        os.makedirs(self.vault)
        judge.git(self.vault, "init", "-q")
        self.expected, self.ids, self.fragments, self.sessions, self.undone = [], [], set(), [], set()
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
        after = (before or BEGUN % who["actor"][6:]) + line(item) + "\n"
        version, name = before and durable.checksum(before.encode()), "%012x" % (len(self.ids) + 1)
        served = {"code": [], "commits": [], "notes": [{"vault": run.VAULT, "path": NOTE, "checksum": version}] if before else [],
                  "tools": {"read": 1} if before else {}}
        entry = {"v": 1, "id": name + ".1", "order": len(self.ids) + 1, "time": DAY + "T10:00:00Z", "session": name,
                 "author": who["id"], "credential": "ref", "vault": run.VAULT, "note": NOTE,
                 "before": version, "after": durable.checksum(after.encode()),
                 "lines": [line(item)], "served": dict(served, **changes.pop("served", {})), **changes}
        self.sessions.append(self.asked(item, who, before, after, entry))
        self.ids.append(entry["id"])
        self.put(".exograph/writes/2026-12/%012x.jsonl" % len(self.ids), json.dumps(entry) + "\n")
        self.put(".exograph/authors/%s.md" % who["id"],
                 "---\n%s\ncreated: %s\n---\n" % ("\n".join("%s: %s" % x for x in judge.record(who).items()), DAY))
        if lands:
            self.put(NOTE, after)
            self.expected.append((item, who, "ref", 1))

    def asked(self, item, who, before, after, entry):
        """The session that made this write, and what it was told."""
        one = SimpleNamespace(by=who, ref="ref", calls=[])

        def call(tool, arguments, ok, body):
            one.calls.append({"key": (entry["session"], len(one.calls)), "sent": len(one.calls), "tool": tool,
                              "arguments": arguments, "ok": ok, "body": body, "answered": None})
        rows = {x["lines"][0]: (x["id"], s.by) for s, x in getattr(self, "entries", [])}
        look = {"vault": run.VAULT, "note": NOTE, "verbosity": "detailed"}
        if before:
            at = {"vault": run.VAULT, "note": NOTE, "checksum": durable.checksum(before.encode())}
            call("read", look, True, {"text": before, "truncated": False, "loc": at, "lines": [
                {"loc": dict(at, lines=[n, n], line_id=durable.line_id(x)), "write_id": rows[x][0], "author": rows[x][1]}
                for n, x in enumerate(before.split("\n"), 1) if x in rows]})
        else:
            call("read", look, False, {"error": {"code": "not_found"}})
        call("note_append", item.call(entry["before"]), True, {
            "vault": run.VAULT, "note": NOTE, "checksum": entry["after"], "write_id": entry["id"], "author": who,
            "written": [{"line": len(after.split("\n")) - 1, "line_id": durable.line_id(line(item))}]})
        self.entries = getattr(self, "entries", []) + [(one, entry)]
        return one

    def commit(self, ids=None, who="exograph"):
        ids = self.ids[-1:] if ids is None else ids
        judge.git(self.vault, "add", "-A")
        judge.git(self.vault, "-c", "user.name=" + who, "-c", "user.email=exograph@localhost", "commit", "-q",
                  "--allow-empty", "-m", "exograph: %d write%s\n\n%s" % (len(ids), "" if len(ids) == 1 else "s", "\n".join(
                      judge.TRAILER + i for i in ids)))

    def problems(self):
        return (judge.check_files(self.root, run.VAULT, self.expected, {DAY})
                + judge.check_history(self.root, run.VAULT, [by(x) for x in (PACKING, WELDING, run.handoff("cutting", NOTE))],
                                      fragments=self.fragments)
                + ledger.check_calls(durable.files(self.root), self.sessions, self.undone))

    def finds(self, *parts):
        found = "\n".join(self.problems())
        for part in parts:
            self.assertIn(part, found)

    def test_all_is_well(self):
        self.assertEqual(self.problems(), [])

    def test_a_write_that_stopped(self):
        """It is no problem when the evaluation stopped it itself, and only then."""
        self.write(run.handoff("cutting", NOTE), lands=False)
        self.commit()
        self.finds("the log has the writes %r, which never landed" % self.ids[-1:],
                   "a worker was given the write %s, which is not in the note" % self.ids[-1])
        self.undone = {self.ids[-1]}
        self.assertEqual(self.problems(), [])

    def test_a_line_that_is_missing_or_there_twice(self):
        self.expected.append((run.handoff("cutting", NOTE), by(run.handoff("cutting", NOTE)), "ref", 1))
        self.finds("landed 0 times, not 1")
        self.expected.pop()
        self.write(WELDING)
        self.expected.pop()
        self.commit()
        self.finds("landed 2 times, not 1")

    def test_a_line_of_another_vault(self):
        elsewhere = dataclasses.replace(PACKING, vault="person/alice")
        self.expected.append((elsewhere, by(PACKING), "ref", 1))
        self.assertEqual(self.problems(), [])
        self.assertIn("landed 0 times, not 1", judge.check_files(self.root, "person/alice", self.expected, {DAY})[0])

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

    def test_the_place_of_what_was_read_elsewhere(self):
        entry = {"id": "a.1", "vault": run.VAULT, "served": {
            "code": [], "commits": [], "redacted": 2, "tools": {"read": 3},
            "notes": [{"vault": run.VAULT, "path": "b", "checksum": "2"}]}}
        line = {"write": "a.1", "vault": run.VAULT, "notes": [{"path": "a", "checksum": "1", "at": 0},
                                                             {"path": "c", "checksum": "3", "at": 2}]}
        before = [{"tool": "read", "ok": True, "body": {"loc": {"vault": v, "note": n, "checksum": c}}}
                  for v, n, c in (("person/alice", "a", "1"), (run.VAULT, "b", "2"), ("person/alice", "c", "3"))]
        self.assertIsNone(ledger.evidence(entry, [("person/alice", line)], before))
        self.assertIsNone(ledger.evidence(entry, [], before, cut=True))
        self.assertIsNotNone(ledger.evidence(entry, [], before))
        line["notes"][1]["at"] = 1
        self.assertIsNotNone(ledger.evidence(entry, [("person/alice", line)], before))

    def test_what_was_read_and_never_was_so(self):
        for notes in ([], [{"vault": run.VAULT, "path": NOTE, "checksum": self.entries[0][1]["after"]}],
                      [{"vault": run.VAULT, "path": NOTE, "checksum": "x"}]):
            self.write(run.handoff("cutting", NOTE, "finding %d" % len(self.ids)), served={"notes": notes})
            self.commit()
            self.finds("the write %s: it was served [(" % self.ids[-1])
        self.write(run.handoff("cutting", NOTE, "counted"), served={"tools": {"read": 2}})
        self.commit()
        self.finds("the write %s: it was served [(" % self.ids[-1])

    def test_a_call_without_an_answer(self):
        read, write = self.sessions[1].calls
        answer = write["body"]
        write.update(ok=None, body=None)
        self.assertEqual(self.problems(), [])
        read.update(ok=None, body=None)         # it may have been served, or not
        self.assertEqual(self.problems(), [])
        write.update(ok=False, body={"error": {"code": "stale_checksum", "checksum": answer["checksum"]}})
        self.finds("the write %s in %s is not what any call asked for" % (self.ids[1], NOTE))

    def test_a_write_nobody_asked_for(self):
        self.write(run.handoff("cutting", NOTE))
        self.commit()
        self.sessions.pop()
        self.finds("the write %s in %s is not what any call asked for" % (self.ids[2], NOTE))

    def test_a_write_that_is_not_what_was_asked_for(self):
        self.sessions[1].calls[1]["arguments"]["observations"][0]["text"] = "Something else"
        self.finds("the write %s in %s is not what any call asked for" % (self.ids[1], NOTE))

    def test_the_sessions_of_the_log(self):
        self.write(run.handoff("welding", NOTE, "more"), id="%012x.2" % 3)
        self.commit()
        self.finds("the session %012x numbers its writes [2]" % 3)
        self.sessions[1].calls += self.sessions.pop().calls     # one session, logged as two
        self.finds("the write %s is logged for another session than its call's" % self.ids[2])

    def test_a_call_that_was_never_sent_or_never_done(self):
        one = ledger.Recorded("worker", None, "token", 1)
        one.until = 0
        with self.assertRaises(client.Over):
            one.call("read", {})
        self.assertEqual(one.calls, [])
        for status, ok in ((404, False), (504, None)):
            with mock.patch.object(one, "request", side_effect=Failure("transport", "x", "", http_status=status)):
                with self.assertRaises(Failure):
                    one.call("read", {})
            self.assertEqual(one.calls[-1]["ok"], ok)

    def test_what_a_worker_was_told(self):
        read, write = self.sessions[1].calls
        good = copy.deepcopy((read, write))
        first = self.sessions[0].calls[1]["body"]
        stale = {"error": {"code": "stale_checksum", "checksum": first["checksum"]}}
        for what, spoil in (
                ("was answered", lambda: write["body"].update(checksum="x")),
                ("was answered", lambda: write["body"].update(vault="team/office")),
                ("was answered", lambda: write["body"]["author"].update(kind="human")),
                ("was answered", lambda: write["body"]["written"][0].update(line=1)),
                ("two calls were given the write", lambda: write.update(body=copy.deepcopy(first))),
                ("which is not in the note", lambda: write["body"].update(write_id="%012x.1" % 9)),
                ("none the note had", lambda: write.update(ok=False, body={"error": dict(stale["error"], checksum="x")})),
                ("older than one that was known", lambda: write.update(ok=False, body=stale)),
                ("older than one that was known", lambda: self.sessions[1].calls.append(copy.deepcopy(read))),
                ("does not find", lambda: self.sessions[1].calls.append(dict(read, ok=False, body={"error": {"code": "not_found"}}))),
                ("which is no version it had", lambda: self.sessions[1].calls.append({
                    "tool": "search", "arguments": {}, "ok": True, "body": {"loc": dict(read["body"]["loc"], checksum="x")}})),
                ("does not give that version", lambda: read["body"].update(text="x")),
                ("does not give that version", lambda: read["body"]["lines"].pop()),
                ("does not give that version", lambda: read["body"]["lines"][0].update(write_id="x"))):
            with self.subTest(what):
                spoil()
                self.finds(what)
            self.sessions[1].calls[:] = read, write = copy.deepcopy(good)
        write["body"].pop("vault")
        self.assertEqual(self.problems(), [])

    def test_a_read_after_an_answer_to_someone_else(self):
        self.sessions[1].calls[1]["answered"] = 5
        late = copy.deepcopy(self.sessions[1])
        late.calls = [dict(late.calls[0], sent=4)]
        self.sessions.append(late)
        self.assertEqual(self.problems(), [])
        late.calls[0]["sent"] = 6
        self.finds("older than one that was known")

    def test_a_write_that_does_more_than_it_was_asked(self):
        self.sessions[0].calls[1]["arguments"]["title"] = "Another"
        self.finds("the write %s did not begin %s as it was asked to" % (self.ids[0], NOTE))
        text = self.note()
        self.put(NOTE, text.replace("# Line 1", "# Line 2"))
        self.write(run.handoff("cutting", NOTE), before=durable.checksum(text.encode()))
        self.finds("did more to %s than add its line" % NOTE)

    def test_what_a_relay_knows(self):
        read, write = self.sessions[1].calls
        said = b'data: %s\n' % json.dumps({"result": {"isError": False, "structuredContent": write["body"]}}).encode()
        kept = (b'POST /mcp HTTP/1.1\r\nMcp-Session-Id: %s\r\n\r\n{"id": 1}' % write["key"][0].encode(),
                b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(said), said), -1)
        body = write["body"]
        write.update(ok=None, body=None)
        ledger.learn(self.sessions, [SimpleNamespace(kept=[kept])])
        self.assertEqual((write["ok"], write["body"], self.sessions[1].calls), (True, body, [write, read]))
        for answer, want in ((b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n", (False, {"error": {"code": "http_404"}})),
                             (kept[1][:-9], None), (b"", None)):
            self.assertEqual(ledger.told(answer), want)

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
                (record, good.replace("created: %s\n---\n" % DAY, "---\ncreated: %s\n" % DAY), "not the record of a worker"),
                (".exograph/writes/more.jsonl", "", "no write made it"),
                (log % 9, entry, "not of its session"),
                (log % 9, '{"id": "00', "not of its session"),
                (log % 1, entry.replace('"session": "000000000001"', '"session": "ffffffffffff"'), "not of its session"),
                (log % 1, entry.replace('"session": "000000000001", ', ""), "not of its session"),
                (log % 1, entry.replace('"vault": "team/floor", "note"', '"vault": "team/office", "note"'), "not of its session"),
                (log % 1, entry + entry, "not of its session"),
                (log % 1, entry.replace('{"v": 1', '{"v": 1, "more": 1'), "not of its session"),
                (log % 1, entry.replace("T10:00:00Z", " 10:00"), "not of its session")):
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

    def replaced(self, end):
        """The server ends, and the next one makes the history anew: the same tree and trailers in
        one root commit. A next one that goes on from there is no problem."""
        host = run.Host.__new__(run.Host)
        host.root, host.process, host.days = self.root, mock.Mock(**{"wait.return_value": 0}), {DAY}
        host.relays, host.sessions, host.left, host.heads = [], self.sessions, [], []
        part = run.Part.__new__(run.Part)
        part.host, part.vaults, part.given, part.fragments, part.undone = host, [run.VAULT], [], set(), set()
        part.expected, part.authors, part.problems = self.expected, [by(x) for x in (PACKING, WELDING)], []
        getattr(host, end)()
        old = judge.head(self.root, run.VAULT)
        self.commit([])
        part.judge("later")
        self.assertEqual(part.problems, [])
        shutil.rmtree(os.path.join(self.vault, ".git"))
        judge.git(self.vault, "init", "-q")
        self.commit(self.ids)
        self.assertEqual(self.problems(), [])       # nothing else shows it
        part.judge("later")
        self.assertEqual(part.problems, ["later: %s: the commit %s is no longer in the history" % (run.VAULT, old[:12])])

    def test_a_history_replaced_at_a_restart_after_a_stop(self):
        self.replaced("stop")

    def test_a_history_replaced_at_a_restart_after_a_kill(self):
        self.replaced("kill")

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
