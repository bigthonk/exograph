"""Offline receipt checks and a two-account replay of the Kestrel question."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval/reasoning_gate"))
from fixtures import SNAPSHOTS, observation, pointer, seed
from run import invoke


def receipt(answer, permit, **changes):
    fields = dict(share=True, question="May Birch sail from South?",
                  checks=["Dispatch", "Safety"], effective="2026-04-03",
                  revision="initial", rule="all", answer=answer, permit=permit)
    return {**fields, **changes}


def run(left, right):
    with tempfile.TemporaryDirectory() as home:
        for name, packet in (("left", left), ("right", right)):
            data = packet if isinstance(packet, bytes) else json.dumps(packet).encode()
            (Path(home) / name).write_bytes(data)
        result = subprocess.run(
            [sys.executable, "-I", HERE / "compare.py", "left", "right"],
            cwd=home, env={"HOME": home, "PATH": os.environ["PATH"]},
            capture_output=True, timeout=10,
        )
        return result.returncode, result.stdout, result.stderr


def report(left, right):
    code, output, errors = run(left, right)
    if code or errors:
        raise AssertionError((code, output, errors))
    return json.loads(output)


DISPATCH = dict(check="Dispatch", result="yes", revision="initial",
                valid={"from": "2026-04-02"}, cite="org:dispatch.md#^1ccb553306ad")
FAILED = dict(check="Safety", result="no", revision="initial",
              valid={"from": "2026-04-02"}, cite="org:safety.md#^c279630962ce")


class Comparison(unittest.TestCase):
    def test_sample_revision_and_effective_day_offline(self):
        left, right = (json.loads((HERE / name).read_bytes())
                       for name in ("left.json", "right.json"))
        result = report(left, right)
        self.assertEqual(result["status"], "explained")
        self.assertEqual(result["differences"], ["revision"])
        # Apply the same correction prospectively within one snapshot.
        correction, = (row for row in result["right"]["evidence"] if row["check"] == "Safety")
        rows = [DISPATCH, dict(FAILED, valid={"from": "2026-04-02", "to": "2026-04-03"}),
                dict(correction, revision="initial")]
        result = report(receipt("no", rows, effective="2026-04-02"), receipt("yes", rows))
        self.assertEqual(result["status"], "explained")
        self.assertEqual(result["differences"], ["effective"])

    def test_rule_changes_the_result(self):
        left = receipt("no", [DISPATCH, FAILED])
        right = receipt("yes", [FAILED, DISPATCH], rule="any")
        result = report(left, right)
        self.assertEqual(result["differences"], ["rule"])
        self.assertEqual(result["status"], "explained")
        self.assertEqual(result["left"]["replay"], "no")
        self.assertEqual(result["right"]["replay"], "yes")
        self.assertEqual(result["left"]["evidence"], [DISPATCH, FAILED])

    def test_no_explanation_from_only_one_permission_or_a_partial_match(self):
        left = receipt("no", [DISPATCH])
        right = receipt("yes", [DISPATCH], rule="any")
        expected = run(left, right)
        self.assertEqual(json.loads(expected[1])["status"], "unexplained")
        self.assertEqual(json.loads(expected[1])["left"]["replay"], "unknown")
        for changes in [dict(result="yes"), dict(revision="later"),
                        dict(valid={"from": "2026-04-01"}), dict(check="Dispatch"),
                        dict(cite="team/pilots:safety.md#^1fc03717caf1")]:
            other = {**FAILED, **changes}
            self.assertEqual(run(receipt("no", [FAILED, DISPATCH]),
                                 receipt("yes", [DISPATCH, other], rule="any")), expected)
        self.assertEqual(run(receipt("no", [FAILED, DISPATCH]), right), expected)

    def test_disputed_and_missing_checks_are_unknown(self):
        conflict = dict(FAILED, result="yes", cite="org:safety.md#^ee4a3f8f6639")
        for rows in ([], [DISPATCH, FAILED, conflict]):
            result = report(receipt("yes", rows), receipt("no", rows))
            self.assertEqual(result["status"], "unexplained")
            self.assertEqual(result["right"]["replay"], "unknown")
        result = report(receipt("unknown", []), receipt("unknown", []))
        self.assertEqual(result["status"], "same_answer")

    def test_partial_inputs_only_settle_a_decisive_rule(self):
        for row, both, either in [(DISPATCH, "unknown", "yes"), (FAILED, "no", "unknown")]:
            result = report(receipt(both, [row]), receipt(either, [row, row], rule="any"))
            self.assertEqual(result["left"]["replay"], both)
            self.assertEqual(result["right"]["replay"], either)
            self.assertEqual(result["right"]["evidence"], [row])
            self.assertEqual(result["status"], "unexplained")

    def test_differences_do_not_prove_an_explanation(self):
        left = receipt("yes", [FAILED], rule="any")
        right = receipt("no", [FAILED], revision="later", effective="2026-04-04")
        result = report(left, right)
        self.assertEqual(result["differences"], ["effective", "revision", "rule"])
        self.assertEqual(result["status"], "unexplained")
        self.assertEqual(result["left"]["checks"], {"Dispatch": "unknown", "Safety": "no"})
        self.assertEqual(result["right"]["evidence"], [])
        self.assertEqual(result["left"]["replay"], "unknown")
        self.assertEqual(result["right"]["replay"], "unknown")

    def test_shared_evidence_contradicts_one_definite_answer(self):
        rows = [DISPATCH, FAILED]
        result = report(receipt("yes", rows), receipt("no", rows))
        self.assertEqual(result["left"]["replay"], "no")
        self.assertEqual(result["right"]["replay"], "no")
        self.assertEqual(result["status"], "unexplained")

    def test_refuse_unshared_mismatched_or_malformed_inputs_without_echo(self):
        good = receipt("yes", [])
        duplicate = json.dumps(good).replace('"share":', '"share": false, "share":')
        for bad in [dict(good, share=False), dict(good, share=1), dict(good, rule="maybe"),
                    dict(good, question="other"), dict(good, checks=["Safety"]),
                    dict(good, effective="2026-04-31"), dict(good, secret="otter"),
                    dict(good, permit=[dict(FAILED, extra="otter")]),
                    dict(good, permit=[dict(FAILED, cite="org:safe\ufffdty.md#^c279630962ce")]),
                    dict(good, permit=[dict(FAILED, valid={"from": "2026-04-01",
                                                          "to": "2026-04-01"})]),
                    duplicate.encode(), b"{otter", b" " * 65537, b"[" * 5000]:
            self.assertEqual(run(good, bad), (2, b"", b"Cannot compare these receipts.\n"))


class Kestrel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        binary = os.environ.get("EXOGRAPH", "exograph")
        path = shutil.which(binary)
        if not path:
            raise FileNotFoundError(f"cannot find Exograph executable: {binary}")
        cls.binary = Path(path).resolve()

    def views(self, root, revision):
        sync = invoke([self.binary, "sync", "--root", root, "--no-fetch"], root)
        self.assertTrue(sync["ok"])
        self.assertEqual(sync["vault"]["defects"], 0)
        args = dict(scope=["notes"], query="Kestrel", verbosity="detailed", limit=20)
        for actor in ("person:reader", "person:pilot"):
            page = invoke([self.binary, "call", "--root", root, "--as", actor,
                           "search", json.dumps(args)], root)
            self.assertFalse(page["more"])
            self.assertFalse(any(page.get(k) for k in ("cut", "partial", "skipped", "unindexed")))
            rows = []
            for hit in page["hits"]:
                loc = hit["loc"]
                text, = hit["text"]
                if loc["note"] == "dispatch.md" and "endorses Birch." in text:
                    check, result = "Dispatch", "yes"
                elif loc["note"] == "safety.md" and "Safety South:" in text:
                    check = "Safety"
                    result = "yes" if "South: pass." in text else "no"
                    self.assertIn("South: pass." if result == "yes" else "South: fail.", text)
                else:
                    continue
                rows.append(dict(check=check, result=result, revision=revision,
                                 valid=hit["line"]["valid"],
                                 cite="{vault}:{note}#^{line_id}".format(**loc)))
            yield sorted(rows, key=lambda row: row["cite"])

    def replay(self, name):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home).resolve()
            seed(root, **SNAPSHOTS[name])
            reader, pilot = self.views(root, "initial")
            self.assertEqual(reader, [DISPATCH])
            self.assertEqual([r for r in pilot if r["cite"].startswith("org:")], reader)
            self.assertEqual(len(pilot), 2 if name == "restricted" else 1)
            if name == "restricted":
                self.assertTrue(pilot[1]["cite"].startswith("team/pilots:"))
                self.assertEqual(pilot[1]["result"], "yes")
            # Keep reported outcomes fixed even in the absent control.
            initial = run(receipt("unknown", reader), receipt("yes", pilot))
            self.assertEqual((initial[0], initial[2]), (0, b""))
            self.assertEqual(json.loads(initial[1])["status"], "unexplained")
            self.assertEqual(json.loads(initial[1])["right"]["evidence"], [DISPATCH])

            safety = root / "vaults/org/safety.md"
            failure = observation("inspection", "Safety South: fail.", 2)
            with safety.open("a") as log:
                print(failure, file=log)
            before = list(self.views(root, "failed"))
            correction = observation("supersedes", "Safety South: pass. "
                                     + pointer("Safety", failure), 3)
            with safety.open("a") as log:
                print(correction, file=log)
            after = list(self.views(root, "corrected"))
            shutil.rmtree(root / "index")
            self.assertEqual(list(self.views(root, "corrected")), after)
            left, right = (old + new for old, new in zip(before, after))
            previous = receipt("no", left, revision="failed")
            current = receipt("yes", right, revision="corrected")
            withheld = [r for r in left if r["cite"] != "org:safety.md#^ee4a3f8f6639"]
            partial = run(dict(previous, permit=withheld), current)
            self.assertEqual(json.loads(partial[1])["status"], "unexplained")
            self.assertEqual(json.loads(partial[1])["right"]["replay"], "unknown")
            revised = run(previous, current)
            self.assertEqual(revised, run((HERE / "left.json").read_bytes(),
                                          (HERE / "right.json").read_bytes()))
            result = json.loads(revised[1])
            self.assertEqual(result["status"], "explained")
            self.assertEqual(result["differences"], ["revision"])
            self.assertEqual(result["left"]["evidence"][1]["cite"], FAILED["cite"])
            self.assertEqual(result["right"]["evidence"][1]["cite"], "org:safety.md#^ee4a3f8f6639")
            earlier = receipt("no", left, revision="corrected", effective="2026-04-02")
            dated = run(earlier, current)
            self.assertEqual(json.loads(dated[1])["differences"], ["effective"])
            self.assertEqual(json.loads(dated[1])["status"], "explained")
            return initial, partial, revised, dated

    def test_private_and_absent_are_byte_identical_then_correction_is_cited(self):
        self.assertEqual(self.replay("restricted"), self.replay("absent"))


if __name__ == "__main__":
    unittest.main()
