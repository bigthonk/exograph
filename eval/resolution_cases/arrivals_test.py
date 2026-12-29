"""Offline tests. Set EXOGRAPH to also exercise real indexing and current_answer.py."""

import hashlib
import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import arrivals as replay

CASES = {case.name: case for case in replay.CASES}


def sample(name):
    case = CASES[name]
    order = next(case.orders())
    return case, order, replay.Snapshot(case, order).expected(case)


class Arrivals(unittest.TestCase):
    def test_both_cutoffs_are_inclusive_and_independent(self):
        for name, count, verdict in (
                ("empty", 0, "inconclusive"), ("no-authority", 1, "inconclusive"),
                ("as-recorded", 2, "valid"), ("old-approval", 3, "inconclusive"),
                ("day-before", 4, "valid"), ("first-day", 4, "invalid")):
            case, order, expected = sample(name)
            self.assertEqual(order, replay.HISTORY[:count], name)
            self.assertEqual(replay.proposal(expected), verdict, name)
            for key in order:
                self.assertLessEqual(replay.oracle.STAMP.search(replay.quote(key))[2], case.recorded)
        before, after = sample("day-before")[2], sample("first-day")[2]
        self.assertEqual(before["upcoming"][0]["id"], after["current"][0]["id"])
        self.assertEqual(after["current"][0]["written"], "2026-03-10")
        self.assertEqual(after["current"][0]["from"], "2026-02-16")
        self.assertEqual(after["previous"][0]["to"], "2026-02-16")

    def test_last_arrival_fails_exactly_when_the_old_claim_arrives_later(self):
        case = CASES["first-day"]
        checksums = set()
        for order in case.orders():
            expected = replay.Snapshot(case, order).expected(case)
            row = replay.grade(case, order, expected)
            self.assertTrue(row["client_ok"])
            self.assertEqual(row["last_ok"], order.index("report") < order.index("correction"))
            current = row["client"]["current"][0]
            self.assertEqual(current["id"], "team/quay:projects/entrance.md#^bc1b4e1d94af")
            self.assertEqual(current["endorsed_by"], [
                {"id": "team/quay:projects/entrance.md#^191d9acf5f96", "actor": "person:nora"}])
            self.assertEqual(current["line"], 12 + order.index("correction"))
            checksum = "sha256:" + hashlib.sha256(replay.note(order).encode()).hexdigest()
            self.assertEqual(current["checksum"], checksum)
            checksums.add(checksum)
            if not row["last_ok"]:
                self.assertEqual(row["last"]["current"][0]["id"], "team/quay:projects/entrance.md#^032fa04e8ba0")
                self.assertFalse(replay.grade(case, order, dict(expected, **row["last"]))["client_ok"])
        self.assertEqual(len(checksums), 24)

    def test_a_right_decision_with_wrong_evidence_fails(self):
        for change in (
                lambda r: r.update(checksum="sha256:" + "0" * 64),
                lambda r: r["sources"][0]["file"].update(checksum="sha256:" + "0" * 64),
                lambda r: r.update(line=12),
                lambda r: r.update(written=r["from"]),
                lambda r: r.update(replaces=[]),
                lambda r: r["endorsed_by"][0].update(id="team/quay:projects/entrance.md#^5cc514094670")):
            case, order, answer = sample("first-day")
            change(answer["current"][0])
            self.assertEqual(replay.grade(case, order, answer)["differences"], ["current"])

    def test_no_choice_by_order_or_without_authority(self):
        for name in ("tie", "old-approval", "no-authority"):
            case = CASES[name]
            for order in case.orders():
                expected = replay.Snapshot(case, order).expected(case)
                row = replay.grade(case, order, expected)
                self.assertEqual(row["proposal"], "inconclusive")
                self.assertFalse(row["last_ok"])
                self.assertFalse(replay.grade(case, order, dict(expected, **row["last"]))["client_ok"])
        unconfirmed = sample("old-approval")[2]
        self.assertEqual(unconfirmed["unconfirmed"][0]["endorsed_by"], [])
        self.assertEqual(unconfirmed["previous"][0]["ended"]["how"], "unconfirmed replacement")

    def test_an_error_or_a_denial_is_not_an_empty_search(self):
        case, order, empty = sample("empty")
        self.assertFalse(replay.grade(case, order, None)["client_ok"])
        hidden, order, denied = sample("out-of-reach")
        self.assertFalse(replay.grade(hidden, order, empty)["client_ok"])
        self.assertEqual(replay.grade(hidden, order, denied)["last_proposal"], "inconclusive")
        leaked = sample("first-day")[2]
        denied["leads"] = leaked["leads"]
        for answer in (denied, leaked):
            report = replay.grade(hidden, order, answer)
            self.assertFalse(report["client_ok"])
            self.assertIsNone(report["client"])
            self.assertNotIn("correction", json.dumps(report))
            self.assertNotIn("sha256:", json.dumps(report))

    def test_each_sync_gets_the_next_prefix_in_an_isolated_home(self):
        case, order, expected = sample("first-day")
        seen = []

        def command(argv, env, cwd, **kwargs):
            self.assertEqual(env["HOME"], str(cwd))
            self.assertNotIn("EXOGRAPH_TOKEN", env)
            vault = cwd / "root" / "vaults" / replay.VAULT
            if argv[1] == "sync":
                self.assertIn("--no-fetch", argv)
                prefix = order[:len(seen)]
                self.assertEqual((vault / replay.NOTE).read_bytes(), replay.note(prefix).encode())
                self.assertEqual({p.stem for p in (vault / "sources").iterdir()}, set(prefix))
                seen.append(cwd)
                return
            self.assertEqual(argv[1], replay.run.CLIENT)
            self.assertEqual(argv[argv.index("--as") + 1], case.caller)
            self.assertEqual(argv[argv.index("--on") + 1], case.on)
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(expected).encode())

        with mock.patch.dict(os.environ, EXOGRAPH_TOKEN="synthetic"), mock.patch.object(subprocess, "run", command):
            self.assertEqual(replay.ask("exograph", case, order), expected)
        self.assertEqual(len(seen), 5)
        self.assertEqual(len(set(seen)), 1)
        self.assertFalse(seen[0].exists())

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to a local binary")
    def test_live_forward_pointers_and_restricted_caller(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve(strict=True)
        for name in ("first-day", "old-approval", "out-of-reach", "tie", "empty"):
            case, order, _ = sample(name)
            order = order[::-1]
            answer = replay.ask(binary, case, order)
            self.assertTrue(replay.grade(case, order, answer)["client_ok"], name)


if __name__ == "__main__":
    unittest.main()
