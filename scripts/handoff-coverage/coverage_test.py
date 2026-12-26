"""Answers a real root gives rarely, played by a small fake. rehearse.py uses a real server."""

import contextlib
import copy
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import coverage

ALICE, BOB = "person:alice", "person:bob"
ITEM = ("team/platform", "decision.md", "a" * 12)
SUM = "sha256:" + "0" * 64
BY = {"actor": "person:alice", "kind": "human"}


def observation(sources=(), anchors=(), **more):
    loc = dict(vault=ITEM[0], note=ITEM[1], checksum=SUM, lines=[7, 7], line_id=ITEM[2])
    return dict(loc=loc, author=BY, sources=list(sources), anchors=list(anchors), **more)


def cite(target, resolved=True):
    return {"target": target, "resolved": resolved}


class Fake:
    """`notes` maps (vault or None, name) to a location, or to an error code."""

    def __init__(self, obs, notes=(), served=(), code=()):
        self.pages = [[obs] if obs else []]
        self.notes, self.served, self.code = dict(notes), list(served), dict(code)
        self.calls, self.dies_after = [], None

    def call(self, tool, args):
        self.calls.append((tool, copy.deepcopy(args)))
        if self.dies_after is not None and len(self.calls) > self.dies_after:
            raise RuntimeError("the server closed its output")
        return self.answer(tool, args)

    def answer(self, tool, args):
        if tool == "links":
            edges = [{"kind": "evidence", "from": self.pages[-1][0]["loc"], "to": to, "depth": 1, "by": BY}
                     for to in self.served]
            return True, {"edges": edges, "more": False}, 0
        if "anchor" in args:
            found = self.code.get(args["anchor"], "not_found")
        elif args.get("note") == ITEM[1]:
            number = args.get("lines", [1])[0] - 1
            last = number + 1 == len(self.pages)
            body = {"loc": dict(vault=ITEM[0], note=ITEM[1], checksum=SUM), "text": "",
                    "lines": self.pages[number], "truncated": not last}
            return True, body if last else dict(body, next=[number + 2, 99]), 0
        else:
            found = self.notes.get((args.get("vault"), args["note"]), "not_found")
        if isinstance(found, str):
            return False, {"error": {"code": found, "message": "PRIVATE"}}, 0
        return True, {"loc": found, "text": "PRIVATE", "truncated": False}, 0


def at(vault, note, checksum=SUM):
    return dict(vault=vault, note=note, checksum=checksum)


REVIEW = {("team/platform", "Review"): at("team/platform", "sources/review.md")}


def readings(successor, departing, selection=(ITEM,)):
    @contextlib.contextmanager
    def session(binary, root, reader):
        server = {BOB: successor, ALICE: departing}[reader]
        if server is None:
            raise RuntimeError("the server closed its output")
        yield server

    with patch.object(coverage, "session", session):
        return [coverage.read_as(None, None, reader, selection) for reader in (BOB, ALICE)]


def reports(successor, departing):
    ours, theirs = readings(successor, departing)
    operator, status = coverage.operator_report(ALICE, BOB, ours, theirs)
    return coverage.successor_report(BOB, ours), operator, status


