"""Does a green suite establish that wide passed on grid-b?"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import evidence

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "eval"
REVIEW = ("org", "sources/review.md")
RECEIPTS = ("org", "sources/runs.md")


def fixture(name):
    return json.loads((FIXTURES / (name + ".md")).read_text().splitlines()[2])


class Reader:
    def __init__(self):
        self.review = fixture("review")
        self.runs = [fixture("exact")]
        self.changes = {}

    def call(self, tool, args):
        assert tool == "read"
        key = args["vault"], args["note"]
        if key == REVIEW:
            text = "# Review\n\n" + json.dumps(self.review)
        elif key == RECEIPTS:
            text = "# Test receipts\n\n" + "\n".join(map(json.dumps, self.runs))
        else:
            return False, {"error": "private diagnostic"}, 0
        checksum = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
        loc = dict(vault=key[0], note=key[1], checksum=checksum)
        body = dict(loc=loc, text=text, truncated=False)
        if key == RECEIPTS:
            body.update(self.changes)
        return True, body, 0


class Evidence(unittest.TestCase):
    def setUp(self):
        self.reader = Reader()

    def inspect(self, **kwargs):
        return evidence.inspect(self.reader, REVIEW, [RECEIPTS], "grid-b", **kwargs)

    def test_replay(self):
        for name, status, outcome in [
            ("green", "not run", "skipped"), ("filtered", "not run", "filtered"),
            ("stale", "unknown", "passed"), ("failure", "failed", "failed"),
            ("exact", "supported", "passed"),
        ]:
            with self.subTest(name=name):
                self.reader.runs = [fixture(name)]
                result = self.inspect()
                self.assertEqual(result["status"], status)
                self.assertEqual(result["claim"]["loc"]["lines"], [3, 3])
                row, = result["receipts"]
                self.assertEqual(row["outcome"], outcome)
                self.assertEqual(row["loc"]["lines"], [3, 3])
                self.assertEqual(row["different"], ["revision"] if name == "stale" else [])

    def test_suite_only_projection_loses_the_decisive_check(self):
        # A generic execution receipt faithfully records the suite-level pass.
        # The citation needs evidence at a finer granularity.
        green = fixture("green")
        run = dict(claim="wide passes", run=green["run_id"], test="grid:layout",
                   fixtures=[], assumptions=[], result="pass")
        self.assertEqual(green["suite_status"], "passed")
        self.assertEqual(evidence.audit.measurement(
            {"run": run["run"]}, [{"record": run}], set(), None, True),
            "new passing measurement")
        self.reader.runs = [green]
        result = self.inspect()
        self.assertEqual(result["receipts"][0]["suite_status"], "passed")
        self.assertEqual(result["status"], "not run")
        del green["suites"]
        self.assertEqual(self.inspect()["status"], "unknown")

    def test_wrong_platform_and_other_review_verdict(self):
        self.reader.runs[0]["platform"] = "Sample"
        result = self.inspect()
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["receipts"][0]["different"], ["platform"])
        self.reader.runs[0]["platform"] = "sample"
        self.reader.review["verdict"] = "changes_requested"
        self.assertEqual(self.inspect()["status"], "supported")

    def test_invalid_or_multiple_citations_do_not_pick_a_winner(self):
        ref, = self.reader.review["test_refs"]
        for refs in [[], [ref, dict(ref, outcome="failed")], [dict(ref, revision="grid-a")],
                     [dict(ref, case="")], [dict(ref, authorized=False)]]:
            self.reader.review["test_refs"] = refs
            self.assertEqual(self.inspect(), {"status": "unavailable"})

    def test_each_receipt_keeps_its_citation(self):
        self.reader.runs = [fixture(name) for name in
                            ("green", "filtered", "stale", "failure", "exact")]
        result = self.inspect()
        self.assertEqual(result["status"], "conflict")
        self.assertEqual([(r["outcome"], r["loc"]["lines"][0]) for r in result["receipts"]],
                         [("skipped", 3), ("filtered", 4), ("passed", 5),
                          ("failed", 6), ("passed", 7)])
        self.reader.runs.reverse()
        self.assertEqual(self.inspect()["status"], "conflict")

    def test_uncited_rerun_cannot_substitute_or_settle_a_conflict(self):
        self.reader.runs = [dict(fixture("exact"), run_id="run-8")]
        self.assertEqual(self.inspect()["status"], "unknown")
        self.reader.runs.append(fixture("failure"))
        self.assertEqual(self.inspect()["status"], "conflict")
        self.reader.runs[0]["platform"] = "other"
        self.assertEqual(self.inspect()["status"], "failed")

    def test_no_inference_from_suite_name_or_other_case(self):
        run = self.reader.runs[0]
        suite = run["suites"].pop("grid:layout")
        run["suites"]["other"] = suite
        self.assertEqual(self.inspect()["status"], "unknown")
        run["suites"]["grid:layout"] = dict(suite, checks={"empty": "passed"})
        self.assertEqual(self.inspect()["status"], "unknown")
        self.reader.runs = []
        self.assertEqual(self.inspect()["status"], "unknown")

    def test_alias_is_explicit_and_must_be_unambiguous(self):
        suite = self.reader.runs[0]["suites"]["grid:layout"]
        suite["checks"] = {"Wide": "passed"}
        self.assertEqual(self.inspect()["status"], "unknown")
        result = self.inspect(aliases=["Wide"])
        self.assertEqual(result["status"], "supported")
        self.assertEqual(result["receipts"][0]["case"], "Wide")
        suite["checks"]["wide"] = "failed"
        self.assertEqual(self.inspect(aliases=["Wide"])["status"], "conflict")

    def test_mapped_names_across_receipts_retain_both_spellings(self):
        for name, status in [("exact", "supported"), ("green", "not run")]:
            original, renamed = fixture(name), fixture(name)
            checks = renamed["suites"]["grid:layout"]["checks"]
            checks["Wide"] = checks.pop("wide")
            self.reader.runs = [original, renamed]
            result = self.inspect(aliases=["Wide"])
            self.assertEqual(result["status"], status)
            self.assertEqual([r["case"] for r in result["receipts"]], ["wide", "Wide"])
            checks["Wide"] = "failed"
            self.assertEqual(self.inspect(aliases=["Wide"])["status"], "conflict")

    def test_no_pass_from_a_non_pass_reference_or_stale_review(self):
        self.reader.review["test_refs"][0]["outcome"] = "failed"
        mismatch = self.inspect()
        self.assertEqual(mismatch["status"], "mismatch")
        self.assertFalse(mismatch["receipts"][0]["agrees"])
        self.reader.runs = [fixture("failure")]
        failed = self.inspect()
        self.assertTrue(failed["receipts"][0]["agrees"])
        self.assertEqual(failed["status"], "failed")
        self.reader.review["test_refs"][0]["outcome"] = "passed"
        self.reader.review["revision"] = "grid-a"
        self.reader.runs = [fixture("stale")]
        self.assertEqual(self.inspect()["status"], "unknown")

    def test_no_pass_from_excluded_case_or_unfinished_suite(self):
        suite = self.reader.runs[0]["suites"]["grid:layout"]
        suite["selection"] = ["empty"]
        self.assertEqual(self.inspect()["status"], "conflict")
        suite["selection"] = "all"
        suite["state"] = "cancelled"
        self.assertEqual(self.inspect()["status"], "unknown")
        suite["state"] = "finished"
        suite["checks"]["wide"] = "absent"
        self.assertEqual(self.inspect()["status"], "unknown")

    def test_absent_suite_ignored_and_cancelled_cases(self):
        suite = self.reader.runs[0]["suites"]["grid:layout"]
        for outcome, expected in [("ignored", "not run"), ("cancelled", "unknown")]:
            suite["checks"]["wide"] = outcome
            result = self.inspect()
            self.assertEqual(result["status"], expected)
            self.assertEqual(result["receipts"][0]["outcome"], outcome)
        suite.update(state="absent", selection=None, checks={"wide": "absent"})
        self.assertEqual(self.inspect()["status"], "unknown")

    def test_duplicate_receipts_cannot_outvote_a_skip(self):
        self.reader.runs *= 2
        self.assertEqual(self.inspect()["status"], "supported")
        self.reader.runs.append(fixture("green"))
        self.assertEqual(self.inspect()["status"], "conflict")

    def test_unavailable_is_opaque_even_with_a_visible_pass(self):
        hidden = evidence.inspect(self.reader, REVIEW, [RECEIPTS, ("person/alex", "sources/x.md")],
                                  "grid-b")
        self.assertEqual(hidden, {"status": "unavailable"})
        for change in [{"cut": True}, {"truncated": True, "next": [4, 5]},
                       {"loc": {}}, {"text": "different"}]:
            self.reader.changes = change
            self.assertEqual(self.inspect(), hidden)
        self.reader.changes = {}
        self.reader.runs.append(dict(fixture("failure"), extra=[{"authorized": False}]))
        self.assertEqual(self.inspect(), hidden)
        self.reader.runs.pop()
        self.reader.review["authorized"] = None
        self.assertEqual(self.inspect(), hidden)


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to the portable binary")
class Portable(unittest.TestCase):
    def test_access_and_rebuild(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "PATH": os.environ["PATH"]}
            root = Path(home)
            (root / "exograph.toml").write_text(
                'schema = 2\norganisation = "grid"\n[people.alex]\n[people.bob]\n')
            public = root / "vaults/org/sources"
            private = root / "vaults/person/alex/sources"
            public.mkdir(parents=True)
            private.mkdir(parents=True)
            shutil.copy(FIXTURES / "exact.md", private)
            marker = root / "executed"
            review = public / "review.md"
            review.write_text("# Review\n" + json.dumps(
                dict(fixture("review"), command=f"touch {marker}")) + "\n")

            def sync():
                subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                               check=True, env=env, capture_output=True)

            def read(actor, code):
                proc = subprocess.run(
                    [sys.executable, "-IB", HERE / "evidence.py", "--binary", binary,
                     "--root", root, "--as", actor, "--head", "grid-b", "--review", *REVIEW,
                     "--receipts", "person/alex", "sources/exact.md"],
                    env=env, capture_output=True, text=True)
                self.assertEqual(proc.returncode, code, proc.stderr)
                self.assertEqual(proc.stderr, "")
                return json.loads(proc.stdout)

            sync()
            visible = read("person:alex", 0)
            self.assertEqual(visible["status"], "supported")
            self.assertNotIn("touch", json.dumps(visible))
            denied = read("person:bob", 1)
            self.assertEqual(denied, {"status": "unavailable"})
            shutil.rmtree(root / "index")
            sync()
            self.assertEqual(read("person:alex", 0), visible)
            (private / "exact.md").unlink()
            shutil.rmtree(root / "index")
            sync()
            self.assertEqual(read("person:bob", 1), denied)
            self.assertEqual(read("person:alex", 1), denied)
            self.assertFalse(marker.exists())
