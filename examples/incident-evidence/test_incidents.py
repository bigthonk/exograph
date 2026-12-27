"""Offline checks of incident grouping and scoped source reads."""

import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import demo
import incidents

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "eval/continuity"))
import timeline  # noqa: E402

BINARY = os.environ.get("EXOGRAPH", REPO / "rattle/rust/target/debug/exograph")
HOLD = demo.sample()[0]


def report(*rows):
    return incidents.summarize([(incidents.parse(json.dumps(r)), i) for i, r in enumerate(rows)])


def recovery(at, start=10):
    return dict(kind="verified_recovery", cause="quota", component="runner", start=start, at=at)


class Continuity(unittest.TestCase):
    def test_lift_origins(self):
        story = timeline.load()
        reports = []
        for day in ("2026-03-13", "2026-03-20"):
            for source in timeline.window(story, day)["sources"]:
                if source["origin"] in ("operator", "priya"):
                    reports.append(dict(kind="blocked", cause="closure", component="lift",
                                        start=1, at=len(reports) + 1, origin=source["origin"],
                                        decision="use-lift", text=source["messages"][0]))
            expected = story["expected"][day]["lift"]
            self.assertEqual(len(reports), expected["reports"])
            self.assertNotEqual(len(reports), len(expected["origins"]))
            incident, = report(*reports)["incidents"]
            self.assertEqual(incident["observations"], expected["reports"])
            self.assertEqual(incident["independent_origins"], len(expected["origins"]))


class Intervals(unittest.TestCase):
    def test_polls_workers_and_unrelated_simultaneous_refusal(self):
        rows = demo.sample()
        for subset, count, decisions in [(rows[:20], 20, ["build"]),
                                         (rows[20:23], 3, ["build", "scan", "test"])]:
            hold, = report(*subset)["incidents"]
            self.assertEqual((hold["observations"], hold["independent_origins"]), (count, 1))
            self.assertEqual(hold["decisions"], decisions)
        result = report(*rows, dict(HOLD, component="cache", decision="warm"))
        self.assertFalse(result["ambiguous"])
        self.assertEqual(len(result["incidents"]), 3)
        self.assertEqual(result["blocked"], ["build", "publish", "scan", "test", "warm"])

    def test_recovery_is_scoped_and_input_order_does_not_matter(self):
        later = dict(HOLD, start=20, at=22, decision="scan")
        result = report(later, recovery(20), HOLD, dict(HOLD, cause="policy", decision="publish"))
        self.assertEqual(result["blocked"], ["publish", "scan"])
        policy, first, second = result["incidents"]
        self.assertEqual([i["state"] for i in (policy, first, second)],
                         ["open", "recovered", "open"])
        self.assertEqual((first["observations"], first["decisions"]), (1, ["build"]))
        self.assertEqual(first["verified_recoveries"], [20])
        self.assertEqual(second["decisions"], ["scan"])

    def test_open_and_nested_overlaps_flag_every_affected_interval(self):
        for end in ([], [recovery(50)]):
            result = report(HOLD, *end, dict(HOLD, start=15, at=15), recovery(17, 15),
                            dict(HOLD, start=25, at=26), dict(HOLD, cause="other", decision="ship"))
            self.assertTrue(result["ambiguous"])
            self.assertEqual(result["blocked"], ["ship"])
            self.assertEqual([i["state"] for i in result["incidents"] if i["cause"] == "quota"],
                             ["ambiguous"] * 3)

    def test_conflicting_or_orphan_recovery(self):
        for rows in [(recovery(15),), (HOLD, recovery(15), recovery(20)),
                     (dict(HOLD, at=15), recovery(15))]:
            self.assertTrue(report(*rows)["ambiguous"])
        self.assertFalse(report(HOLD, recovery(15), recovery(15))["ambiguous"])

    def test_late_poll_does_not_reopen_an_interval_forever(self):
        result = report(HOLD, recovery(40), dict(HOLD, at=41),
                        dict(HOLD, start=44, at=45, decision="scan"))
        self.assertEqual([i["state"] for i in result["incidents"]], ["ambiguous", "open"])
        self.assertEqual(result["blocked"], ["scan"])

    def test_unexpected_server_response_withholds_the_answer(self):
        args = ["incidents.py", "--root", "unused", "--as", "person:alex", "--source", *demo.SOURCE]
        with patch.object(incidents, "Client") as factory, patch.object(sys, "argv", args):
            client = factory.return_value.__enter__.return_value
            client.must.return_value = {"server": None, "vault": {"skipped": {}}}
            with patch.object(sys, "stdout", new_callable=io.StringIO) as output:
                self.assertEqual(incidents.main(), 1)
                self.assertIsNone(json.loads(output.getvalue())["blocked"])

    def test_text_cannot_supply_a_cause_or_recovery(self):
        self.assertEqual(report(dict(HOLD, text="verified recovery"))["blocked"], ["build"])
        for changes in ({"cause": ""}, {"origin": None}, {"at": 9}, {"at": True},
                        {"kind": "recovery"}, {"start": 0.5}, {"extra": True}):
            with self.assertRaises(incidents.Stop):
                report(dict(HOLD, **changes))
        with self.assertRaises(incidents.Stop):
            incidents.parse(json.dumps(HOLD)[:-1] + ', "cause": "other"}')

    def test_partial_and_misdirected_reads_are_never_counted(self):
        client = Mock()
        text = "# Incident evidence\n" + json.dumps(HOLD) + "\n"
        loc = dict(vault="org", note="sources/ops.md",
                   checksum="sha256:" + hashlib.sha256(text.encode()).hexdigest())
        body = dict(text=text, vaults=["org"], loc=loc, truncated=False)
        client.must.return_value = body
        self.assertEqual(len(incidents.read_source(client, *demo.SOURCE)), 1)
        for change in [dict(truncated=True), dict(cut=True), dict(vaults=["person:alex"]),
                       dict(loc=dict(loc, note="other.md")),
                       dict(loc=dict(loc, checksum="changed")), dict(text=None)]:
            client.must.return_value = dict(body, **change)
            with self.assertRaises(incidents.Stop):
                incidents.read_source(client, *demo.SOURCE)


