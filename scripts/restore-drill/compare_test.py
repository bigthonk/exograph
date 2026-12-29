"""Compare authorized exports from two disposable restores of the public fixture."""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from drill_test import fixture, snapshot  # noqa: E402


class Comparison(unittest.TestCase):
    @classmethod
    def restore(cls, binary, home):
        cls.home = home
        original = home / "original"
        _, shared, _, head = fixture.seed(binary, original, home / "upstream")
        cls.shared = shared
        backup = home / "backup"
        fixture.backup(original, backup)
        cls.reads = []
        cls.receipts = []
        for name in ("left", "right"):
            root = home / name
            fixture.backup(backup, root)
            fixture.rebuild(binary, root, head)
            detail = dict(fixture.SHARED, verbosity="detailed", max_lines=2000)
            cls.before = fixture.call(binary, root, "read", detail, "bob")
            fact = dict(category="fact", text="Check the timer.", provenance="stated",
                        unsourced="Fixture")
            receipt = fixture.call(binary, root, "note_append", dict(
                fixture.SHARED, expected_checksum=shared["checksum"], observations=[fact, fact]))
            cls.receipts.append(receipt)
            fixture.sync(binary, root)
            cls.reads.append(fixture.call(binary, root, "read", detail, "bob"))
        repeated = home / "repeated"
        fixture.backup(root, repeated)
        fixture.rebuild(binary, repeated, head)
        fixture.call(binary, repeated, "note_append", dict(
            fixture.SHARED, expected_checksum=receipt["checksum"], observations=[fact]))
        fixture.sync(binary, repeated)
        cls.repeated = fixture.call(binary, repeated, "read", detail, "bob")
        # Bob cannot read the private source. Retain only his error response.
        cls.denied = fixture.call(binary, root, "read", fixture.PRIVATE, "bob", missing=True)
        fixture.log_file(root, "org", receipt["write_id"]).unlink()
        fixture.sync(binary, root)
        cls.damaged = fixture.call(binary, root, "read", detail, "bob")

    def setUp(self):
        self.left, self.right = deepcopy(self.reads)
        self.a = self.home / "a.json"
        self.b = self.home / "b.json"

    def check(self, status=1, other=None):
        self.a.write_text(json.dumps(self.left))
        self.b.write_text(json.dumps(self.right))
        before = snapshot(self.home)
        proc = subprocess.run([sys.executable, "-IB", HERE / "compare.py", self.a, other or self.b],
                              cwd=self.home, capture_output=True, timeout=10)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(proc.returncode, status, proc)
        self.assertFalse(proc.stderr)
        for secret in ("trial", "timing", "alice", "scout", "timer", "Check the", "earlier",
                       "person", "org",
                       self.shared["write_id"], self.receipts[0]["write_id"], str(self.home)):
            self.assertNotIn(secret.encode(), proc.stdout)
        return json.loads(proc.stdout)

    def test_copied_history_and_independent_batches(self):
        self.assertEqual(self.left["text"], self.right["text"])
        self.assertEqual(self.left["loc"], self.right["loc"])
        first, second = self.receipts
        self.assertNotEqual(first["write_id"], second["write_id"])
        self.assertEqual(first["written"], second["written"])
        shared = self.shared["written"][0]["line"]
        new = [item["line"] for item in first["written"]]
        for answer, receipt in zip(self.reads, self.receipts):
            self.assertEqual([row["write_id"] for row in answer["lines"]],
                             [self.shared["write_id"], receipt["write_id"], receipt["write_id"]])
        report = self.check()
        self.assertEqual(report["preview"], [
            dict(left=[shared], right=[shared], classification="shared_history"),
            dict(left=new, right=[], classification="independent_attempt"),
            dict(left=[], right=new, classification="independent_attempt")])
        self.assertIn(dict(left=new, right=new), report["matching_lines"])
        self.assertEqual(self.check(), report)

    def test_copied_batches(self):
        self.right = deepcopy(self.left)
        self.assertEqual([w["classification"] for w in self.check(0)["preview"]],
                         ["shared_history", "shared_history"])

    def test_one_sided_append_changes_the_note_checksum(self):
        self.right = self.before
        self.assertNotEqual(self.left["loc"]["checksum"], self.right["loc"]["checksum"])
        self.assertEqual([w["classification"] for w in self.check()["preview"]],
                         ["shared_history", "one_sided"])

    def test_one_sided_repeat_of_a_copied_batch(self):
        self.left = self.repeated
        self.assertEqual(self.left["lines"][-1]["loc"]["line_id"],
                         self.right["lines"][-1]["loc"]["line_id"])
        for _ in range(2):
            self.assertEqual([w["classification"] for w in self.check()["preview"]],
                             ["shared_history", "shared_history", "one_sided"])
            self.left, self.right = self.right, self.left

    def test_shared_and_independent_occurrences_of_the_same_line(self):
        # Each occurrence now has a separate ID. The common one moved.
        self.left["lines"][1]["write_id"] = self.right["lines"][2]["write_id"] = "aabbccddeeff.1"
        report = self.check()["preview"]
        self.assertEqual([w["classification"] for w in report],
                         ["shared_history", "shared_history",
                          "independent_attempt", "independent_attempt"])
        self.assertNotEqual(report[1]["left"], report[1]["right"])

    def test_missing_log(self):
        self.right = self.damaged
        self.assertNotIn("write_id", self.right["lines"][1])
        self.assertEqual([w["classification"] for w in self.check()["preview"]],
                         ["shared_history"] + ["incomplete_lineage"] * 3)

    def test_author_conflict_and_incomplete_record(self):
        author = self.right["lines"][0]["author"]
        author["identity_trust"] = "credential"
        self.assertEqual(self.check()["preview"][0]["classification"], "conflicting_attribution")
        del author["chain"]
        self.assertEqual(self.check()["preview"][0]["classification"], "incomplete_lineage")

    def test_unusable_records_never_establish_ancestry(self):
        for change in (dict(write_id="bad"), dict(author=None),
                       dict(author=dict(self.shared["author"], id=12345678)),
                       dict(author=dict(self.shared["author"], origin="implicit")),
                       dict(author=dict(self.shared["author"], owners={}))):
            self.left["lines"][0].update(change)
            self.right = deepcopy(self.left)
            results = [w["classification"] for w in self.check()["preview"]]
            self.assertEqual(results[0], "incomplete_lineage")
            self.assertEqual(results[1], "shared_history")
            self.left = deepcopy(self.reads[0])

    def test_write_id_reused_for_another_payload(self):
        self.right["lines"][1]["write_id"] = self.shared["write_id"]
        self.assertEqual(self.check()["preview"][0]["classification"], "conflicting_attribution")

    def test_partial_batch_and_missing_id(self):
        self.right["lines"][1]["write_id"] = self.receipts[0]["write_id"]
        self.assertEqual(self.check()["preview"][1]["classification"], "conflicting_attribution")
        # The other ID still excludes this occurrence from the first batch,
        # even if its own attribution is incomplete.
        self.right["lines"][2]["author"]["origin"] = "implicit"
        self.assertEqual(self.check()["preview"][1]["classification"], "conflicting_attribution")
        del self.right["lines"][2]["write_id"]
        self.assertEqual(self.check()["preview"][1]["classification"], "incomplete_lineage")

    def test_other_note_or_vault(self):
        for change in (dict(vault="person/alice"), dict(note="other.md")):
            self.right = deepcopy(self.reads[1])
            self.right["loc"].update(change)
            self.right["vaults"] = [self.right["loc"]["vault"]]
            for line in self.right["lines"]:
                line["loc"].update(change)
            self.assertEqual(self.check(2), {"error": "incomplete_lineage"})

    def test_malformed_line(self):
        line = self.right["lines"][1]
        line["cut"] = True
        self.assertEqual(self.check(2), {"error": "incomplete_lineage"})
        del line["cut"]
        line["loc"]["line_id"] = "0123456789ab"
        self.assertEqual(self.check(2), {"error": "incomplete_lineage"})

    def test_not_found_partial_and_mismatched_reads(self):
        for bad in (self.denied, dict(self.right, truncated=True), dict(self.right, cut=True),
                    dict(self.right, lines=[]), dict(self.right, text="edited"), {},
                    dict(self.right, vaults=["person/alice"])):
            with self.subTest(keys=bad.keys()):
                self.right = bad
                self.assertEqual(self.check(2), {"error": "incomplete_lineage"})

    def test_unsafe_inputs(self):
        link = self.home / "link"
        link.symlink_to(self.b)
        for path in (link, self.a, self.home, self.home / "missing"):
            self.assertEqual(self.check(2, path), {"error": "incomplete_lineage"})
        alias = self.home / "alias"
        alias.hardlink_to(self.b)
        self.addCleanup(alias.unlink)
        self.assertEqual(self.check(2, alias), {"error": "incomplete_lineage"})

    def test_damaged_exports(self):
        damaged = self.home / "damaged.json"
        for data in (b"private", b'{"text":"private",' + json.dumps(self.right).encode()[1:],
                     b" " * (1024 * 1024) + json.dumps(self.right).encode()):
            damaged.write_bytes(data)
            self.assertEqual(self.check(2, damaged), {"error": "incomplete_lineage"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    args, remaining = parser.parse_known_args()
    with tempfile.TemporaryDirectory() as home:
        os.environ.clear()
        os.environ.update(HOME=home, XDG_CONFIG_HOME=home, PATH=os.defpath, GIT_CONFIG_NOSYSTEM="1")
        Comparison.restore(args.binary.resolve(strict=True), Path(home))
        unittest.main(argv=[sys.argv[0], *remaining])
