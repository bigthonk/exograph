"""Answers a real root gives rarely, played by a small fake. rehearse.py uses a real server."""

import contextlib
import copy
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import coverage

ALICE, BOB = "person:alice", "person:bob"
LINE = "[decision] Use the blue queue"
ITEM = ("team/platform", "decision.md", hashlib.sha256(LINE.encode()).hexdigest()[:12])
SUM = "sha256:" + "0" * 64
BY = {"actor": "person:alice", "kind": "human"}


def observation(sources=(), anchors=(), **more):
    loc = dict(vault=ITEM[0], note=ITEM[1], checksum=SUM, lines=[1, 1], line_id=ITEM[2])
    return dict(loc=loc, author=BY, category="decision", sources=list(sources), anchors=list(anchors), **more)


def cite(target, resolved=True):
    return {"target": target, "resolved": resolved}


class Fake:
    """`notes` maps (vault or None, name) to a location, or to an error code."""

    def __init__(self, obs, notes=(), served=(), code=()):
        self.obs = [obs] if obs else []
        self.notes, self.served, self.code = dict(notes), list(served), dict(code)
        self.calls, self.dies_after = 0, None

    def call(self, tool, args):
        self.calls += 1
        if self.dies_after is not None and self.calls > self.dies_after:
            raise RuntimeError("the server closed its output")
        found = self.answer(tool, args)
        if isinstance(found, str):
            return False, {"error": {"code": found, "message": "PRIVATE"}}, 0
        return True, found, 0

    def answer(self, tool, args):
        if tool == "links":
            line = {"from": self.obs[0]["loc"], "depth": 1, "by": BY}
            cited = [self.notes.get((ITEM[0], source["target"])) for source in self.obs[0]["sources"]]
            edges = [dict(line, kind="relation", name="src", to=to) for to in cited if isinstance(to, dict)]
            return {"edges": edges + [dict(line, kind="evidence", to=to) for to in self.served], "more": False}
        if "anchor" in args:
            found = self.code.get(args["anchor"], "not_found")
        elif args.get("note") == ITEM[1]:
            checksum = self.obs[0]["loc"]["checksum"] if self.obs else SUM
            return {"loc": at(*ITEM[:2], checksum), "text": "- " + LINE, "lines": self.obs, "truncated": False}
        else:
            found = self.notes.get((args.get("vault"), args["note"]), "not_found")
        return found if isinstance(found, str) else {"loc": found, "text": "PRIVATE", "truncated": False}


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
                            (at("person/bob", "sources/review.md"), "unknown"),
                            (at("team/platform", "sources/review.md", "PRIVATE"), "unknown"),
                            ("not_found", "unknown")]:  # `resolved` says otherwise
            decision = self.state(obs, {(ITEM[0], "Review"): found})
            self.assertEqual(decision.references[0].state, want)
        obs = observation([cite("Review", False)])
        self.assertEqual(self.state(obs).references[0].state, "missing")
        self.assertEqual(self.state(obs, REVIEW).references[0].state, "unknown")
        for found, want in [(at("person/bob", "sources/x.md"), "elsewhere"), ("ambiguous", "several"),
                            ("internal", "unknown")]:
            self.assertEqual(self.state(obs, {(None, "Review"): found}).references[0].state, want)

    def test_links_and_read_must_lead_to_the_same_source(self):
        fake = Fake(observation([cite("Review")]), REVIEW)
        plain = fake.answer
        line = {"from": fake.obs[0]["loc"], "depth": 1, "by": BY, "kind": "relation", "name": "src"}
        extra = [dict(line, to=REVIEW[ITEM[0], "Review"]), dict(line, to=at(ITEM[0], "sources/other.md"))]
        for resolved in (True, False):
            fake.obs = [observation([cite("Review", resolved)])]
            fake.notes = REVIEW if resolved else {}
            for links in ({"edges": extra, "more": False}, {"edges": extra[1:], "more": False},
                          {"edges": [], "more": False, "cut": True}, "internal"):
                fake.answer = lambda tool, args: links if tool == "links" else plain(tool, args)
                given, kept, status = reports(fake, fake)
                self.assertIn("Not established", given)
                self.assertNotIn("neither reader", kept)
                self.assertEqual(status, coverage.INCOMPLETE)

    def test_a_title_that_two_sources_share(self):
        fake = Fake(observation([cite("Twin")]), {(ITEM[0], "Twin"): "ambiguous"})
        plain, one = fake.answer, at(ITEM[0], "sources/t1.md")
        line = {"from": fake.obs[0]["loc"], "depth": 1, "by": BY, "kind": "relation", "name": "src", "to": one}
        fake.answer = lambda tool, args: {"edges": [line], "more": False} if tool == "links" else plain(tool, args)
        given, _, status = reports(fake, fake)
        self.assertIn("matches more than one note", given)
        self.assertEqual(status, coverage.REVIEW)

    def test_only_decisions(self):
        fake = Fake(dict(observation([cite("Review")]), category="endorsed"), REVIEW)
        given, kept, status = reports(fake, fake)
        self.assertNotIn(ITEM[2], given)
        self.assertIn("not recorded as a decision", kept)
        self.assertEqual(status, coverage.REVIEW)

    def test_every_pair_of_states(self):
        """Only a note that stays shut for one reader is a finding about access."""
        class Without(Fake):  # the note opens, and does not hold the line
            def answer(self, tool, args):
                body = super().answer(tool, args)
                return dict(body, lines=[]) if args.get("note") == ITEM[1] else body
        moved = observation()
        moved["loc"]["checksum"] = "sha256:" + "1" * 64
        made = {"read": Fake(observation([cite("Review")]), REVIEW), "closed": Fake(None), "gone": Without(observation()),
                "gone later": Without(moved), "other": Fake(dict(observation(), category="fact")), "unknown": None}
        made["closed"].answer = lambda tool, args: "not_found"
        settled = {("read", "read"): coverage.OK}
        for pair in (("closed", "closed"), ("closed", "read"), ("closed", "gone"), ("closed", "gone later"),
                     ("closed", "other"), ("gone", "gone"), ("gone", "closed"), ("gone later", "gone later"),
                     ("gone later", "closed"), ("other", "other"), ("other", "closed")):
            settled[pair] = coverage.REVIEW
        for ours in made:
            for theirs in made:
                with self.subTest(successor=ours, departing=theirs):
                    _, kept, status = reports(made[ours], made[theirs])
                    self.assertEqual(status, settled.get((ours, theirs), coverage.INCOMPLETE), kept)
                    self.assertEqual("It opens for the departing member" in kept, (ours, theirs) == ("closed", "read"))

    def test_shortened_text_still_opens(self):
        fake = Fake(observation([cite("Review")]), REVIEW)
        plain = fake.answer
        fake.answer = lambda tool, args: dict(plain(tool, args), cut=True) if args["note"] == "Review" \
            else plain(tool, args)
        self.assertEqual(reports(fake, fake)[2], coverage.OK)

    def test_code(self):
        drifts = ("none", "changed", "unresolved") + ("none",) * 7
        anchors = ["code://h/o/r/a%%23%%20b.rs#s%d@0000000" % n for n in range(len(drifts))]
        obs = observation(anchors=[{"anchor": a, "drift": d} for a, d in zip(anchors, drifts)])
        loc = {"repo": "h/o/r", "path": "a# b.rs", "commit": "0" * 40}
        fake = Fake(obs, code=dict(zip(anchors, (loc, loc, "not_found", "not_indexed", dict(loc, commit=None),
                                                 dict(loc, commit="1" * 40), dict(loc, commit="0" * 7),
                                                 dict(loc, repo="h/o/x"), dict(loc, path="a"),
                                                 dict(loc, symbol="other")))))
        given, kept, status = reports(fake, fake)
        self.assertIn("code reference 1: opens\n", given)
        self.assertIn("code reference 2: opens at the recorded commit (the code has since changed)", given)
        self.assertIn("code reference 3: does not open", given)
        for number in range(4, 11):
            self.assertIn(f"code reference {number}: not established", given)
        self.assertIn("code reference 3: the project does not hold this code", kept)
        self.assertEqual(status, coverage.INCOMPLETE)

    def test_code_spans_and_whole_commits(self):
        loc = {"repo": "h/o/r", "commit": "0" * 40}
        span = dict(loc, path="p", lines=[4, 4])
        for anchor, found, want in [("#L4-L9", span, "opens"), ("#L4", span, "opens"), ("#L5", span, "unknown"),
                                    ("#%4C4", dict(span, symbol="L4"), "opens"), ("", span, "opens")]:
            anchor = f"code://h/o/r/p{anchor}@0000000"
            fake = Fake(observation(anchors=[{"anchor": anchor, "drift": "none"}]), code={anchor: found})
            self.assertEqual(reports(fake, fake)[2], coverage.OK if want == "opens" else coverage.INCOMPLETE)
        fake = Fake(observation(anchors=[{"anchor": "code://h/o/r@0000000", "drift": "none"}]),
                    code={"code://h/o/r@0000000": loc})
        self.assertEqual(reports(fake, fake)[2], coverage.OK)

    def test_an_answer_without_text_is_no_answer(self):
        fake = Fake(observation([cite("Review")]), REVIEW)
        plain = fake.answer
        for part in ({}, {"text": "x"}, {"truncated": False}):
            fake.answer = lambda tool, args: dict(part, loc=REVIEW[ITEM[0], "Review"]) \
                if args["note"] == "Review" else plain(tool, args)
            self.assertEqual(reports(fake, fake)[2], coverage.INCOMPLETE)

    def test_verdicts(self):
        verdicts = [([cite("Review")], {}, "all"), ([cite("Review"), cite("X", False)], {}, "some"),
                    ([cite("X", False)], {}, "no"), ([], {"unsourced": "a meeting"}, "statement"),
                    ([], {}, "none"), ([cite("Review"), cite("X")], {}, "unknown"),
                    ([cite("X", False)], {"unsourced": "a meeting"}, "no")]
        for sources, more, want in verdicts:
            decision = self.state(observation(sources, **more), REVIEW)
            self.assertEqual(coverage.coverage(decision), want)


