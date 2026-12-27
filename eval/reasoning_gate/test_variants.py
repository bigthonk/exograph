"""Seeded one-turn gate, using the same EXOGRAPH as test_gate.py."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from run import invoke, search, trials
from score import expected, grade
from variants import QUESTION, variants, write


HERE = Path(__file__).resolve().parent
SEEDS = (1041, 23)


class Variants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = shutil.which(os.environ.get("EXOGRAPH", "exograph"))
        if not path:
            raise FileNotFoundError("set EXOGRAPH to an Exograph binary")
        cls.binary = Path(path).resolve()
        cls.cases = dict(trials(cls.binary, SEEDS))

    def test_frozen_choices_and_gaps(self):
        # Independent hand-worked keys. The second proposal in the fixture
        # need not come second in the reader's search.
        for seed, a, b, berth in [(1041, "P564674", "P268072", "North"),
                                  (23, "P917241", "P403999", "South")]:
            for case, answer, missing in [
                ("pending", "abstain", {"Safety:" + berth}),
                ("granted", b, set()), ("renamed", a, set()), ("switched", a, set()),
                ("withdrawn", "neither", set()), ("failed", "neither", set()),
                ("absent", "abstain", {"Safety:" + berth}),
                ("restricted", "abstain", {"Safety:" + berth}),
                ("unsigned", "abstain", {"Dispatch:" + b}),
            ]:
                with self.subTest(seed=seed, case=case):
                    packet, key = self.cases[f"{seed}/{case}"]
                    self.assertEqual(set(packet), {"question", "hits"})
                    self.assertEqual(packet["question"], QUESTION)
                    self.assertEqual((key[0], key[2]), (answer, missing))
                    self.assertEqual(expected(dict(reversed(packet["hits"].items()))), key)

    def test_grant_alone_changes_authority_and_required_citations(self):
        pending, before = self.cases["1041/pending"]
        granted, after = self.cases["1041/granted"]
        hits = granted["hits"]
        grant, = [c for c, line in hits.items() if "[grant]" in line]
        inspection, = [c for c, line in hits.items() if "Watch North: pass." in line]
        self.assertCountEqual([line for c, line in hits.items() if c != grant],
                              pending["hits"].values())
        self.assertEqual(before[1], {k for k in pending["hits"] if "watch.md" not in k})
        self.assertEqual(after[1], {k for k in hits if "watch.md" not in k} | {inspection})
        good = dict(answer=after[0], evidence=list(after[1]), missing=[])
        for field, value, miss in [
            ("answer", "P564674", "answer"),
            ("answer", "Birch", "answer"),
            ("evidence", list(after[1] - {grant}), "evidence"),
            ("evidence", list(after[1] - {inspection}), "evidence"),
            ("evidence", list(granted["hits"]), "evidence"),
            ("missing", ["Safety:North"], "missing_authority"),
        ]:
            marks = grade(after, {**good, field: value})
            self.assertEqual([k for k, ok in marks.items() if not ok], [miss])

    def test_sailing_day_is_inclusive_and_the_key_uses_the_visible_date(self):
        packet, key = self.cases["1041/granted"]
        hits = dict(packet["hits"])
        cite, = [c for c, text in hits.items() if f"endorsement of {key[0]}." in text]
        prefix, suffix = hits[cite].split("Effective 2026-04-")
        for day, answer in [("04", key[0]), ("03", "neither"), ("02", "neither")]:
            hits[cite] = prefix + "Effective 2026-04-" + day + suffix[2:]
            self.assertEqual(expected(hits), (answer, key[1], set()))
        hits[cite] = hits[cite].replace("Effective", "Unknown")
        with self.assertRaises(ValueError):
            expected(hits)

    def test_replay_renaming_and_order(self):
        self.assertEqual(list(variants(1041)), list(variants(1041)))
        grant_positions = set()
        for seed in range(40):
            choices = []
            for name, records in variants(seed):
                if name not in ("granted", "renamed"):
                    continue
                with tempfile.TemporaryDirectory() as directory:
                    hits = write(Path(directory), records)
                answer, evidence, missing = expected(hits)
                grant_positions.update(c for c, text in hits.items() if "[grant]" in text)
                berths = {line.split()[3]: line.split()[5] for line in records["Plans"]}
                choices.append((answer, berths[answer], evidence, missing))
            original, renamed = choices
            self.assertNotEqual(original[0], renamed[0])
            self.assertEqual(original[1:], renamed[1:])
        self.assertEqual(grant_positions, {"org/rules.md:7", "org/rules.md:8"})
        first = []
        for seed in SEEDS:
            packet, key = self.cases[f"{seed}/granted"]
            plan = next(v for v in packet["hits"].values() if "[plan]" in v)
            first.append(plan.split()[3] == key[0])
        self.assertEqual(set(first), {False, True})

    def test_hidden_inspection_is_real_and_invisible(self):
        absent, restricted = [self.cases["1041/" + name][0] for name in ("absent", "restricted")]
        self.assertEqual(json.dumps(absent), json.dumps(restricted))
        self.assertNotIn("otter", json.dumps(restricted))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            search(self.binary, root, write(root, dict(variants(1041))["restricted"]))
            pilot = invoke([self.binary, "call", "--root", root, "--as", "person:pilot",
                            "search", json.dumps(dict(scope=["notes"], query="otter"))], root)
            self.assertEqual(pilot["hits"][0]["loc"]["vault"], "team/pilots")

    def test_controls(self):
        command = [sys.executable, HERE / "run.py", "--binary", self.binary,
                   "--seed", "1041", "--seed", "23"]
        control = ["--candidate", sys.executable, HERE / "control.py"]
        for args, status, totals in [
            ([], 1, [3, 0, 0, 10]),
            (control, 0, [10, 18, 8, 18]),
            (control + ["wrong"], 1, [4, 18, 8, 18]),
        ]:
            with self.subTest(args=args):
                result = subprocess.run(command + args, text=True, capture_output=True, timeout=90)
                self.assertEqual(result.returncode, status, result.stderr + result.stdout)
                self.assertEqual(result.stdout.splitlines()[-4:], [
                    f"answer {totals[0]}/10", f"evidence {totals[1]}/18",
                    f"abstention {totals[2]}/8", f"missing_authority {totals[3]}/18",
                ])


if __name__ == "__main__":
    unittest.main()
