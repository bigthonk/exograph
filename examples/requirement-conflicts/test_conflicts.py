"""Read the synthetic crossings with the same isolated homes as joint evidence."""

from itertools import combinations, product
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

import conflicts

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval/reasoning_gate"))
import fixtures  # noqa: E402
from score import KEY  # noqa: E402
sys.path.insert(0, str(HERE.parent / "joint-evidence"))
from test_joint import BINARY, Reader, group  # noqa: E402


def rule(decision, *groups):
    return dict(decision=decision, any_of=list(groups))


def claim(decision, slot="North", scope="first tide", role="berth"):
    return dict(decision=decision, group=slot, role=role, scope=scope, slot=slot)


class TwoSlots(unittest.TestCase):
    def test_all_729_inspection_patterns(self):
        # Independent counting check for three crossings and two berths.
        # Only crossings without a gap must fit for a conflict to be proven.
        slots = {(d, s, "berth"): dict(scope="tide", slot=s) for d in "abc" for s in "NS"}
        for pattern in product(("qualifies", "fails", "unknown"), repeat=6):
            reports = []
            required = {}
            for d, states in zip("abc", (pattern[:2], pattern[2:4], pattern[4:])):
                groups = []
                for s, state in zip("NS", states):
                    leaf = dict(role="berth", status=state, ref=d, source_id=s)
                    groups.append(dict(id=s, status=state, requirements=[leaf]))
                reports.append(dict(decision=d, groups=groups))
                if "unknown" not in states:
                    required[d] = {s for s, state in zip("NS", states) if state == "qualifies"}
            # A singleton has no berth, a pair has at most one between
            # them, or all three depend on just two berths.
            smallest = next((list(ds) for n in (1, 2, 3) for ds in combinations(required, n)
                             if len(set().union(*(required[d] for d in ds))) < n), [])
            report = conflicts.compare(reports, slots)
            self.assertEqual(report["conflict"], smallest, pattern)
            self.assertEqual(report["status"], "impossible" if smallest else "unresolved", pattern)


class CrossingFixture(Reader):
    def setUp(self):
        super().setUp()
        self.a = self.line("alder", "Alder", "decision", "Sail Alder on the first tide.")
        self.b = self.line("birch", "Birch", "decision", "Sail Birch on the first tide.")
        self.c = self.line("cedar", "Cedar", "decision", "Sail Cedar on the next tide.")
        self.north = self.evidence("berth", "North", "North is cleared.")
        self.south = self.evidence("berth", "South", "South is cleared.")
        self.dispatch = self.evidence("endorsement", "Dispatch", "Both crossings endorsed.")
        self.routes = [rule(d, group("North", self.north, self.dispatch))
                       for d in (self.a, self.b, self.c)]
        self.claims = [claim(self.a), claim(self.b), claim(self.c, scope="next tide")]
        self.sync()

    def check(self, routes=None, claims=None, actor="person:tomas", extra=(), raw=None):
        routes = self.routes if routes is None else routes
        claims = self.claims if claims is None else claims
        data = json.dumps(dict(rules=routes, exclusive=claims)) if raw is None else raw
        decisions = [arg for r in routes for arg in ("--decision", r["decision"])]
        proc = subprocess.run(
            [sys.executable, "-B", HERE / "conflicts.py", "--binary", BINARY,
             "--root", self.root, "--as", actor, *decisions, *extra],
            input=data, text=True, capture_output=True, timeout=30, env=self.env)
        self.assertEqual(proc.stderr, "")
        report = json.loads(proc.stdout)
        codes = {"compatible": 0, "impossible": 1, "unresolved": 2}
        if "--repair" in extra:
            codes = {"repairable": 0, "unchanged": 0, "no_repair": 1, "unresolved": 2}
        self.assertEqual(proc.returncode, codes[report["status"]])
        return report