class Finding(unittest.TestCase):
    def state(self, answer):
        fake = Fake(observation())
        plain = fake.answer
        fake.answer = lambda tool, args: answer(plain(tool, args), args)
        ours, _ = readings(fake, None)
        self.assertTrue(ours.started)
        return ours.decisions[ITEM].state

    def test_only_a_whole_scan_can_find_nothing(self):
        def pages(second):
            def answer(body, args):
                first = args.get("lines", [1])[0]
                return dict(body, loc=dict(body["loc"], lines=[first, first]), text="filler", lines=[],
                            truncated=first == 1, **({"next": [second, 3]} if first == 1 else {}))
            return answer
        self.assertEqual(self.state(pages(2)), "unknown")  # says it ends at 3, and stops at 2
        self.assertEqual(self.state(pages(3)), "unknown")  # skips line 2
        self.assertEqual(self.state(lambda body, args: dict(body, lines=[])), "gone")
        self.assertEqual(self.state(lambda body, args: "not_found"), "closed")
        self.assertEqual(self.state(lambda body, args: body), "read")

    def test_what_was_not_read_whole_is_unknown(self):
        for change in (dict(cut=True), dict(loc=at(ITEM[0], "other.md")), dict(loc=at("org", ITEM[1])),
                       dict(lines=[observation()] * 2), dict(lines=None),
                       dict(loc=at(*ITEM[:2], "x"), lines=[]), dict(text="- Another line"),
                       dict(loc=at(*ITEM[:2], None)), dict(loc=at(*ITEM[:2], SUM + "\nPRIVATE"))):
            self.assertEqual(self.state(lambda body, args: dict(body, **change)), "unknown", change)
        for answer in (None, [], "internal", "refused"):
            self.assertEqual(self.state(lambda body, args: answer), "unknown", answer)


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
        shut = Fake(None)
        shut.answer = lambda tool, args: "not_found"
        _, kept, status = reports(full, shut)
        self.assertEqual(status, coverage.INCOMPLETE)
        self.assertIn("The departing member can't open this decision", kept)

    def test_a_session_that_ends_early(self):
        obs = observation([cite("Review")])
        for calls in range(4):
            dying = Fake(obs, REVIEW)
            dying.dies_after = calls
            given, kept, status = reports(dying, Fake(obs, REVIEW))
            self.assertEqual(status, coverage.INCOMPLETE)
            self.assertNotIn("Can", given.replace("can", ""))
            self.assertIn("A reading failed", given)
            self.assertIn("Not established for the successor", kept)

    def test_whatever_the_two_sessions_disagree_on_is_incomplete(self):
        review, diary = (ITEM[0], "X"), (None, "X")
        source, other = at(ITEM[0], "sources/x.md"), "sha256:" + "1" * 64
        anchor = [{"anchor": "code://h/o/r/p@0000000", "drift": "none"}]
        code = {"repo": "h/o/r", "path": "p", "commit": "0" * 40}
        moved = dict(code, commit="0" * 39 + "1")
        cases = [([cite("X")], {review: source}, {review: "internal"}),
                 ([cite("X")], {review: source}, {review: dict(source, checksum=other)}),
                 ([cite("X")], {review: "ambiguous"}, {review: "internal"}),
                 ([cite("X", False)], {}, {diary: "internal"}),
                 ([cite("X", False)], {diary: at("org", "x.md")}, {diary: at("org", "x.md", other)})]
        pairs = [(Fake(observation(c), a), Fake(observation(c), b)) for c, a, b in cases]
        for a, b in (("not_found", "not_indexed"), ("not_found", code), (code, "not_found"), (code, moved)):
            pairs.append([Fake(observation(anchors=anchor), code={anchor[0]["anchor"]: x}) for x in (a, b)])
        pairs += [(Fake(observation([cite("X")]), {review: source}), Fake(observation())),
                  (Fake(observation([cite("X")]), {review: source}),
                   Fake(observation([cite("X")], superseded_by=[at("org", "n.md")]), {review: source})),
                  (Fake(observation([cite("X", False)])), Fake(observation([cite("Y", False)])))]
        for number, (ours, theirs) in enumerate(pairs):
            with self.subTest(number):
                _, kept, status = reports(ours, theirs)
                self.assertEqual(status, coverage.INCOMPLETE, kept)
                self.assertNotIn("different note", kept)
                self.assertNotIn("does not hold", kept)

    def test_a_note_that_changed_between_the_readings(self):
        changed = observation([cite("Review")])
        changed["loc"]["checksum"] = "sha256:" + "1" * 64
        _, kept, status = reports(Fake(observation([cite("Review")]), REVIEW), Fake(changed, REVIEW))
        self.assertIn("The two readings of this line differ", kept)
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
