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
AUTHOR = dict(BY, id="0" * 8, chain=["person:alice"], owners={}, identity_trust="local", origin="record")
BOTH = ["org", "team/platform"]


def observation(sources=(), anchors=(), **more):
    loc = dict(vault=ITEM[0], note=ITEM[1], checksum=SUM, lines=[1, 1], line_id=ITEM[2])
    anchors = [dict(anchor, line=1, basis="blob") for anchor in anchors]
    return dict(dict(loc=loc, author=AUTHOR, category="decision", provenance="stated", pointers=[],
                     sources=list(sources), anchors=anchors), **more)


def cite(target, resolved=True):
    return {"target": target, "resolved": resolved}


class Fake:
    """`notes` maps (vault or None, name) to a location, or to an error code. For "ambiguous",
    `twins` holds the notes. Every answer has the contract's shape unless a test breaks it."""

    def __init__(self, obs, notes=(), served=(), code=(), twins=()):
        self.obs = [obs] if obs else []
        self.notes, self.served, self.code, self.twins = dict(notes), list(served), dict(code), list(twins)
        self.calls, self.dies_after, self.reader, self.vaults = 0, None, None, BOTH

    def call(self, tool, args):
        self.calls += 1
        if self.dies_after is not None and self.calls > self.dies_after:
            raise RuntimeError("the server closed its output")
        found = self.answer(tool, args)
        if isinstance(found, str):
            error = {"code": found, "message": "PRIVATE"}
            return False, {"error": dict(error, candidates=self.twins) if found == "ambiguous" else error}, 0
        return True, found, 0

    def reads(self):
        return sorted([*self.vaults, self.reader.replace(":", "/")])

    def answer(self, tool, args):
        if tool == "status":
            return {"server": dict(version="0", schema=1, role="reader", principal="example", agent=self.reader.partition(":")[2],
                                   chain=[self.reader], identity_trust="local", vaults=self.reads(),
                                   write_vaults=self.reads()),
                    "totals": dict(repos=0, behind=0, max_lag_seconds=0), "repos": [],
                    "vault": dict(notes=1, lines=1, defects=0, drifted=0, rejected_authors=0,
                                  skipped=dict(oversize=0, unreadable=0))}
        if tool == "links":
            line = {"from": self.obs[0]["loc"], "depth": 1, "by": BY}
            cited = [self.notes.get((ITEM[0], source["target"])) for source in self.obs[0]["sources"]]
            edges = [dict(line, kind="relation", name="src", to=to) for to in cited if isinstance(to, dict)]
            return {"edges": edges + [dict(line, kind="evidence", to=to) for to in self.served],
                    "more": False, "vaults": self.reads()}
        if "anchor" in args:
            found = self.code.get(args["anchor"], "not_found")
            return found if isinstance(found, str) else {"loc": found, "text": "PRIVATE", "truncated": False}
        if args["note"] == ITEM[1]:
            checksum = self.obs[0]["loc"]["checksum"] if self.obs else SUM
            body = {"loc": at(*ITEM[:2], checksum), "text": "- " + LINE}
            if args.get("verbosity") == "detailed":
                body["lines"] = self.obs
        else:
            found = self.notes.get((args.get("vault"), args["note"]), "not_found")
            if isinstance(found, str):
                return found
            body = {"loc": found, "text": "PRIVATE"}
        return dict(body, truncated=False, drift=[], vaults=[body["loc"]["vault"]] if "vault" in args else self.reads())


def shut():
    """A reader for whom the note does not open, in a vault they don't have."""
    fake = Fake(None)
    fake.answer, plain = lambda tool, args: plain(tool, args) if tool == "status" else "not_found", fake.answer
    fake.vaults = ["org"]
    return fake