class References(unittest.TestCase):
    def state(self, *args, **more):
        ours, _ = readings(Fake(*args, **more), None)
        return ours.decisions[ITEM]

    def test_every_state(self):
        obs = observation([cite("Review")])
        for found, want in [(at("team/platform", "sources/review.md"), "opens"),
                            (at("team/platform", "other.md"), "derived"),
                            ("ambiguous", "several"), ("internal", "unknown"),
                            ("not_found", "unknown")]:  # `resolved` says otherwise
            decision = self.state(obs, {(ITEM[0], "Review"): found})
            self.assertEqual(decision.references[0].state, want)
        obs = observation([cite("Review", False)])
        self.assertEqual(self.state(obs).references[0].state, "missing")
        self.assertEqual(self.state(obs, REVIEW).references[0].state, "unknown")
        for found, want in [(at("person/bob", "sources/x.md"), "elsewhere"), ("ambiguous", "several"),
                            ("internal", "unknown")]:
            self.assertEqual(self.state(obs, {(None, "Review"): found}).references[0].state, want)

    def test_code(self):
        obs = observation(anchors=[{"anchor": "code://" + str(n), "drift": drift}
                                   for n, drift in enumerate(("none", "changed", "unresolved", "none"))])
        loc = {"repo": "r", "path": "p", "commit": "0" * 40}
        fake = Fake(obs, code={"code://0": loc, "code://1": loc, "code://3": "not_indexed"})
        given, kept, status = reports(fake, fake)
        self.assertIn("code reference 1: opens\n", given)
        self.assertIn("code reference 2: opens at the recorded commit (the code has since changed)", given)
        self.assertIn("code reference 3: does not open", given)
        self.assertIn("code reference 4: not established", given)
        self.assertIn("code reference 3: the project does not hold this code", kept)
        self.assertEqual(status, coverage.INCOMPLETE)

    def test_verdicts(self):
        verdicts = [([cite("Review")], {}, "all"), ([cite("Review"), cite("X", False)], {}, "some"),
                    ([cite("X", False)], {}, "no"), ([], {"unsourced": "a meeting"}, "statement"),
                    ([], {}, "none"), ([cite("Review"), cite("X")], {}, "unknown"),
                    ([cite("X", False)], {"unsourced": "a meeting"}, "no")]
        for sources, more, want in verdicts:
            decision = self.state(observation(sources, **more), REVIEW)
            self.assertEqual(coverage.coverage(decision), want)


class Finding(unittest.TestCase):
    def test_pages_and_repeated_lines(self):
        fake = Fake(observation())
        fake.pages = [[], [observation()]]
        ours, _ = readings(fake, None)
        self.assertEqual(ours.decisions[ITEM].state, "read")
        fake.pages = [[observation()], [observation()]]
        ours, _ = readings(fake, None)
        self.assertEqual(ours.decisions[ITEM].state, "unknown")
        ours, _ = readings(Fake(None), None)
        self.assertEqual(ours.decisions[ITEM].state, "absent")

    def test_cut_moved_and_failing_answers_are_unknown(self):
        good = {"loc": dict(vault=ITEM[0], note=ITEM[1], checksum=SUM), "lines": [], "truncated": False}
        for ok, body in [(True, dict(good, cut=True)), (True, {}), (True, None),
                         (True, dict(good, loc=dict(good["loc"], note="other.md"))),
                         (True, dict(good, truncated=True, next=[1, 9])),
                         (False, {"error": {"code": "internal"}}), (False, {})]:
            fake = Fake(None)
            fake.answer = lambda tool, args: (ok, body, 0)
            ours, _ = readings(fake, None)
            self.assertEqual((ours.started, ours.decisions[ITEM].state), (True, "unknown"), body)


