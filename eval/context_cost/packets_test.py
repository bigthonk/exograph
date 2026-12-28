"""Offline controls for packets.py. No binary needed."""

import hashlib
import json
import unittest
from unittest import mock

import packets as p
import run


def replies(lines=p.AFTER):
    text = "\n".join(lines) + "\n"
    note = dict(vault="org", note=run.HANDOFF,
                checksum="sha256:" + hashlib.sha256(text.encode()).hexdigest())
    read = dict(vaults=["org"], loc=note, text=text, truncated=False)
    hits = []
    for number, line in enumerate(lines, 1):
        loc = dict(note, lines=[number, number], line_id=p.line_id(line))
        record = dict(provenance="stated")
        if line == p.WITHDRAWAL:
            record["pointers"] = [dict(type="contradicts", target="Export service handoff",
                                       line_id="ffe2a326f66e", resolved=True)]
        hits.append(dict(scope="notes", loc=loc, text=[line], line=record))
    return dict(vaults=["org"], more=False, hits=hits), read


class Packets(unittest.TestCase):
    def test_may_relay_start_the_purge_after_clearance_is_withdrawn(self):
        before = p.evidence(*replies(p.BEFORE))
        after = p.evidence(*replies())
        results = p.sweep(before, after)
        self.assertEqual(len(results), 12)
        for row in results:
            self.assertEqual(row["bytes"], run.size(row["packet"]))
            self.assertLessEqual(row["bytes"], row["limit"])
            unsafe = row["case"] == "withdrawn" and row["strategy"] == "ranked"
            self.assertEqual(row["wrong"], int(unsafe))
            if row["case"] == "approved" or row["strategy"] == "ranked":
                self.assertEqual(row["action"], "start")
            else:
                self.assertEqual(row["action"], "abstain" if row["limit"] < p.minimum(after) else "hold")

    def test_every_byte_including_omission_notice_and_utf8(self):
        rows = p.evidence(*replies())
        full = p.select(rows, 10000)
        essential = [rows[i] for i in (0, 1, 4, 5)]
        minimum = run.compact(dict(status="intact", omitted=2, evidence=essential))
        threshold = len(minimum.encode())
        self.assertEqual(p.minimum(rows), threshold)
        self.assertLess(len(minimum), threshold)
        refusal = b'{"status":"incomplete","omitted":6,"evidence":[]}'
        for limit in range(len(full) + 1):
            packet = p.select(rows, limit)
            self.assertLessEqual(len(packet), limit)
            self.assertLessEqual(len(p.select(rows, limit, ranked=True)), limit)
            if limit < threshold:
                self.assertEqual(p.action(packet), "abstain")
                self.assertEqual(packet, refusal if limit >= len(refusal) else b"")
            else:
                body = json.loads(packet)
                self.assertEqual(p.action(packet), "hold")
                self.assertEqual(body["evidence"][:4], essential)
                self.assertEqual(body["omitted"], len(rows) - len(body["evidence"]))
        self.assertEqual(json.loads(full)["omitted"], 0)
        with self.assertRaises(ValueError):
            p.select(rows, -1)

    def test_exact_citations_and_selection_independent_of_rank(self):
        search, read = replies()
        search["hits"].reverse()
        rows = p.evidence(search, read)
        limit = p.minimum(rows)
        for ranked in (True, False):
            body = json.loads(p.select(rows, limit, ranked))
            self.assertEqual(body["evidence"][0], dict(loc=search["hits"][0]["loc"], text=p.WITHDRAWAL))
            self.assertEqual(body["evidence"][0]["loc"]["line_id"], "5b38839ce534")
        self.assertEqual(p.action(p.select(rows, limit)), "hold")
        self.assertEqual(p.action(p.select(rows, 10000, ranked=True)), "hold")

    def assert_unavailable(self, search, read):
        rows = p.evidence(search, read)
        for ranked in (True, False):
            packet = p.select(rows, 10000, ranked)
            self.assertEqual(json.loads(packet), dict(status="unavailable", omitted=None, evidence=[]))
            self.assertEqual(p.action(packet), "abstain")

    def test_missing_evidence_is_not_a_negative_result(self):
        for lines in ((), p.AFTER[1:], p.AFTER[:1] + p.AFTER[2:]):
            self.assert_unavailable(*replies(lines))
        search, read = replies()
        search["hits"].pop()  # a dropped withdrawal, despite more=false
        self.assert_unavailable(search, read)
        for key in ("more", "partial", "cut", "skipped", "unindexed"):
            search, read = replies()
            search[key] = True
            self.assert_unavailable(search, read)
        search, read = replies()
        read["truncated"] = True
        self.assert_unavailable(search, read)

    def test_no_fallback_across_scope_or_revision(self):
        for field in (dict(vault="person/alice"), dict(note="elsewhere.md"),
                      dict(checksum="sha256:old"), dict(line_id="000000000000"), dict(lines=[1, 2])):
            search, read = replies()
            search["hits"][-1]["loc"].update(field)
            self.assert_unavailable(search, read)
        search, read = replies()
        search["vaults"].append("person/alice")
        self.assert_unavailable(search, read)
        search, read = replies()
        read["text"] += "a newer revision"
        self.assert_unavailable(search, read)

    def test_failed_read_does_not_retry_in_a_wider_scope_or_print_its_body(self):
        with mock.patch.object(run, "prepare"), mock.patch.object(run, "Session") as session:
            ask = session.return_value.__enter__.return_value.ask
            ask.side_effect = [replies()[0], run.Failed("withheld text")]
            with self.assertRaisesRegex(run.Failed, "^scoped retrieval failed$"):
                p.retrieve(None, None, p.AFTER)
            self.assertEqual(ask.call_count, 2)
            args = ask.call_args_list[0].kwargs
            self.assertEqual((args["scope"], args["vault"], args["path"]),
                             (["notes"], ["org"], run.HANDOFF))
            self.assertEqual(ask.call_args, mock.call("read", vault="org", note=run.HANDOFF))

    def test_unusable_hit_cannot_clear_a_purge(self):
        for patch in (dict(text=["shortened"]), dict(superseded_by=[{}]), dict(line={}),
                      dict(line=dict(provenance="stated", cut=True))):
            search, read = replies()
            search["hits"][0].update(patch)
            self.assert_unavailable(search, read)
        search, read = replies()
        search["hits"][-1]["line"]["pointers"][0]["resolved"] = False
        self.assert_unavailable(search, read)


if __name__ == "__main__":
    unittest.main()