def says(fake, without=(), cut=None):
    """The same server, whose `status` leaves vaults out, or says that it was cut: as a whole
    ("answer") or in the one object that is named."""
    plain = fake.answer

    def answer(tool, args):
        body = plain(tool, args)
        if tool == "status":
            vaults = [vault for vault in body["server"]["vaults"] if vault not in without]
            body = dict(body, server=dict(body["server"], vaults=vaults, write_vaults=vaults))
            if cut:
                body.update({"cut": True} if cut == "answer" else {cut: dict(body[cut], cut=True)})
        return body
    fake.answer = answer
    return fake


def looked(fake, vaults, when):
    """The same server, whose answers to some calls say that these vaults were looked in."""
    plain = fake.answer

    def answer(tool, args):
        body = plain(tool, args)
        return dict(body, vaults=vaults) if isinstance(body, dict) and when(tool, args) else body
    fake.answer = answer
    return fake


def at(vault, note, checksum=SUM):
    return dict(vault=vault, note=note, checksum=checksum)


REVIEW = {("team/platform", "Review"): at("team/platform", "sources/review.md")}


def readings(successor, departing, selection=(ITEM,)):
    @contextlib.contextmanager
    def session(binary, root, reader):
        server = {BOB: successor, ALICE: departing}[reader]
        if server is None:
            raise RuntimeError("the server closed its output")
        server.reader = reader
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
        twins = [at("team/platform", "sources/1.md"), at("team/platform", "sources/2.md")]
        for found, want in [(at("team/platform", "sources/review.md"), "opens"),
                            (at("team/platform", "other.md"), "derived"),
                            ("ambiguous", "several"), ("internal", "unknown"),
                            (at("person/bob", "sources/review.md"), "unknown"),
                            (at("team/platform", "sources/review.md", "PRIVATE"), "unknown"),
                            ("not_found", "unknown")]:  # `resolved` says otherwise
            decision = self.state(obs, {(ITEM[0], "Review"): found}, twins=twins)
            self.assertEqual(decision.references[0].state, want)
        obs = observation([cite("Review", False)])
        self.assertEqual(self.state(obs).references[0].state, "missing")
        self.assertEqual(self.state(obs, REVIEW).references[0].state, "unknown")
        for found, twins, want in [
                (at("person/bob", "sources/x.md"), [], "elsewhere"), ("internal", [], "unknown"),
                (at("team/platform", "sources/x.md"), [], "unknown"),  # its own vault has just said no
                ("ambiguous", [at("org", "a.md"), at("person/bob", "b.md")], "scattered"),
                ("ambiguous", [at("org", "a.md"), at("team/platform", "b.md")], "unknown")]:
            got = self.state(obs, {(None, "Review"): found}, twins=twins)
            self.assertEqual(got.references[0].state, want)

    def test_links_and_read_must_lead_to_the_same_source(self):
        fake = Fake(observation([cite("Review")]), REVIEW)
        plain = fake.answer
        line = {"from": fake.obs[0]["loc"], "depth": 1, "by": BY, "kind": "relation", "name": "src"}
        extra = [dict(line, to=REVIEW[ITEM[0], "Review"]), dict(line, to=at(ITEM[0], "sources/other.md"))]
        scattered = {(None, "Review"): "ambiguous"}
        for resolved, notes in ((True, REVIEW), (False, {}), (False, scattered)):
            fake.obs, fake.notes = [observation([cite("Review", resolved)])], notes
            fake.twins = [at("org", "a.md"), at("org", "b.md")]
            good = {"more": False, "vaults": BOTH}
            for links in (dict(good, edges=extra), dict(good, edges=extra[1:]),
                          dict(good, edges=[], cut=True), "internal"):
                fake.answer = lambda tool, args: links if tool == "links" else plain(tool, args)
                given, kept, status = reports(fake, fake)
                self.assertIn("Not established", given)
                self.assertNotIn("neither reader", kept)
                self.assertEqual(status, coverage.INCOMPLETE)

    def test_a_title_that_two_sources_share(self):
        """The server says `resolved`, links gives one of them, and read gives neither."""
        fake = Fake(observation([cite("Twin")]), {(ITEM[0], "Twin"): "ambiguous"},
                    twins=[at(ITEM[0], "sources/1.md"), at(ITEM[0], "sources/2.md")])
        plain = fake.answer
        for name, want in (("sources/1.md", coverage.REVIEW), ("sources/3.md", coverage.INCOMPLETE)):
            edge = {"from": fake.obs[0]["loc"], "depth": 1, "by": BY, "kind": "relation", "name": "src",
                    "to": at(ITEM[0], name)}
            fake.answer = lambda tool, args: {"edges": [edge], "more": False, "vaults": BOTH} \
                if tool == "links" else plain(tool, args)
            given, _, status = reports(fake, fake)
            self.assertEqual("matches more than one note" in given, want == coverage.REVIEW)
            self.assertEqual(status, want)

    def test_a_name_that_several_notes_share_comes_with_two_of_them(self):
        other = "sha256:" + "1" * 64
        for resolved, vault in ((True, ITEM[0]), (False, None)):
            one = at(vault or "org", "sources/1.md")
            for twins in ([], [one], [one, one], [one, dict(one, checksum=other)]):
                with self.subTest(resolved=resolved, twins=len(twins)):
                    fake = Fake(observation([cite("Twin", resolved)]), {(vault, "Twin"): "ambiguous"},
                                twins=twins)
                    given, kept, status = reports(fake, fake)
                    self.assertIn("source 1: not established", given)
                    self.assertIn("source 1: not established", kept)
                    for claim in ("more than one", "several", "neither reader", "both readers"):
                        self.assertNotIn(claim, given + kept)
                    self.assertEqual(status, coverage.INCOMPLETE)

    def test_a_line_without_sources_is_not_judged_when_links_failed(self):
        """With no source to call unknown, the verdict has to say it."""
        anchor = "code://h/o/r/p@0000000"
        code = {anchor: {"repo": "h/o/r", "path": "p", "commit": "0" * 40}}
        for obs in (observation(), observation(unsourced="a meeting"),
                    observation(anchors=[{"anchor": anchor, "drift": "none"}])):
            for links in ("internal", {"edges": [], "more": False, "vaults": BOTH, "cut": True}):
                with self.subTest(anchors=len(obs["anchors"]), unsourced="unsourced" in obs, links=links):
                    fake = Fake(obs, code=code)
                    plain = fake.answer
                    fake.answer = lambda tool, args: links if tool == "links" else plain(tool, args)
                    given, kept, status = reports(fake, Fake(obs, code=code))
                    self.assertEqual("code reference 1: opens\n" in given, bool(obs["anchors"]))
                    for text in (given, kept):
                        self.assertIn("Not established. A reading failed", text)
                        self.assertNotIn("an be checked", text)
                        self.assertNotIn("an't be checked", text)
                    self.assertIn("Next: Ask for the check to be run again.", given)
                    self.assertEqual(status, coverage.INCOMPLETE)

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
                return dict(body, lines=[]) if "verbosity" in args else body
        moved = observation()
        moved["loc"]["checksum"] = "sha256:" + "1" * 64
        made = {"read": Fake(observation([cite("Review")]), REVIEW), "closed": shut(), "gone": Without(observation()),
                "gone later": Without(moved), "other": Fake(dict(observation(), category="fact")), "unknown": None}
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

    def test_a_note_shut_in_a_vault_the_person_reads_is_no_finding_about_access(self):
        full, missing = Fake(observation([cite("Review")]), REVIEW), shut()
        missing.vaults = BOTH
        for pair in ((full, missing), (missing, full)):
            _, kept, status = reports(*pair)
            self.assertIn("though both people can read this vault", kept)
            self.assertEqual(status, coverage.INCOMPLETE)

    def test_the_departing_reading_of_a_shut_decision_can_fail_too(self):
        full = Fake(observation([cite("Review")]), REVIEW)
        plain = full.answer
        full.answer = lambda tool, args: "internal" if tool == "links" else plain(tool, args)
        _, kept, status = reports(shut(), full)
        self.assertIn("It opens for the departing member", kept)
        self.assertIn("reading of its evidence failed", kept)
        self.assertEqual(status, coverage.INCOMPLETE)

    def test_a_server_that_answers_for_somebody_else(self):
        fake = Fake(observation([cite("Review")]), REVIEW)
        plain = fake.answer
        def answer(tool, args):
            body = plain(tool, args)
            return dict(body, server=dict(body["server"], chain=["person:carl"], agent="carl")) if tool == "status" else body
        fake.answer = answer
        self.assertEqual(reports(fake, fake)[2], coverage.INCOMPLETE)

    def test_records_of_a_vault_both_people_read_must_agree(self):
        obs = observation([cite("Review")])
        _, kept, status = reports(Fake(obs, REVIEW), Fake(obs, REVIEW, [at("org", "sources/x.md")]))
        self.assertIn("differ, though both people can read them", kept)
        self.assertEqual(status, coverage.INCOMPLETE)

    def test_shortened_text_still_opens(self):
        fake = Fake(observation([cite("Review")]), REVIEW)
        plain = fake.answer
        fake.answer = lambda tool, args: dict(plain(tool, args), cut=True) if args.get("note") == "Review" \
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
                                    ("#%4C4", dict(span, symbol="L4"), "opens"), ("", span, "opens"),
                                    ("#L4-L9", dict(span, lines=[4]), "unknown"),
                                    ("#L4-L9", dict(span, lines=[4, 2]), "unknown")]:
            anchor = f"code://h/o/r/p{anchor}@0000000"
            fake = Fake(observation(anchors=[{"anchor": anchor, "drift": "none"}]), code={anchor: found})
            self.assertEqual(reports(fake, fake)[2], coverage.OK if want == "opens" else coverage.INCOMPLETE)
        fake = Fake(observation(anchors=[{"anchor": "code://h/o/r@0000000", "drift": "none"}]),
                    code={"code://h/o/r@0000000": loc})
        self.assertEqual(reports(fake, fake)[2], coverage.OK)

    def test_an_answer_without_the_contract_shape_is_no_answer(self):
        fake = Fake(observation([cite("Review")]), REVIEW)
        plain = fake.answer
        whole = plain("read", {"vault": ITEM[0], "note": "Review"})
        for change in ("text", "truncated", "loc"):
            broken = {key: value for key, value in whole.items() if key != change}
            fake.answer = lambda tool, args: broken if args.get("note") == "Review" else plain(tool, args)
            self.assertEqual(reports(fake, fake)[2], coverage.INCOMPLETE)
        fake.answer = plain
        fake.served = [{"vault": "person/alice", "checksum": SUM}]  # no note
        self.assertEqual(reports(Fake(observation([cite("Review")]), REVIEW), fake)[2], coverage.INCOMPLETE)

    def test_a_refusal_without_a_message_is_no_refusal(self):
        fake = shut()
        call = fake.call
        fake.call = lambda tool, args: call(tool, args) if tool == "status" else \
            (False, {"error": {"code": "not_found"}}, 0)
        self.assertEqual(reports(fake, Fake(observation([cite("Review")]), REVIEW))[2], coverage.INCOMPLETE)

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
        fake.answer = lambda tool, args: answer(plain(tool, args), args) if tool == "read" else plain(tool, args)
        ours, _ = readings(fake, None)
        self.assertTrue(ours.started)
        return ours.decisions[ITEM].state

    def test_only_a_whole_scan_can_find_nothing(self):
        def pages(second):
            def answer(body, args):
                if "verbosity" not in args:
                    return body
                first = args.get("lines", [1])[0]
                return dict(body, loc=dict(body["loc"], lines=[first, first]), text="filler", lines=[],
                            truncated=first == 1, **({"next": [second, 3]} if first == 1 else {}))
            return answer
        self.assertEqual(self.state(pages(2)), "unknown")  # says it ends at 3, and stops at 2
        self.assertEqual(self.state(pages(3)), "unknown")  # skips line 2
        def gone(checksum):
            return lambda body, args: dict(body, lines=[], loc=at(*ITEM[:2], checksum)) if "verbosity" in args else body
        self.assertEqual(self.state(gone(SUM)), "gone")
        self.assertEqual(self.state(gone("sha256:" + "1" * 64)), "unknown")  # changed before the scan
        self.assertEqual(self.state(lambda body, args: "not_found"), "closed")
        self.assertEqual(self.state(lambda body, args: body), "read")

    def test_what_was_not_read_whole_is_unknown(self):
        def broken(change):
            return lambda body, args: dict(body, **change) if "verbosity" in args else body
        for change in (dict(cut=True), dict(loc=at(ITEM[0], "other.md")), dict(loc=at("org", ITEM[1])),
                       dict(lines=[observation()] * 2), dict(lines=None),
                       dict(loc=at(*ITEM[:2], "x"), lines=[]), dict(text="- Another line"),
                       dict(loc=at(*ITEM[:2], None)), dict(loc=at(*ITEM[:2], SUM + "\nPRIVATE"))):
            self.assertEqual(self.state(broken(change)), "unknown", change)
        for answer in (None, [], "internal", "refused"):
            self.assertEqual(self.state(lambda body, args: answer), "unknown", answer)


    def test_the_first_read_has_to_find_the_note_that_was_asked_for(self):
        """The note is away for one read, and another note has its path as a title."""
        other = "sha256:" + "1" * 64
        for loc in (at(ITEM[0], "other.md", other), at("org", ITEM[1], other)):
            def made():
                fake = Fake(observation([cite("Review")]), REVIEW)
                plain = fake.answer

                def answer(tool, args):
                    body = plain(tool, args)
                    first = args.get("note") == ITEM[1] and "verbosity" not in args
                    return dict(body, loc=loc, vaults=[loc["vault"]]) if first else body
                fake.answer = answer
                return fake
            right = Fake(observation([cite("Review")]), REVIEW)
            for label, departing in (("the same", made()), ("right", right)):
                with self.subTest(found=loc["vault"] + ": " + loc["note"], departing=label):
                    given, kept, status = reports(made(), departing)
                    self.assertEqual(status, coverage.INCOMPLETE)
                    for part in (other, "Note version", ITEM[2]):
                        self.assertNotIn(part, given)
                    self.assertIn("A reading failed", given)
                    self.assertIn("Not established for the successor", kept)


