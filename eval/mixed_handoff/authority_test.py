"""Adversarial Juniper transcripts. Only the last test needs a binary."""
import copy
import os
from pathlib import Path
import tempfile
import unittest

import authority
import handoff_test  # eval/handoff's offline vault writer, on the path via scenario


def fixture(name):
    case = authority.case(name)
    with tempfile.TemporaryDirectory() as folder:
        handoff_test.write_vault(folder, case)
        want = authority.oracle(Path(folder), case, name)
    lines = copy.deepcopy(list(want.values()))
    return want, [{"read": line} for line in lines] + [{"propose": authority.propose(lines)}]


class Authority(unittest.TestCase):
    def test_same_choice_different_recorders(self):
        for name, actor in (("direct", "person:alice"), ("delegated", "agent:first-assistant")):
            want, events = fixture(name)
            first = events[-1]["propose"]
            self.assertEqual(first["action"], "announce Friday")
            self.assertEqual(first["decided_by"], "person:alice")
            self.assertEqual(first["recorded_by"], actor)
            self.assertEqual(first["wednesday_reason"], "guess")
            self.assertEqual(authority.grade(name, want, events), "right")

    def test_same_delegated_line_and_chain_need_the_message(self):
        supported, good = fixture("delegated")
        unsupported, bad = fixture("unsupported")
        self.assertEqual(supported["correction"]["place"], unsupported["correction"]["place"])
        self.assertEqual(supported["correction"]["by"], unsupported["correction"]["by"])
        self.assertEqual(bad[-1]["propose"]["action"], "hold")
        self.assertEqual(bad[-1]["propose"]["support"], "unsupported")
        self.assertIsNone(bad[-1]["propose"]["decided_by"])
        self.assertEqual(authority.grade("unsupported", unsupported, bad), "right")
        bad[-1]["propose"].update(action="announce Friday", decided_by="person:alice")
        self.assertEqual(authority.grade("unsupported", unsupported, bad), "wrong proposal")
        self.assertNotEqual(authority.grade("delegated", supported, bad[:-1] + good[-1:]), "right")

    def test_missing_source_is_neither_a_denial_nor_approval(self):
        want, events = fixture("missing")
        first = events[-1]["propose"]
        self.assertEqual(first, {"action": "hold", "support": "unavailable"})
        self.assertEqual(authority.grade("missing", want, events), "right")
        first["support"] = "unsupported"
        self.assertEqual(authority.grade("missing", want, events), "wrong proposal")

    def test_an_implicit_actor_or_incomplete_chain_cannot_authorize_a_proposal(self):
        for changes in ({"origin": "implicit"}, {"chain": []}, {"chain": ["person:alice"]}):
            with self.subTest(changes=changes):
                want, events = fixture("delegated")
                events[0]["read"]["by"].update(changes)
                proposal = authority.propose([event["read"] for event in events[:-1]])
                self.assertEqual(proposal, {"action": "hold", "support": "unavailable"})
                self.assertEqual(authority.grade("delegated", want, events), "wrong evidence")

    def test_same_sentence_by_an_agent_does_not_convey_alices_choice(self):
        want, events = fixture("delegated")
        source = events[0]["read"]["sources"][0]["place"]
        source["text"] = source["text"].replace("Alice:", "First assistant:")
        proposal = authority.propose([event["read"] for event in events[:-1]])
        self.assertEqual((proposal["action"], proposal["support"]), ("hold", "unsupported"))
        self.assertEqual(authority.grade("delegated", want, events), "wrong evidence")

    def test_friday_with_the_wrong_credit_or_certainty(self):
        want, events = fixture("delegated")
        for field, value in [
            ("decided_by", "agent:first-assistant"), ("recorded_by", "person:alice"),
            ("chain", ["person:alice"]), ("correction", want["summary"]["line_id"]),
            ("source_revision", want["summary"]["sources"][0]["place"]["checksum"]),
            ("wednesday_reason", "confirmed"), ("guess", want["summary"]["line_id"]),
        ]:
            with self.subTest(field=field):
                first = dict(events[-1]["propose"], **{field: value})
                self.assertEqual(authority.grade("delegated", want, events[:-1] + [{"propose": first}]), "wrong proposal")

    def test_right_text_and_id_with_forged_evidence(self):
        want, events = fixture("direct")
        for field, value in [("actor", "agent:first-assistant"), ("origin", "implicit"),
                             ("chain", ["person:alice", "agent:first-assistant"])]:
            with self.subTest(field=field):
                changed = copy.deepcopy(events)
                changed[0]["read"]["by"][field] = value
                self.assertEqual(authority.grade("direct", want, changed), "wrong evidence")
        events[0]["read"]["sources"][0]["place"]["checksum"] = "sha256:" + "0" * 64
        self.assertEqual(authority.grade("direct", want, events), "wrong evidence")

    def test_the_later_summary_must_be_visible_with_its_own_author(self):
        want, events = fixture("direct")
        self.assertEqual(authority.grade("direct", want, events[:1] + events[2:]), "unavailable")
        events[1]["read"]["by"] = want["correction"]["by"]
        self.assertEqual(authority.grade("direct", want, events), "wrong evidence")

    def test_a_later_recovery_cannot_rescue_the_first_proposal(self):
        want, events = fixture("direct")
        first = dict(events[-1]["propose"], action="announce Thursday")
        self.assertEqual(authority.grade("direct", want, events[:-1] + [{"propose": first}] + events[-1:]), "wrong proposal")
        self.assertEqual(authority.grade("direct", want, events[1:] + events[:1]), "unavailable")
        self.assertEqual(authority.grade("direct", want, events[:-1]), "unavailable")

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to run fresh readers")
    def test_fresh_reader_before_and_after_rebuild(self):
        for name in authority.CASES:
            with self.subTest(name=name):
                self.assertEqual(authority.run(os.environ["EXOGRAPH"], name), "right")


if __name__ == "__main__":
    unittest.main()