class Crossings(CrossingFixture):
    def test_smallest_conflict_and_each_omission(self):
        # Existing baseline: every decision individually qualifies.
        for route in self.routes:
            self.decision = route["decision"]
            self.assertEqual(self.read(*route["any_of"])["qualifying"], ["North"])
        report = self.check()
        self.assertEqual(report["status"], "impossible")
        self.assertEqual(report["conflict"], [self.a, self.b])
        self.assertEqual(report["collisions"], [
            dict(scope="first tide", slot="North", claims=[
                dict(decision=d, group="North", role="berth", ref=self.north["ref"],
                     source_id=self.north["source_id"]) for d in (self.a, self.b)])])
        for index, decision in enumerate(report["conflict"]):
            group_report, = report["decisions"][index]["groups"]
            berth, endorsement = group_report["requirements"]
            self.assertEqual(berth["role"], "berth")
            self.assertEqual(berth["exclusive"], {"scope": "first tide", "slot": "North"})
            self.assertEqual(berth["ref"], self.north["ref"])
            self.assertEqual(berth["source_id"], self.north["source_id"])
            self.assertEqual(berth["source"]["note"], "sources/north.md")
            self.assertNotIn("exclusive", endorsement)
            remaining = self.check([r for r in self.routes if r["decision"] != decision],
                                   [c for c in self.claims if c["decision"] != decision])
            self.assertEqual(remaining["status"], "compatible")
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(self.check(actor="agent:scout", extra=("--for", "person:tomas")), report)

        self.assertEqual(report["without"], {
            self.a: dict(status="compatible", for_review={self.b: "North"}),
            self.b: dict(status="compatible", for_review={self.a: "North"}),
        })

    def test_no_implicit_exclusivity(self):
        self.assertEqual(self.check(claims=[])["status"], "compatible")
        self.assertEqual(self.check(claims=self.claims[1:])["status"], "compatible")

    def test_two_roles_within_one_route(self):
        extra = claim(self.a, role="endorsement")
        report = self.check(claims=[*self.claims, extra])
        self.assertEqual(report["conflict"], [self.a])
        collision, = report["collisions"]
        self.assertEqual([r["role"] for r in collision["claims"]], ["berth", "endorsement"])
        self.assertEqual(report["without"][self.a]["for_review"], {})

    def test_documented_input(self):
        data = (HERE / "eval/crossings.json").read_text()
        self.assertEqual(self.check(self.routes[:2], raw=data)["conflict"], [self.a, self.b])

    def test_kestrel_south_inspection(self):
        # Translate only the public Safety log into a reviewed alternative.
        # Hold both Dispatch endorsements fixed in this variant.
        self.claims.append(claim(self.b, "South"))
        self.routes[1]["any_of"].append(group("South", self.south, self.dispatch))
        expected = {"Birch": "compatible", "neither": "impossible", "abstain": "unresolved"}
        for name in ("first", "failed", "absent", "restricted"):
            with self.subTest(name=name):
                root = self.root.parent / name
                root.mkdir()
                lines = fixtures.seed(root, **fixtures.SNAPSHOTS[name])
                line = lines.get("org/safety.md:8")
                if line:
                    result = "met" if "South: pass." in line else "unmet"
                    leaf = self.evidence("berth", "Safety", line, result=result)
                else:
                    leaf = dict(role="berth", ref=None)
                self.routes[1]["any_of"][1]["all_of"][0] = leaf
                self.sync()
                before = {p: p.read_bytes() for p in self.root.glob("vaults/**/*.md")}
                report = self.check()
                after = {p: p.read_bytes() for p in self.root.glob("vaults/**/*.md")}
                self.assertEqual(after, before)
                self.assertEqual(report["status"], expected[KEY[name][0]])
                if name == "first":
                    self.assertEqual(report["for_review"],
                                     {self.a: "North", self.b: "South", self.c: "North"})
                    self.assertEqual(report["decisions"][1]["qualifying"], ["North", "South"])
                elif name == "failed":
                    self.assertEqual(report["conflict"], [self.a, self.b])
                    failed = report["decisions"][1]["groups"][1]["requirements"][0]
                    self.assertEqual((failed["reason"], failed["ref"]), ("unmet", leaf["ref"]))
                else:
                    self.assertEqual(report["conflict"], [])
                    self.assertNotIn("for_review", report)

    def test_unavailable_premise_is_redacted(self):
        private = self.evidence("berth", "Restricted", "Secret clearance.", "person/maya")
        self.routes[1]["any_of"].append(group("South", private))
        self.claims.append(claim(self.b, "South"))
        self.sync()
        scope = ("--vault", "person/maya")
        visible = self.check(actor="person:maya", extra=scope)
        self.assertEqual(visible["status"], "compatible")
        hidden = self.check(extra=scope)
        self.assertEqual(hidden["status"], "unresolved")
        self.assertEqual(hidden, self.check(actor="person:maya"))
        self.assertEqual(hidden["decisions"][1]["groups"][1]["requirements"],
                         [dict(role="berth", status="unknown", reason="unavailable")])
        for value in ("maya", "restricted", "secret", private["ref"], private["source_id"]):
            self.assertNotIn(value, json.dumps(hidden).lower())
        self.write("person/maya", "sources/restricted.md", "# Restricted\n\nChanged.\n")
        self.sync()
        self.assertEqual(hidden, self.check(actor="person:maya", extra=scope))
        (self.root / "vaults/person/maya/restricted-report.md").unlink()
        self.sync()
        self.assertEqual(hidden, self.check(actor="person:maya", extra=scope))

    def test_only_allocated_when_verified(self):
        # Matching slots need neither matching group names nor shared evidence.
        permit = self.evidence("permit", "Pilot", "Birch may take North.")
        self.sync()
        self.routes[1] = rule(self.b, group("pilot", permit))
        self.claims[1] = dict(claim(self.b, role="permit"), group="pilot")
        report = self.check()
        collision, = report["collisions"]
        self.assertEqual(collision["claims"][1],
                         dict(decision=self.b, group="pilot", role="permit",
                              ref=permit["ref"], source_id=permit["source_id"]))
        self.routes[1] = rule(self.b, group("pilot", dict(role="permit", ref=None)))
        self.assertEqual(self.check()["status"], "unresolved")

    def test_three_way_conflict_and_smaller_pair(self):
        # Every pair fits, but three crossings cannot share two slots.
        routes = [rule(d, group("North", self.north), group("South", self.south))
                  for d in (self.a, self.b, self.c)]
        claims = [claim(r["decision"], slot) for r in routes for slot in ("North", "South")]
        report = self.check(routes, claims)
        self.assertEqual(report["conflict"], [self.a, self.b, self.c])
        for omitted, answer in report["without"].items():
            self.assertEqual(set(answer["for_review"]), {self.a, self.b, self.c} - {omitted})
            self.assertEqual(set(answer["for_review"].values()), {"North", "South"})
        pair = [self.line(d, d.title(), "decision", f"Sail {d} later.") for d in ("elm", "fir")]
        self.sync()
        routes.extend(rule(d, group("North", self.north)) for d in pair)
        claims.extend(claim(d, scope="later") for d in pair)
        self.assertEqual(self.check(routes, claims)["conflict"], pair)

    def test_unknowns_do_not_erase_proofs_or_verified_alternatives(self):
        pending = group("pending", dict(role="ticket", ref=None))
        self.routes[2]["any_of"] = [pending]
        self.assertEqual(self.check(claims=self.claims[:2])["conflict"], [self.a, self.b])
        self.routes[2]["any_of"].append(group("North", self.north))
        self.routes[1]["any_of"].append(group("South", self.south))
        self.assertEqual(self.check()["status"], "compatible")
        self.routes[0]["any_of"] = [group("North", dict(self.north, result="unmet"))]
        self.assertEqual(self.check()["conflict"], [self.a])

    def test_stale_or_inaccessible_decision_withholds_the_report(self):
        unavailable = dict(status="unresolved", conflict=[], decisions=[])
        secret = self.line("private", "Private", "decision", "Sail.", "person/maya")
        self.sync()
        self.assertEqual(self.check([rule(secret, group("North", self.north))], []), unavailable)
        self.line("change", "Change", "supersedes", f"Withdrawn: sailing [[Alder#^{self.a[-12:]}]]")
        self.sync()
        self.assertEqual(self.check(), unavailable)

    def test_reject_ambiguous_or_unbounded_input(self):
        unavailable = dict(status="unresolved", conflict=[], decisions=[])
        for claims in (self.claims * 2, [claim(self.a, role="unknown")],
                       [claim(self.a, slot="typo")], [claim(self.b, scope="")]):
            self.assertEqual(self.check(claims=claims), unavailable)
        valid = json.dumps(dict(rules=self.routes, exclusive=self.claims))
        for raw in ("[" * 2000, " " * 65537, '{"rules":[],' + valid[1:]):
            self.assertEqual(self.check(raw=raw), unavailable)
        self.assertEqual(self.check(self.routes * 2, []), unavailable)
        self.assertEqual(self.check(extra=("--decision", self.c)), unavailable)
        groups = [group(str(i), self.north) for i in range(9)]
        self.assertEqual(self.check([rule(d, *groups) for d in (self.a, self.b, self.c)], []),
                         unavailable)
        self.routes[0]["any_of"][0]["all_of"].append(self.north)
        self.assertEqual(self.check(), unavailable)


if __name__ == "__main__":
    unittest.main()