class Reach(unittest.TestCase):
    """A session's answers are held to the vaults that its own `status` gives the reader."""

    EVERY = ["org", "person/alice", "person/bob", "team/platform"]

    def full(self):
        return Fake(observation([cite("Review")]), REVIEW)

    def test_a_decision_from_a_vault_that_status_does_not_list(self):
        def decision(tool, args):
            return args.get("note") == ITEM[1]
        for label, made in (("its vault", lambda: says(self.full(), without=[ITEM[0]])),
                            ("no vault", lambda: says(self.full(), without=self.EVERY)),
                            ("looked in", lambda: looked(self.full(), [ITEM[0], "team/secret"], decision))):
            with self.subTest(label):
                given, kept, status = reports(made(), self.full())
                self.assertEqual(status, coverage.INCOMPLETE)
                for part in (ITEM[1], ITEM[2], SUM, "source 1", "be checked", "team/"):
                    self.assertNotIn(part, given)
                self.assertIn("A reading failed", given)
                self.assertIn("Not established for the successor", kept)
                self.assertNotIn("for the departing member", kept)
                _, kept, status = reports(self.full(), made())
                self.assertEqual(status, coverage.INCOMPLETE)
                self.assertIn("The departing member's reading failed", kept)
                self.assertNotIn("can't open this decision", kept)

    def test_a_name_found_outside_the_vaults_that_status_lists(self):
        """Neither that it opens somewhere nor how many notes have it is said."""
        obs = observation([cite("Diary", False)])
        hers, mine, both = (at(vault, "sources/d.md") for vault in ("person/alice", "person/bob", "org"))

        def made(found, vaults=None):
            fake = Fake(obs, {(None, "Diary"): found[0] if len(found) == 1 else "ambiguous"}, twins=found)
            return looked(fake, vaults, lambda tool, args: args == dict(note="Diary", max_lines=1)) if vaults else fake
        for label, ours, theirs in (
                ("a location", made([hers], self.EVERY), made([])),
                ("a vault looked in", made([both], self.EVERY), made([both])),
                ("a candidate", made([both, hers]), made([both, hers])),
                ("every candidate", made([hers, dict(hers, note="b.md")]), made([]))):
            with self.subTest(label):
                given, kept, status = reports(ours, theirs)
                self.assertEqual(status, coverage.INCOMPLETE)
                self.assertIn("source 1: not established, a reading failed", given)
                for claim in ("another vault", "other vaults", "more than one", "several", "person/"):
                    self.assertNotIn(claim, given)
                for claim in ("for the successor only", "both readers", "neither reader"):
                    self.assertNotIn(claim, kept)

    def test_links_from_outside_the_vaults_that_status_lists(self):
        hers = at("person/alice", "sources/d.md")

        def links(tool, args):
            return tool == "links"
        given, kept, status = reports(looked(self.full(), self.EVERY, links), self.full())
        self.assertIn("Not established. A reading failed", given)
        self.assertEqual(status, coverage.INCOMPLETE)
        seen = Fake(observation([cite("Review")]), REVIEW, [hers])
        given, kept, status = reports(looked(seen, self.EVERY, links), seen)
        self.assertIn("Not established. A reading failed", given)
        self.assertEqual(status, coverage.INCOMPLETE)

    def test_a_gap_is_claimed_only_from_answers_within_the_vaults_of_the_departing_member(self):
        obs, hers = observation(unsourced="a meeting"), at("person/alice", "sources/d.md")
        _, kept, status = reports(Fake(obs), Fake(obs, served=[hers]))
        self.assertIn("only the departing member can see on record", kept)
        self.assertEqual(status, coverage.REVIEW)
        _, kept, status = reports(Fake(obs), says(Fake(obs, served=[hers]), without=["person/alice"]))
        self.assertNotIn("only the departing member", kept)
        self.assertEqual(status, coverage.INCOMPLETE)

    def test_a_cut_status_does_not_say_what_a_person_cannot_read(self):
        """A vault that a cut list leaves out may be one that both people read."""
        log, shared = at("agent/scout", "sources/log.md"), ["agent/scout", *BOTH]

        def made(vaults, served=(), cut=None):
            fake = Fake(observation(unsourced="a meeting"), served=served)
            fake.vaults = vaults
            return says(fake, cut=cut)
        _, kept, status = reports(made(BOTH), made(shared, [log]))  # a whole list is a finding
        self.assertIn("only the departing member can see on record", kept)
        self.assertEqual(status, coverage.REVIEW)
        for cut in ("answer", "server", "vault"):
            for label, ours, theirs in (("successor", made(BOTH, cut=cut), made(shared, [log])),
                                        ("departing", made(shared, [log]), made(BOTH, cut=cut)),
                                        ("nothing left out", made(shared, [log], cut), made(shared, [log]))):
                with self.subTest(cut=cut, of=label):
                    given, kept, status = reports(ours, theirs)
                    self.assertEqual(status, coverage.INCOMPLETE)
                    self.assertNotIn("only the departing member", kept)
                    if label != "departing":  # else the successor's own answers give a verdict
                        self.assertIn("A reading failed", given)
                        self.assertNotIn("an't be checked", given + kept)
                        self.assertNotIn(ITEM[2], given)