class Reports(unittest.TestCase):
    def test_the_successor_report_takes_nothing_of_the_departing_member(self):
        obs = observation([cite("PRIVATE diary", False)])
        ours = Fake(obs)
        private = {(None, "PRIVATE diary"): at("person/alice", "PRIVATE.md")}
        departing = [None, Fake(None), Fake(obs), Fake(obs, private, [at("person/alice", "PRIVATE.md")])]
        given = {reports(ours, other)[0] for other in departing}
        self.assertEqual(len(given), 1)
        self.assertNotIn("PRIVATE", given.pop())
        _, kept, status = reports(ours, departing[3])
        self.assertIn("opens for the departing member only", kept)
        self.assertIn("only the departing member can see on record", kept)
        self.assertNotIn("PRIVATE", kept)
        self.assertEqual(status, coverage.REVIEW)

    def test_a_name_that_opens_elsewhere(self):
        obs = observation([cite("Diary", False)])
        mine, hers = at("person/bob", "sources/d.md"), at("person/alice", "sources/d.md")
        both = at("org", "sources/d.md")
        name = (None, "Diary")
        for ours, theirs, want in [({name: mine}, {name: hers}, "Each reader can open a different note"),
                                   ({name: both}, {name: both}, "both readers can open the same note"),
                                   ({name: mine}, {}, "opens for the successor only"),
                                   ({}, {name: "ambiguous"}, "several notes of that name"),
                                   ({}, {}, "opens for neither reader")]:
            given, kept, status = reports(Fake(obs, ours), Fake(obs, theirs))
            self.assertIn(want, kept)
            self.assertNotIn("Can be checked", given)
            self.assertEqual(status, coverage.REVIEW)

    def test_missing_data_is_no_finding(self):
        obs = observation([cite("Review")])
        full = Fake(obs, REVIEW)
        given, kept, status = reports(None, full)
        self.assertEqual(status, coverage.INCOMPLETE)
        self.assertIn("nothing was checked", given)
        for text in (given, kept):
            self.assertNotIn("Can't be checked", text)
            self.assertNotIn("not for the successor", text)
        _, kept, status = reports(full, None)
        self.assertEqual(status, coverage.INCOMPLETE)
        self.assertIn("session did not start", kept)
        _, kept, status = reports(full, Fake(None))
        self.assertEqual(status, coverage.INCOMPLETE)
        self.assertIn("The departing member can't open this decision", kept)

    def test_a_session_that_ends_early(self):
        obs = observation([cite("Review")])
        for calls in range(3):
            dying = Fake(obs, REVIEW)
            dying.dies_after = calls
            given, kept, status = reports(dying, Fake(obs, REVIEW))
            self.assertEqual(status, coverage.INCOMPLETE)
            self.assertNotIn("Can", given.replace("can", ""))
            self.assertIn("A reading failed", given)
            self.assertIn("Not established for the successor", kept)

    def test_a_note_that_changed_between_the_readings(self):
        changed = observation([cite("Review")])
        changed["loc"]["checksum"] = "sha256:" + "1" * 64
        _, kept, status = reports(Fake(observation([cite("Review")]), REVIEW), Fake(changed, REVIEW))
        self.assertIn("changed between the two readings", kept)
        self.assertEqual(status, coverage.INCOMPLETE)

    def test_a_replaced_line(self):
        fake = Fake(observation([cite("Review")], superseded_by=[at(*ITEM[:2])]), REVIEW)
        given, kept, status = reports(fake, fake)
        self.assertIn("A later line replaces this one", given)
        self.assertIn("A later line replaces this one", kept)
        self.assertEqual(status, coverage.REVIEW)

    def test_paths_stay_on_one_line(self):
        for odd in ("a\nb.md", "a\u202eb.md", "a\x1b[2Jb.md"):
            self.assertTrue(coverage.heading((ITEM[0], odd, ITEM[2]), coverage.Decision("read")).isprintable())


class Command(unittest.TestCase):
    def test_refused_before_any_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, out = Path(tmp, "root"), Path(tmp, "out")
            root.mkdir()
            (root / "exograph.toml").touch()
            good = dict(root=root, departing=ALICE, successor=BOB, decision=ITEM, out=out)
            for change in (dict(decision=("person/alice", *ITEM[1:])), dict(decision=("agent/x", *ITEM[1:])),
                           dict(decision=(*ITEM[:2], "xyz")), dict(decision=(ITEM[0], "Title", ITEM[2])),
                           dict(successor=ALICE), dict(successor="agent:scout"), dict(root=Path(tmp)),
                           dict(out=root / "vaults"), dict(out=root), dict(out=Path(tmp))):
                argv = []
                for name, value in dict(good, **change).items():
                    argv += ["--" + name, *(value if name == "decision" else [str(value)])]
                with self.subTest(change), patch.object(coverage, "read_as") as read, \
                        contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
                    coverage.main(argv)
                self.assertEqual(stop.exception.code, coverage.USAGE)
                read.assert_not_called()
                self.assertFalse(out.exists())

    def test_a_server_that_hangs_is_stopped(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(coverage, "SESSION_SECONDS", 0.2):
            binary = Path(tmp, "hangs")
            binary.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(60)\n")
            binary.chmod(0o700)
            reading = coverage.read_as(binary, tmp, BOB, [ITEM])
        self.assertEqual((reading.started, reading.decisions[ITEM].state), (False, "unknown"))


if __name__ == "__main__":
    unittest.main()