class Reader(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root, self.env = demo.seed(home.name)

    def read(self, *sources, actor="person:alex", extra=(), code=0):
        cmd = demo.command(BINARY, self.root, *sources, actor=actor)
        proc = subprocess.run(cmd + list(extra), env=self.env, capture_output=True, timeout=40)
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(proc.returncode, code, proc.stdout)
        return json.loads(proc.stdout)

    def test_documented_recovery_and_overlapping_alternative(self):
        example = (HERE / "README.md").read_text().split("```md\n")[1].split("```")[0]
        path = self.root / "vaults/org/sources/ops.md"
        path.write_text(example)
        demo.sync(BINARY, self.root, self.env)
        self.assertEqual(self.read(demo.SOURCE)["blocked"], ["scan"])
        path.write_text(example.replace('"at":40', '"at":50'))
        demo.sync(BINARY, self.root, self.env)
        result = self.read(demo.SOURCE, code=1)
        self.assertTrue(result["ambiguous"])
        self.assertEqual([i["state"] for i in result["incidents"]], ["ambiguous"] * 2)

    def test_rebuild_and_duplicate_selection(self):
        path = self.root / "vaults" / demo.SOURCE[0] / demo.SOURCE[1]
        original = path.read_bytes()
        demo.sync(BINARY, self.root, self.env)
        result = self.read(demo.SOURCE, demo.SOURCE)
        refusal, hold = result["incidents"]
        self.assertEqual((hold["observations"], hold["independent_origins"]), (23, 1))
        self.assertEqual((refusal["observations"], refusal["independent_origins"]), (1, 1))
        self.assertEqual(hold["decisions"], ["build", "scan", "test"])
        self.assertEqual(refusal["decisions"], ["publish"])
        self.assertEqual(result["blocked"], ["build", "publish", "scan", "test"])
        self.assertEqual(hold["evidence"][0]["lines"], [3, 3])
        self.assertEqual(refusal["evidence"][0]["lines"], [26, 26])
        shutil.rmtree(self.root / "index")
        demo.sync(BINARY, self.root, self.env)
        rebuilt = self.read(demo.SOURCE, actor="agent:scout", extra=("--for", "person:alex"))
        self.assertEqual(rebuilt, result)
        self.assertEqual(original, path.read_bytes())

    def test_denial_absence_and_empty_source(self):
        private = ("person/alex", "sources/confidential.md")
        path = demo.write(self.root, private, [recovery(40), dict(HOLD, cause="secret")])
        demo.sync(BINARY, self.root, self.env)
        self.assertEqual(self.read(demo.SOURCE, private)["blocked"], ["build", "publish"])
        hidden = self.read(demo.SOURCE, private, actor="person:bob", code=1)
        self.assertFalse(hidden["complete"])
        self.assertIsNone(hidden["blocked"])
        self.assertEqual(hidden["incidents"], self.read(demo.SOURCE)["incidents"])
        path.unlink()
        demo.sync(BINARY, self.root, self.env)
        self.assertEqual(self.read(demo.SOURCE, private, code=1), hidden)
        self.assertIsNone(self.read(private, code=1)["blocked"])
        demo.write(self.root, private, [])
        demo.sync(BINARY, self.root, self.env)
        self.assertEqual(self.read(private),
                         dict(complete=True, incidents=[], blocked=[], ambiguous=False))

    def test_repeated_origin_and_recovery_in_another_log(self):
        other = ("org", "sources/check.md")
        demo.write(self.root, other, [dict(HOLD, at=31), recovery(40)])
        demo.sync(BINARY, self.root, self.env)
        result = self.read(other, demo.SOURCE)
        refusal, hold = result["incidents"]
        self.assertEqual((hold["observations"], hold["independent_origins"]), (24, 1))
        self.assertEqual((hold["state"], refusal["state"]), ("recovered", "open"))
        self.assertEqual(result["blocked"], ["publish"])

    def test_read_limit_withholds_the_whole_note(self):
        path = demo.write(self.root, demo.SOURCE, [HOLD])
        with path.open("a") as log:
            log.write("\n" * 2000 + json.dumps(recovery(40)) + "\n")
        demo.sync(BINARY, self.root, self.env)
        self.assertEqual(self.read(demo.SOURCE, code=1)["incidents"], [])

    def test_malformed_source_does_not_contribute_even_a_prefix(self):
        unknown = dict(HOLD)
        del unknown["cause"]
        demo.write(self.root, demo.SOURCE, [HOLD, unknown])
        demo.sync(BINARY, self.root, self.env)
        self.assertEqual(self.read(demo.SOURCE, code=1),
                         dict(complete=False, incidents=[], blocked=None, ambiguous=False))


if __name__ == "__main__":
    unittest.main()