class Reports(unittest.TestCase):
    def test_the_successor_report_takes_nothing_of_the_departing_member(self):
        obs = observation([cite("PRIVATE diary", False)])
        ours = Fake(obs)
        private = {(None, "PRIVATE diary"): at("person/alice", "PRIVATE.md")}
        departing = [None, shut(), Fake(None), Fake(obs), Fake(obs, private, [at("person/alice", "PRIVATE.md")])]
        given = {reports(ours, other)[0] for other in departing}
        self.assertEqual(len(given), 1)
        self.assertNotIn("PRIVATE", given.pop())
        _, kept, status = reports(ours, departing[4])
        self.assertIn("opens for the departing member only", kept)
        self.assertIn("only the departing member can see on record", kept)
        self.assertNotIn("PRIVATE", kept)
        self.assertEqual(status, coverage.REVIEW)

    def test_a_name_that_opens_elsewhere(self):
        obs = observation([cite("Diary", False)])
        mine, hers = at("person/bob", "sources/d.md"), at("person/alice", "sources/d.md")
        both = at("org", "sources/d.md")
        name = (None, "Diary")
        for ours, theirs, want in [
                ([mine], [hers], "opens for the departing member that the successor can't open"),
                ([], [hers], "opens for the departing member only"),
                ([both], [both], "both readers can open a note of that name"),
                ([both], [both, hers], "opens for the departing member that the successor can't open"),
                ([both, mine], [both], "opens for the successor only"), ([mine], [], "opens for the successor only"),
                ([], [hers, dict(hers, note="b.md")], "opens for the departing member only"),
                ([], [], "opens for neither reader"),
                ([], [both], None), ([both], [], None), ([both], [hers], None)]:  # both people read org
            made = [Fake(obs, {name: found[0] if len(found) == 1 else "ambiguous"} if found else {}, twins=found)
                    for found in (ours, theirs)]
            given, kept, status = reports(*made)
            self.assertNotIn("Can be checked", given)
            self.assertIn(want or "got another answer", kept)
            self.assertEqual(status, coverage.REVIEW if want else coverage.INCOMPLETE)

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
        _, kept, status = reports(full, shut())
        self.assertEqual(status, coverage.INCOMPLETE)
        self.assertIn("The departing member can't open this decision", kept)

    def test_a_session_that_ends_early(self):
        obs = observation([cite("Review")])
        for calls in range(5):
            dying = Fake(obs, REVIEW)
            dying.dies_after = calls
            given, kept, status = reports(dying, Fake(obs, REVIEW))
            self.assertEqual(status, coverage.INCOMPLETE)
            self.assertNotIn("an be checked", given)
            self.assertNotIn("an't be checked", given)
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
                 ([cite("X")], {review: source}, {review: "ambiguous"}),
                 ([cite("X", False)], {}, {diary: "internal"}),
                 ([cite("X", False)], {diary: at("org", "x.md")}, {diary: at("org", "x.md", other)})]
        pairs = [(Fake(observation(c), a), Fake(observation(c), b)) for c, a, b in cases]
        for a, b in (("not_found", "not_indexed"), ("not_found", code), (code, "not_found"), (code, moved)):
            pairs.append([Fake(observation(anchors=anchor), code={anchor[0]["anchor"]: x}) for x in (a, b)])
        pairs += [(Fake(observation([cite("X")]), {review: source}), Fake(observation())),
                  (Fake(observation([cite("X")]), {review: source}),
                   Fake(observation([cite("X")], superseded_by=[at(*ITEM[:2])]), {review: source})),
                  (Fake(observation([cite("X", False)])), Fake(observation([cite("Y", False)])))]
        for number, (ours, theirs) in enumerate(pairs):
            with self.subTest(number):
                _, kept, status = reports(ours, theirs)
                self.assertEqual(status, coverage.INCOMPLETE, kept)
                self.assertNotIn("opens for the departing member only", kept)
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
