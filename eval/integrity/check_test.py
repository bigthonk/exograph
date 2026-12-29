#!/usr/bin/env python3
"""Cases of check.py that need no binary: what must not be called a loss, and what must."""

import contextlib
from datetime import date
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check  # noqa: E402

SESSION, OTHER, SUM = "a" * 12, "b" * 12, "sha256:" + "0" * 64


def author_id(name):
    """The id of a person with no reported client (contract 7.5)."""
    block = (f"exograph-author/2\nkind=human\nchain=person:{name}\nowners=\n"
             "identity_trust=local\nmodel=\nmodel_trust=\nharness=\nharness_trust=\n")
    return hashlib.sha256(block.encode()).hexdigest()[:8]


def compact(item):
    return json.dumps(item, separators=(",", ":"), ensure_ascii=False)


ALEX, SAM = author_id("alex"), author_id("sam")


def stamped(text, author=ALEX):
    return f"- [fact] {text} #stated (by:alex@{author} 2026-12-02) (2026-12-02)"


class CheckTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.org = self.root / "vaults/org"
        self.record()

    def put(self, name, text):
        path = self.root / "vaults" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def record(self, name="alex"):
        return self.put(f"org/.exograph/authors/{author_id(name)}.md",
                        f"---\ntype: author\nid: {author_id(name)}\nkind: human\n"
                        f"actor: person:{name}\nchain: person:{name}\nidentity_trust: local\n"
                        "created: 2026-12-02\n---\n")

    def note(self, *lines, name="org/plan.md"):
        return "sha256:" + hashlib.sha256(
            self.put(name, "".join(line + "\n" for line in lines)).read_bytes()).hexdigest()

    def log(self, *items, vault="org", session=SESSION):
        return self.put(f"{vault}/.exograph/writes/2026-12/{session}.jsonl", "".join(
            (item if isinstance(item, str) else compact(item)) + "\n" for item in items))

    def entry(self, n, order, *lines, session=SESSION, redacted=0, before=None, after=SUM,
              author=ALEX):
        return dict(v=1, id=f"{session}.{n}", order=order, time="2026-12-02T10:00:00Z",
                    session=session, author=author, vault="org", note="plan.md", before=before,
                    after=after, lines=list(lines),
                    served=dict(code=[], commits=[], notes=[],
                                **(dict(redacted=redacted) if redacted else {}), tools={}))

    def read(self, n, *places, vault="org", session=SESSION):
        return dict(v=1, write=f"{session}.{n}", time="2026-12-02T10:00:00Z", vault=vault,
                    notes=[dict(path=f"{at}.md", checksum=SUM, at=at) for at in places])

    def found(self):
        """The kinds missing and unexplained."""
        self.report = check.check(self.root)
        return ([item["kind"] for item in self.report["missing"]],
                [item["kind"] for item in self.report["unexplained"]])

    def main(self, *args):
        with (mock.patch.object(sys, "argv", ["check.py", str(self.root), *map(str, args)]),
              contextlib.redirect_stdout(io.StringIO()) as out,
              contextlib.redirect_stderr(io.StringIO())):
            return check.main(), out.getvalue()

    def approval(self, author_id=ALEX, name="alex", statement="Approve the handover."):
        text = (f"- [decision] {statement} #stated (by:{name}@{author_id} 2026-12-02) "
                "(2026-12-02)")
        checksum = self.note(text)
        log = self.log(self.entry(1, 1, text, after=checksum, author=author_id))
        line_id = hashlib.sha256(text[2:].encode()).hexdigest()[:12]
        loc = dict(vault="org", note="plan.md", checksum=checksum)
        author = dict(id=author_id, origin="record", actor="person:alex", kind="human",
                      chain=["person:alex"], owners={}, identity_trust="local")
        line = dict(loc=dict(loc, lines=[1, 1], line_id=line_id), category="decision",
                    provenance="stated", author=author, write_id=SESSION + ".1")
        read = dict(loc=loc, text=text + "\n", lines=[line], truncated=False)
        receipt = dict(**loc, written=[dict(line=1, line_id=line_id)], text=[text],
                       author=author.copy(), write_id=line["write_id"])
        return read, receipt, log

    def test_one_sign_off_only_clears_an_alternative(self):
        read, receipt, log = self.approval(statement="Approve the plan.")
        reviewers = ("person:sam", "person:alex")
        receipts = dict.fromkeys(reviewers, receipt)  # one receipt cannot count twice

        def review(rule):
            return check.decision_review(self.root, read, "plan", rule, reviewers, receipts)

        self.assertEqual(review("any"), ("approved", 1, 0))
        self.assertEqual(review("all"), ("hold", 1, 0))
        del receipts["person:sam"]
        self.assertEqual(review("all"), ("hold", 1, 0))
        log.unlink()  # even with the complete reader answer
        self.assertEqual(review("any"), ("hold", 0, 0))

    def test_policy_must_name_distinct_reviewers(self):
        for rule, reviewers in [("all", ()), ("all", ("person:alex", "person:alex")),
                                ("either", ("person:alex",))]:
            with self.assertRaises(ValueError):
                check.decision_review(self.root, "not_found", "plan", rule, reviewers, {})

    def test_departure_changes_permission_but_preserves_the_vote(self):
        read, receipt, log = self.approval(statement="Approve the plan.")
        alex = "person:alex"
        first, second = date(2026, 12, 2), date(2026, 12, 3)
        roles = {(alex, first): "member"}
        history = ("approved", 1, 0)

        def review(day, policy="current-member"):
            return check.authority_review(self.root, read, "plan", "any", (alex,), {alex: receipt},
                                          policy=policy, action_date=day, membership=roles)

        self.assertEqual(review(first), (history, "permitted"))
        self.assertEqual(review(second), (history, "hold"))
        self.assertEqual(review(second, "fixed-at-adoption"), (history, "permitted"))
        roles[alex, second] = "revoked"
        self.assertEqual(review(second), (history, "revoked"))
        self.assertEqual(review(second, "fixed-at-adoption"), (history, "permitted"))
        self.assertEqual(review(first), (history, "permitted"))
        roles[alex, second] = "unknown"
        self.assertEqual(review(second), (history, "hold"))
        with self.assertRaises(ValueError):
            review(second, "unknown")
        with self.assertRaises(ValueError):
            review(None)
        with self.assertRaises(ValueError):
            check.approval_review(self.root, read, receipt, alex, as_of="2026-12-03")
        log.unlink()
        for policy in ("fixed-at-adoption", "current-member"):
            self.assertEqual(review(first, policy), (("hold", 0, 0), "hold"))

    def test_a_later_write_cannot_authorize_an_earlier_action(self):
        read, receipt, log = self.approval(statement="Approve the plan.")
        # The local stamp still says December 2 when the UTC log rolls over.
        entry = json.loads(log.read_text())
        self.log(dict(entry, time="2026-12-03T00:01:00Z"))
        day, alex = date(2026, 12, 2), "person:alex"
        self.assertEqual(check.decision_review(
            self.root, read, "plan", "any", (alex,), {alex: receipt}), ("approved", 1, 0))
        for policy in ("fixed-at-adoption", "current-member"):
            self.assertEqual(check.authority_review(
                self.root, read, "plan", "any", (alex,), {alex: receipt},
                policy=policy, action_date=day, membership={(alex, day): "member"}),
                (("hold", 0, 0), "hold"))

    def test_unavailable_decisions_do_not_consult_membership(self):
        day, alex = date(2026, 12, 3), "person:alex"
        roles = mock.Mock()
        roles.get.side_effect = AssertionError

        def review(answer, policy="current-member"):
            return check.authority_review(
                self.root, answer, "plan", "any", (alex,), {alex: receipt},
                policy=policy, action_date=day, membership=roles)

        read, receipt, _ = self.approval(statement="Approve the plan.")
        self.assertEqual(review(read, "fixed-at-adoption"), (("approved", 1, 0), "permitted"))
        with mock.patch.object(check, "read_vault", side_effect=AssertionError):
            self.assertEqual(review("not_found"), (("hold", 0, 0), "hold"))
            read["truncated"] = True
            self.assertEqual(review(read), (("hold", 0, 0), "hold"))
            read["truncated"] = False
            read["loc"]["note"] = "other.md"
            self.assertEqual(review(read), (("hold", 0, 0), "hold"))
            read["loc"]["note"] = "plan.md"
            read["loc"]["vault"] = "person:sam"
            self.assertEqual(review(read), (("hold", 0, 0), "hold"))
        read, receipt, _ = self.approval(statement="Deny the plan.")
        self.assertEqual(review(read), (("denied", 0, 1), "denied"))

    def test_revoking_one_path_does_not_resolve_an_unknown_alternative(self):
        read, receipt, _ = self.approval(statement="Approve the plan.")
        day, alex, sam = date(2026, 12, 3), "person:alex", "person:sam"
        roles = {(alex, day): "revoked", (sam, day): "member"}

        def review(rule):
            return check.authority_review(
                self.root, read, "plan", rule, (alex, sam), {alex: receipt},
                policy="current-member", action_date=day, membership=roles)

        self.assertEqual(review("any"), (("approved", 1, 0), "hold"))
        self.assertEqual(review("all"), (("hold", 1, 0), "revoked"))
        roles[sam, day] = "revoked"  # no receipt, but this path is now closed too
        self.assertEqual(review("any"), (("approved", 1, 0), "revoked"))
        roles[alex, day] = "member"
        self.assertEqual(review("all"), (("hold", 1, 0), "revoked"))
        self.assertEqual(review("any"), (("approved", 1, 0), "permitted"))

    def test_revocation_and_refusal_only_close_their_own_paths(self):
        read, receipt, _ = self.approval(statement="Deny the plan.")
        day, alex, sam = date(2026, 12, 3), "person:alex", "person:sam"
        roles = {(alex, day): "revoked"}

        def review():
            return check.authority_review(
                self.root, read, "plan", "any", (alex, sam), {alex: receipt},
                policy="current-member", action_date=day, membership=roles)

        self.assertEqual(review(), (("hold", 0, 1), "hold"))
        roles[sam, day] = "revoked"
        self.assertEqual(review(), (("hold", 0, 1), "revoked"))

    def test_only_a_verified_refusal_can_rule_out_a_path(self):
        read, receipt, _ = self.approval(statement="Deny the plan.")
        reviewers = ("person:alex", "person:sam")
        receipts = {"person:alex": receipt}
        self.assertEqual(check.decision_review(
            self.root, read, "plan", "any", reviewers, receipts), ("hold", 0, 1))
        self.assertEqual(check.decision_review(
            self.root, read, "plan", "all", reviewers, receipts), ("denied", 0, 1))
        self.record().unlink()
        self.assertEqual(check.decision_review(
            self.root, read, "plan", "all", reviewers, receipts), ("hold", 0, 0))

    def test_unrelated_or_unavailable_decisions_disclose_no_sign_offs(self):
        read, receipt, _ = self.approval()  # a handover in plan.md
        receipts = {"person:alex": receipt}

        def review(answer, action):
            return check.decision_review(self.root, answer, action, "any",
                                         ("person:alex",), receipts)

        self.assertEqual(review(read, "plan"), ("hold", 0, 0))
        with mock.patch.object(check, "read_vault", side_effect=AssertionError):
            self.assertEqual(review(read, "handover"), ("hold", 0, 0))
            read, receipt, _ = self.approval(statement="Deny the plan.")
            receipts["person:alex"] = receipt
            self.assertEqual(review("not_found", "plan"), ("hold", 0, 0))
            read["loc"]["vault"] = "person:alex"
            self.assertEqual(review(read, "plan"), ("hold", 0, 0))

    def test_an_intact_reader_answer_cannot_replace_surviving_records(self):
        read, receipt, log = self.approval()

        def review():
            return check.approval_review(self.root, read, receipt, "person:alex")

        self.assertEqual(review(), [])
        self.record().unlink()
        self.assertEqual([item["kind"] for item in review()], ["author_record"])
        self.record()
        log.unlink()
        self.assertEqual([item["kind"] for item in review()], ["write_entry"])
        self.log(self.entry(1, 1, receipt["text"][0], after=receipt["checksum"]))
        self.assertEqual(review(), [])

    def test_approval_requires_the_named_person_and_the_exact_write(self):
        read, receipt, _ = self.approval()
        self.assertTrue(check.approval_review(self.root, read, receipt, "person:sam"))
        line = read["lines"][0]
        line["author"]["origin"] = "implicit"
        self.assertTrue(check.approval_review(self.root, read, receipt, "person:alex"))
        line["author"]["origin"] = "record"
        line["write_id"] = SESSION + ".2"
        self.assertTrue(check.approval_review(self.root, read, receipt, "person:alex"))
        line["write_id"] = receipt["write_id"]
        self.log(self.entry(1, 1, stamped("Something else.")))
        self.assertTrue(check.approval_review(self.root, read, receipt, "person:alex"))

    def test_a_delegated_write_cannot_stand_in_for_direct_approval(self):
        block = ("exograph-author/2\nkind=ai\nchain=person:alex > agent:scout\n"
                 "owners=agent:scout=person:alex\nidentity_trust=local\n"
                 "model=\nmodel_trust=\nharness=\nharness_trust=\n")
        scout = hashlib.sha256(block.encode()).hexdigest()[:8]
        self.put(f"org/.exograph/authors/{scout}.md",
                 f"---\ntype: author\nid: {scout}\nkind: ai\nactor: agent:scout\n"
                 "chain: person:alex > agent:scout\nowners: agent:scout=person:alex\n"
                 "identity_trust: local\ncreated: 2026-12-02\n---\n")
        # Even if the receipt and read both present Alex as the direct author,
        # the valid record on disk gives the write to Scout acting for Alex.
        read, receipt, _ = self.approval(scout, "scout")
        self.assertEqual(self.found(), ([], []))
        item, = check.approval_review(self.root, read, receipt, "person:alex")
        self.assertEqual(item["kind"], "attribution")

    def test_unavailable_is_neither_clear_nor_a_disclosure(self):
        read, receipt, _ = self.approval()
        with mock.patch.object(check, "read_vault", side_effect=AssertionError):
            self.assertIsNone(check.approval_review(self.root, "not_found", receipt, "person:alex"))
            read["truncated"] = True
            self.assertIsNone(check.approval_review(self.root, read, receipt, "person:alex"))
            read["truncated"] = False
            read["loc"]["vault"] = "person:sam"
            self.assertIsNone(check.approval_review(self.root, read, receipt, "person:alex"))

    def test_approval_needs_an_intact_record_and_unambiguous_line_and_entry(self):
        read, receipt, _ = self.approval()

        def reason():
            item, = check.approval_review(self.root, read, receipt, "person:alex")
            self.assertTrue(item["recover"])
            return item["kind"]

        record = self.record()
        record.write_text(record.read_text().replace("local", "credential"))
        self.assertEqual(reason(), "unfamiliar_record")
        self.record()
        entry = self.entry(1, 1, *receipt["text"], after=receipt["checksum"])
        self.log(entry, entry)
        self.assertEqual(reason(), "write_entry")
        self.log(dict(entry, after=SUM))
        self.assertEqual(reason(), "write_entry")
        self.log(entry)
        read["lines"] *= 2
        self.assertEqual(reason(), "attribution")

    def test_an_old_note_is_not_a_loss(self):
        self.note("- [fact] Unsigned (2026-10-01)", "- [fact] Old (by:claude 2026-10-02)",
                  "- [ ] todo")
        self.assertEqual(self.found(), ([], []))
        never = self.report["vaults"]["org"]["never_recorded"]
        self.assertEqual((never["lines_without_a_stamp"], never["stamps_without_an_author_id"]),
                         (1, 1))

    def test_only_observations_are_looked_at(self):
        line = stamped("quoted")
        self.note("---", f"title: {line}", line, "---", "```", line, "```", f"See {line}")
        self.note(line, name="org/sources/chat.md")
        self.note(line, name="org/.trash/old.md")
        self.assertEqual(self.found(), ([], []))

    def test_the_last_real_stamp_counts(self):
        self.note(stamped("old") + " (by:claude 2026-10-02)",
                  "- [fact] No such day (by:claude 2026) (by:alex@deadbeef 2026-02-30)",
                  "- [fact] In a link [[Example (by:alex@deadbeef 2026)]] (by:claude 2026)",
                  "- [fact] Around a link (by:alex@deadbeef[[Example]]2026)")
        self.assertEqual(self.found(), ([], []))
        for line in (stamped("a") + " (by:claude 2026-02-30)",
                     f"- [fact] No target [[#^0123456789ab|(by:alex@{ALEX} 2026)]]"):
            self.note(line)
            self.assertEqual(self.found(), ([], ["unlogged_lines"]), line)

    def test_a_stamp_too_close_to_an_anchor_is_unclear(self):
        # Which of these stamps counts depends on whether the server takes the anchor.
        seen = f"[[code://h/o/r/a.rs@abcdef0 (by:alex@{ALEX} 2026)]]"
        for line in (f"- [fact] {seen}", f"- [fact] {seen} [[code://h/b@ABCDEF0 (by:claude 2026)]]",
                     "- [fact] code://h/o/r/a.rs@abcdef0(by:claude 2026)",
                     f"- [fact] (by:claude 2026) code://h/o/r@abcdef0(by:alex@{ALEX} 2026)"):
            self.note(line)
            self.assertIn("unclear_stamp", self.found()[1], line)
        self.note(stamped("a") + " [[barcode://h/o/r/a.rs@abcdef0|(by:claude 2026)]]")
        self.assertEqual(self.found(), ([], ["unlogged_lines", "unclear_stamp"]))

    def test_a_source_title_may_look_like_a_stamp(self):
        # As real servers wrote these: their own stamp is the last outside links.
        def cited(text, title):
            return (f"- [fact] {text} #stated (by:alex@{ALEX} 2026-12-02) src:[[{title}]] "
                    "(2026-12-02)")

        anchor = "code://h/o/r/a.rs@" + "a" * 40
        for line in (cited(f"Check the timer {anchor}", "Recipe (by:claude 2026)"),
                     cited(f"Check the timer {anchor}", "About code://foo (by:claude 2026)"),
                     cited("No anchor here", "About code://foo (by:claude 2026)")):
            self.note(line)
            self.log(self.entry(1, 1, line))
            self.assertEqual(self.found(), ([], []), line)

    def test_a_read_line_names_a_write_whatever_the_order_says(self):
        self.note(stamped("a"))
        entry = self.entry(1, 2, stamped("a"))
        del entry["vault"]
        self.log(entry)
        self.log(self.read(1, 0, session=OTHER), vault="person/alex", session=OTHER)
        self.assertEqual(self.found(), (["write_entry"], ["write_entry"]))
        self.assertEqual((self.report["missing"][0]["writes"], self.report["missing"][0]["orders"]),
                         ([f"{OTHER}.1"], []))
        self.assertEqual(self.report["unexplained"][0]["orders"], [[1, 1]])

    def test_a_read_line_copied_to_another_vault_is_reported_once(self):
        self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), redacted=1))
        # Sam's first write is gone. That stays certain, wherever the copy is.
        entry = dict(self.entry(1, 2, stamped("a"), session=OTHER), vault="person/sam")
        self.log(entry, vault="person/sam", session=OTHER)
        self.record().rename(self.put(f"person/sam/.exograph/authors/{ALEX}.md", ""))
        self.record()
        self.log(self.read(1, 0), vault="person/sam")
        self.assertEqual(self.found(), (["write_entry"], []))
        for other in ("person/alex", "person/zoe"):
            copy = self.log(self.read(1, 0), vault=other)
            self.assertEqual(self.found(), (["write_entry"], ["read_line_twice"]))
            self.assertEqual(self.report["unexplained"][0]["holders"],
                             sorted([other, "person/sam"]))
            copy.unlink()

    def test_read_lines_in_conflict_are_grouped_by_the_vaults_that_share_them(self):
        self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), redacted=3))
        for vault, places in (("person/alice", (0, 2)), ("person/bob", (0, 2)),
                              ("team/bakers", (1,)), ("team/ovens", (1,))):
            self.log(self.read(1, *places), vault=vault)
        self.assertEqual(self.found(), ([], ["read_line_twice"] * 2))
        self.assertEqual([(item["holders"], item["places"]) for item in self.report["unexplained"]],
                         [(["person/alice", "person/bob"], [0, 2]),
                          (["team/bakers", "team/ovens"], [1])])
        # A copy that replaced the only line for place 1 leaves that note unnamed as well.
        for vault in ("team/bakers", "team/ovens"):
            self.log(self.read(1, 0, 2), vault=vault)
        self.assertEqual(self.found(), ([], ["read_line_twice", "read_line"]))

    def test_no_read_line_is_kept_in_org(self):
        # Everyone reads `org`, so a write never leaves out one of its notes.
        self.log(self.read(1, 0, vault="person/alex"))
        self.assertEqual(self.found(), ([], ["unfamiliar_log_lines"]))

    def test_a_log_line_in_the_right_form_is_taken_at_its_word(self):
        # A server would have refused this for its anchor. That is not checked: the log names
        # Sam's record, and it is not here.
        line = stamped("Check code://h/o/r/a.rs@abcdef0", SAM)
        self.note(line)
        self.log(self.entry(1, 1, line, author=SAM))
        self.assertEqual(self.found(), (["author_record"], []))

    def test_many_anchors_and_links_take_little_time(self):
        # Comparing each link with each anchor would take minutes.
        line = "- [fact] " + "code://h/o/r/a.rs@abcdef0 [[X]] " * 100000
        self.assertEqual(check.read_line(line), (None, False))

    def test_a_pasted_line_is_unexplained_and_not_missing(self):
        self.note(stamped("pasted", "00000000"))
        self.assertEqual(self.found(), ([], ["author_record", "unlogged_lines"]))

    def test_a_second_copy_of_a_logged_line_is_unexplained(self):
        self.note(stamped("a"), stamped("a"))
        self.log(self.entry(1, 1, stamped("a")))
        self.assertEqual(self.found(), ([], ["unlogged_lines"]))
        self.assertEqual(self.report["unexplained"][0]["lines"], 1)

    def test_a_record_named_by_an_entry_is_missing(self):
        self.note(stamped("a", SAM))
        self.log(self.entry(1, 1, stamped("a", SAM), author=SAM))
        self.assertEqual(self.found(), (["author_record"], []))
        whole = self.record("sam").read_text()
        self.assertEqual(self.found(), ([], []))
        for bad in ("", whole[:-5], whole.replace("human", "ai"), f"---\nid: {SAM}\n---\n",
                    whole.replace("kind: human\n", ""), whole.replace("\n", "\r\n"),
                    whole.replace("actor: person:sam", "actor: person:bob"),
                    whole.replace("created", "principal: sam\ncreated"),
                    whole.replace("2026-12-02", "yesterday"),
                    whole.replace("kind: human", 'kind: "human"')):
            self.record("sam").write_bytes(bad.encode())
            self.assertEqual(self.found(), ([], ["unfamiliar_record"]), bad)

    def test_a_quoted_or_salted_record_is_whole(self):
        # The server quotes a value that YAML would read as something else.
        def record(**changes):
            now = {key: value for key, value in dict(fields, **changes).items() if value}
            block = "exograph-author/2\n" + "".join(f"{key}={now.get(key, '')}\n" for key in (
                "kind", "chain", "owners", "identity_trust", "model", "model_trust", "harness",
                "harness_trust", "salt"))
            name = hashlib.sha256(block.encode()).hexdigest()[:8]
            body = "".join(f"{key}: {check.scalar(value)}\n" for key, value in now.items())
            return name, (f"---\ntype: author\nid: {check.scalar(name)}\n{body}"
                          "created: 2026-12-02\n---\n")

        fields = dict(kind="ai", actor="agent:scout", chain="person:alex > agent:scout",
                      owners="agent:scout=person:alex", identity_trust="local", model="Bakers'",
                      model_trust="client-reported", salt="0123456789abcdef")

        for model, written in (("Bakers'", "Bakers'"), ('a: "b"', '"a: \\"b\\""'),
                               ("null", '"null"'), ("1e5", '"1e5"'), ("a\\b", "a\\b"),
                               ("ye\u017f", "ye\u017f"), ("1_0", "1_0"),
                               ("- a\\b\x7f", '"- a\\\\b\\u007f"')):
            name, text = record(model=model)
            self.assertIn(f"\nmodel: {written}\n", text)
            self.assertEqual(check.record_version(name, text.encode()), 2, model)
            self.assertIsNone(check.record_version(name, text.replace("0123", "0124").encode()))
            # Without its quotes the value is not the text that was hashed.
            if written == f'"{model}"':
                self.assertIsNone(check.record_version(name, text.replace(written, model).encode()))
        two = "agent:scout > agent:tidy"
        for good in (dict(actor="agent:tidy", chain=two,
                          owners="agent:scout=person:alex; agent:tidy=team:ovens"),
                     dict(chain="agent:scout"), dict(model=None, model_trust=None),
                     dict(actor="person:alex", chain="person:alex", owners=None)):
            name, text = record(**good)
            self.assertEqual(check.record_version(name, text.encode()), 2, good)
        for bad in (dict(owners="agent:other=person:alex"), dict(owners=None),
                    dict(actor="agent:tidy", chain=two), dict(model=None), dict(model_trust=None),
                    dict(chain="agent:scout > agent:scout",
                         owners="agent:scout=person:alex; agent:scout=person:alex"),
                    dict(actor="person:sam", chain="person:alex > person:sam", owners=None),
                    dict(actor="agent:tidy", chain=two,
                         owners="agent:tidy=team:ovens; agent:scout=person:alex"),
                    dict(owners="agent:scout=person:alex; agent:scout=person:alex"),
                    dict(actor="agent:a8", chain=" > ".join(f"agent:a{i}" for i in range(9)),
                         owners="; ".join(f"agent:a{i}=person:alex" for i in range(9)))):
            name, text = record(**bad)
            self.assertIsNone(check.record_version(name, text.encode()), bad)

    def test_an_interrupted_write_and_its_retry_are_not_a_loss(self):
        # The first entry was logged, then the server stopped before its read line. The
        # retry logged both and wrote the note.
        after = self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), redacted=1, after=after))
        self.log(self.entry(1, 2, stamped("a"), redacted=1, after=after, session=OTHER),
                 session=OTHER)
        self.log(self.read(1, 0, session=OTHER), vault="person/alex", session=OTHER)
        self.assertEqual(self.found(), ([], []))

    def test_a_write_that_never_landed_is_not_a_loss(self):
        self.note("# Plan")
        self.log(self.entry(1, 1, stamped("a"), redacted=2))
        self.assertEqual(self.found(), ([], []))

    def test_a_batch_retried_in_parts_is_not_called_missing(self):
        # A write of two lines stopped before its read line, then each was written alone.
        before = "sha256:" + "1" * 64
        after = self.note(stamped("a"), stamped("b"))
        self.log(self.entry(1, 1, stamped("a"), stamped("b"), redacted=1, before=before,
                            after=after),
                 self.entry(2, 2, stamped("a"), before=before),
                 self.entry(3, 3, stamped("b"), before=SUM, after=after))
        self.assertEqual(self.found()[0], [])

    def test_a_logged_line_in_a_fence_still_counts(self):
        self.note("```", stamped("a"), "```")
        self.log(self.entry(1, 1, stamped("a"), redacted=1))
        self.assertEqual(self.found(), ([], ["read_line"]))

    def test_a_read_line_the_server_ignores_does_not_count(self):
        self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), redacted=1), self.read(1, 0))
        self.assertEqual(self.found(), ([], ["read_line", "unfamiliar_log_lines"]))
        self.log(self.entry(1, 1, stamped("a"), redacted=1))
        for line in (compact(self.read(1, 0)).replace(SUM, "sha256:0"),
                     compact(self.read(1, 0)).replace('"at":0', '"at":-0'),
                     compact(self.read(1, 0)).replace("0.md", ""),
                     compact(self.read(1)), compact(self.read(9, 0)).replace("0.md", ""),
                     compact(self.read(1, 0)).replace('"at":0', '"at":false')):
            self.log(line, vault="person/alex")
            self.assertEqual(self.found(), ([], ["read_line", "unfamiliar_log_lines"]), line)

    def test_read_notes_are_counted_by_place(self):
        self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), redacted=3))
        # The read-set has three places, so a fourth is not one of them.
        self.log(self.read(1, 0, 2), vault="person/alex")
        for places, found in (((3,), ["read_line"]), ((1,), []), ((1, 2), ["read_line_twice"]),
                              ((2, 3), ["read_line_twice", "read_line"])):
            self.log(self.read(1, *places), vault="team/ovens")
            self.assertEqual(self.found(), ([], found))
            if "read_line" in found:
                item = self.report["unexplained"][-1]
                self.assertEqual((item["named"], item["expected"]), (2, 3))

    def test_a_gap_in_the_write_order_is_missing(self):
        self.note(stamped("a"), stamped("b"))
        self.log(self.entry(1, 2, stamped("a")))
        self.log(self.entry(1, 6, stamped("b"), session=OTHER), session=OTHER)
        self.assertEqual(self.found(), (["write_entry"], []))
        item, = self.report["missing"]
        self.assertEqual((item["at_least"], item["orders"]), (4, [[1, 1], [3, 5]]))

    def test_numbers_repeated_by_two_clones_are_not_a_gap(self):
        self.note(stamped("a"), stamped("b"))
        self.log(self.entry(1, 1, stamped("a")))
        self.log(self.entry(1, 1, stamped("b"), session=OTHER), session=OTHER)
        self.assertEqual(self.found(), ([], []))

    def test_a_read_line_names_a_write_of_an_absent_vault(self):
        self.log(self.read(1, 0, vault="team/ovens"), vault="person/alex")
        self.assertEqual(self.found(), (["write_entry"], []))
        self.assertEqual(self.report["missing"][0]["vault"], "team/ovens")

    def test_a_skipped_session_number_is_unexplained(self):
        self.note(stamped("a"))
        self.log(self.entry(3, 1, stamped("a")))
        self.assertEqual(self.found(), ([], ["session_number"]))
        self.assertEqual(self.report["unexplained"][0]["writes"], 2)

    def test_only_a_line_as_a_server_writes_it_is_taken(self):
        self.note(stamped("a"))
        good = self.entry(1, 1, stamped("a"))
        text = compact(good)
        old = {key: value for key, value in good.items() if key not in ("order", "vault")}
        old["read_set"] = old.pop("served")
        for line in (good, old, text.replace('"vault"', '"credential":"0123456789abcdef","vault"')):
            self.log(line)
            self.assertEqual(self.found(), ([], []), line)
        for line in (text[:-9], "[1]", '"x"', json.dumps(good), text + "\r", text[:-1] + ',"v":1}',
                     text[:-1] + ',"x":1}', text[:-1] + ',"x":' + "[" * 9999 + "]" * 9999 + "}",
                     text.replace('"tools":{}', '"tools":{"read":"bad","read":1}'),
                     text.replace("#stated", "\\u0023stated"),
                     text.replace('"vault"', '"credential":"0a","vault"'),
                     *(dict(good, **bad) for bad in (
                         dict(v=True), dict(v=1.0), dict(order=0), dict(order=True),
                         dict(lines=[1]), dict(time="yesterday"), dict(time=5),
                         dict(time="2026-02-30T10:00:00Z"), dict(id=f"{SESSION}.0"),
                         dict(author="A"), dict(after="sha256:0"), dict(after=None),
                         dict(served=None), dict(served=dict(good["served"], notes={})),
                         dict(served=dict(good["served"], notes="")),
                         dict(served=dict(good["served"], notes=[dict(path="p", checksum="bad")])),
                         dict(served=dict(good["served"], tools=dict(search=1, read=1))),
                         dict(served=dict(good["served"], tools={"read": -1})),
                         dict(served=dict(good["served"], notes=[dict(path="p")])),
                         dict(note="x," * check.MAX_PIECES)))):
            self.log(line)
            self.assertEqual(self.found(), ([], ["unlogged_lines", "unfamiliar_log_lines"]),
                             str(line)[:200])

    def test_an_unfamiliar_line_may_be_the_one_that_seems_missing(self):
        self.note(stamped("a"), stamped("b"))
        self.log(self.entry(1, 1, stamped("a")), json.dumps(self.entry(2, 2, stamped("b"))),
                 self.entry(3, 3, stamped("b")))
        self.assertEqual(self.found(), ([], ["unfamiliar_log_lines", "write_entry",
                                             "session_number"]))

    def test_a_repeated_write_id_is_not_taken_twice(self):
        self.note(stamped("a"), stamped("b"))
        self.log(self.entry(1, 1, stamped("a")), self.entry(1, 2, stamped("b"), before=SUM))
        self.assertEqual(self.found(), ([], ["unlogged_lines", "unfamiliar_log_lines"]))

    def test_the_entry_that_landed_has_the_repeated_id(self):
        self.note(stamped("b"))
        self.log(self.entry(1, 1, stamped("a")),
                 self.entry(1, 2, stamped("b"), before=SUM, redacted=1))
        self.assertEqual(self.found(), ([], ["read_line", "unfamiliar_log_lines"]))

    def test_a_repeated_id_goes_to_the_entry_whose_author_is_there(self):
        self.note(stamped("a", SAM), stamped("b"))
        self.log(self.entry(1, 1, stamped("a", SAM), author=SAM),
                 self.entry(1, 2, stamped("b"), before=SUM, redacted=1))
        self.assertEqual(self.found(), (["author_record"], ["read_line", "unlogged_lines",
                                                            "unfamiliar_log_lines"]))

    def test_a_log_of_another_vault_or_session_proves_nothing(self):
        self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a")))
        log = self.log(self.entry(1, 4, stamped("b", SAM), author=SAM, session=OTHER),
                       self.read(1, 0, vault="team/ovens", session=OTHER),
                       vault="person/alex", session=OTHER)
        self.assertEqual(self.found(), (["write_entry"], ["unfamiliar_log_lines"]))
        self.assertEqual(self.report["missing"][0]["vault"], "team/ovens")
        log.rename(log.with_name("c" * 12 + ".jsonl"))
        self.assertEqual(self.found(), ([], ["unfamiliar_log_lines"]))

    def test_an_older_entry_may_be_a_copy_from_another_vault(self):
        self.note(stamped("a", SAM))
        self.record("sam")
        entry = self.entry(1, 3, stamped("a", SAM), author=SAM)
        del entry["vault"]
        self.log(entry)
        self.log(entry, vault="person/alex")
        self.assertEqual(self.found()[0], [])
        self.assertEqual([(item["kind"], item["vault"]) for item in self.report["unexplained"]],
                         [("author_record", "person/alex"), ("write_entry", "org"),
                          ("write_entry", "person/alex")])

    def test_an_entry_that_contradicts_its_own_lines_proves_nothing(self):
        self.note(stamped("a"))
        for line in (stamped("a"), "- [fact] a #stated (2026-12-02)", "a",
                     "- [fact] a (by:sam 2026-12-02)", "- depends_on [[   ]]",
                     "- depends_on [[Oven ]]", "- depends_on [[Oven#^0123456789ab]]",
                     f"- depends_on [[{'x' * 501}]]", "- depends_on [[Oven]] now"):
            self.log(self.entry(1, 1, line, author=SAM))
            self.assertEqual(self.found(), ([], ["unlogged_lines", "unfamiliar_log_lines"]), line)
        # A relation has no stamp to compare with.
        self.note("- depends_on [[Oven]]")
        self.log(self.entry(1, 1, "- depends_on [[Oven]]"))
        self.assertEqual(self.found(), ([], []))

    def test_repeated_read_lines_are_unfamiliar(self):
        self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), redacted=2))
        self.log(self.read(1, 0, 1), vault="person/alex")
        self.assertEqual(self.found(), ([], []))
        for lines in ([self.read(1, 0), self.read(1, 0, 1)], [self.read(1, 0, 1), self.read(1, 1)]):
            self.log(*lines, vault="person/alex")
            self.assertIn("unfamiliar_log_lines", self.found()[1])
        for places in ((1, 0), (0, 0, 1)):
            self.log(self.read(1, *places), vault="person/alex")
            self.assertEqual(self.found(), ([], ["read_line", "unfamiliar_log_lines"]))

    def test_entries_with_one_id_and_order_go_by_note(self):
        self.note(stamped("a"), name="org/a.md")
        self.note(stamped("z"), name="org/z.md")
        self.log(dict(self.entry(1, 1, stamped("z")), note="z.md"),
                 dict(self.entry(1, 1, stamped("a"), redacted=1), note="a.md"))
        self.assertEqual(self.found(), ([], ["read_line", "unlogged_lines",
                                             "unfamiliar_log_lines"]))
        self.assertEqual(self.report["unexplained"][1]["notes"], {"z.md": 1})

    def test_only_white_space_at_the_end_of_a_line_is_ignored(self):
        self.log(self.entry(1, 1, stamped("a")))
        for end, found in ((" \u00a0\u3000", []), ("\x1f", ["unlogged_lines"])):
            self.note(stamped("a") + end)
            self.assertEqual(self.found(), ([], found), repr(end))

    def test_an_oversized_line_is_never_skipped_in_silence(self):
        self.note(stamped("a"), stamped("b"))
        with mock.patch.object(check, "MAX_LOG_LINE", 1000):
            self.log(self.entry(1, 1, stamped("a")), " " * 3000 + "x",
                     self.entry(3, 3, stamped("b")))
            self.assertEqual(self.found(), ([], ["unfamiliar_log_lines", "write_entry",
                                                 "session_number"]))

    def test_a_repeated_read_line_takes_room_too(self):
        self.note(stamped("a"), stamped("b"))
        self.log(self.entry(1, 1, stamped("a"), redacted=1),
                 self.entry(2, 2, stamped("b"), before=SUM, redacted=1))
        size = check.read_size(self.read(1, 0))
        for again in (self.read(1, 0), compact(self.read(1, 0)) + "\u00a0\r"):
            self.log(self.read(1, 0), again, self.read(2, 0), vault="person/alex")
            for room, found in ((3 * size, []), (3 * size - 1, ["log_limit"])):
                with mock.patch.object(check, "MAX_READS", room):
                    self.assertEqual(self.found(), ([], ["unfamiliar_log_lines", *found]))

    def test_a_log_larger_than_the_server_reads_is_for_review(self):
        self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), redacted=1))
        self.log(self.read(1, 0), vault="person/alex")
        self.assertEqual(self.found(), ([], []))
        for limit in ("MAX_ENTRIES", "MAX_READS"):
            with mock.patch.object(check, limit, 300):
                self.assertEqual(self.found(), ([], ["log_limit"]))

    def test_a_note_too_large_to_index_is_only_counted(self):
        self.note(stamped("a"), "x" * check.MAX_NOTE)
        self.assertEqual(self.found(), ([], []))
        self.assertEqual(self.report["vaults"]["org"]["oversize_notes"], 1)

    def test_a_log_where_the_server_does_not_look_is_not_there(self):
        self.note(stamped("a"))
        log = self.log(self.entry(1, 1, stamped("a")))
        log.rename(self.org / ".exograph/writes" / log.name)
        self.assertEqual(self.found(), ([], ["unlogged_lines"]))

    def test_the_inventory_lets_a_log_grow_and_nothing_else(self):
        self.note(stamped("a"))
        log = self.log(self.entry(1, 1, stamped("a")))
        source = self.put("org/sources/import.jsonl", "{}\n")
        before = check.inventory(self.root)

        def differs():
            return [[(Path(item["file"]).name, item["state"]) for item in found]
                    for found in check.compare(self.root, before)]

        log.write_text(log.read_text() + compact(self.entry(2, 2, stamped("b"))) + "\n")
        self.assertEqual(differs(), [[], []])
        # A source is not a log, and an edited note is no proof of a lost record.
        source.write_text("{}\n{}\n")
        self.note("# Plan", stamped("a"))
        self.assertEqual(differs(), [[], [("plan.md", "changed"), ("import.jsonl", "changed")]])
        record = self.record()
        kept = record.rename(self.root / "record.md")
        record.symlink_to(kept)
        log.write_text(log.read_text()[1:])
        self.assertEqual(differs()[0], [(record.name, "absent")])
        self.assertIn((log.name, "changed"), differs()[1])
        # Without its last line end a log still holds every line.
        log.write_text(compact(self.entry(1, 1, stamped("a"))))
        change, = (item for item in check.compare(self.root, before)[1]
                   if item["file"].endswith(log.name))
        self.assertEqual((change["state"], change["lines_before"], change["lines_now"]),
                         ("changed", 1, 1))

    def test_the_command(self):
        self.note(stamped("a"))
        log = self.log(self.entry(1, 1, stamped("a")))
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        saved = Path(elsewhere.name, "inventory.json")
        self.assertEqual(self.main("--save", self.org / "inventory.json")[0], 2)
        self.assertFalse((self.org / "inventory.json").exists())
        code, text = self.main("--save", saved)
        self.assertEqual((code, text.splitlines()[-1][:13]), (0, "NO LOSS FOUND"))
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.main("--save", saved)[0], 2)
        self.assertEqual(self.main("--previous", saved)[0], 0)
        self.note(stamped("a"), "More.")
        code, text = self.main("--previous", saved)
        self.assertEqual((code, text.splitlines()[-1][:6]), (1, "REVIEW"))
        log.unlink()
        code, text = self.main()
        self.assertEqual((code, text.splitlines()[-1][:6]), (1, "REVIEW"))
        code, text = self.main("--previous", saved, "--json")
        self.assertEqual((code, json.loads(text)["verdict"]), (1, "INCOMPLETE"))
        whole = saved.read_text()
        wrong = json.loads(whole)
        wrong[f"vaults/org/.exograph/authors/{ALEX}.md"]["lines"] -= 1
        impossible = json.dumps({"a": dict(bytes=1, lines=12, sha256="0" * 64)})
        for bad in ("{}", "[]", "[1]", '{"a": 1}', '{"a": {"lines": 12}}', "x", impossible,
                    impossible.replace("1", "0").replace("02", "0"), json.dumps(wrong),
                    "[" * 100000):
            saved.write_text(bad)
            self.assertEqual(self.main("--previous", saved)[0], 2, bad)
        # With the last vault gone, the inventory still knows what was in it.
        saved.write_text(whole)
        shutil.rmtree(self.root / "vaults")
        self.assertEqual(self.main()[0], 2)
        code, text = self.main("--previous", saved, "--json")
        self.assertEqual([item["state"] for item in json.loads(text)["missing"]], ["absent"] * 2)

    def test_nothing_to_check_is_an_error(self):
        with tempfile.TemporaryDirectory() as empty:
            self.root = Path(empty)
            self.assertEqual(self.main()[0], 2)
            (self.root / "vaults").mkdir()
            self.assertEqual(self.main()[0], 2)
            # An inventory that lists nothing could not be compared with.
            (self.root / "vaults/org").mkdir()
            with tempfile.TemporaryDirectory() as elsewhere:
                saved = Path(elsewhere, "inventory.json")
                self.assertEqual(self.main("--save", saved)[0], 2)
                self.assertFalse(saved.exists())


if __name__ == "__main__":
    unittest.main()
