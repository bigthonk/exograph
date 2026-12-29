"""Score minimum repairs with isolated readers and an independent small oracle."""

from itertools import product
import json
import shutil
import unittest

import conflicts
from test_conflicts import HERE, CrossingFixture, claim, group, rule


def inspection(name, state):
    leaf = dict(role="berth", status=state)
    if state != "unknown":
        leaf.update(ref=name, source_id=name)
    return dict(id=name, status=state, requirements=[leaf])


class Enumeration(unittest.TestCase):
    def test_all_5832_inspection_and_permission_patterns(self):
        # A and B compete for North. Moving B to South displaces C to East.
        berths = ("NS", "NS", "SE")
        slots = {(d, s, "berth"): dict(scope="tide", slot=s)
                 for d, pair in enumerate(berths) for s in pair}
        for pattern in product(("qualifies", "fails", "unknown"), repeat=6):
            reports = [dict(decision=d, groups=[inspection(s, pattern[2 * d + j])
                                                for j, s in enumerate(pair)])
                       for d, pair in enumerate(berths)]
            for allowed in product((False, True), repeat=3):
                policy = {d: dict(current=a, allowed=[b] if allowed[d] else [], protected=[])
                          for d, (a, b) in enumerate(berths)}
                # Exhaust all eight move masks independently of the search.
                by_cost = {}
                for moves in product((0, 1), repeat=3):
                    if any(move and not ok for move, ok in zip(moves, allowed)):
                        continue
                    states = [pattern[2 * d + move] for d, move in enumerate(moves)]
                    plan = tuple(pair[move] for pair, move in zip(berths, moves))
                    occupied = {s for s, state in zip(plan, states) if state == "qualifies"}
                    if "fails" in states or len(occupied) < states.count("qualifies"):
                        continue
                    by_cost.setdefault(sum(moves), set()).add(None if "unknown" in states else plan)
                answer = conflicts.preview(reports, slots, policy)
                expected = by_cost[min(by_cost)] if by_cost else set()
                if not expected or None in expected:
                    self.assertEqual(answer["status"], "unresolved" if expected else "no_repair")
                    self.assertEqual(answer["proposals"], [])
                else:
                    self.assertEqual(answer["minimum_changes"], min(by_cost))
                    self.assertEqual({tuple(p["for_review"].values()) for p in answer["proposals"]},
                                     expected, (pattern, allowed))

    def test_tie_limit_withholds_partial_answers(self):
        reports = [dict(decision=d, groups=[inspection("N", "fails"),
                                            inspection("S", "qualifies"),
                                            inspection("E", "qualifies")]) for d in range(6)]
        policy = {d: dict(current="N", allowed=["S", "E"], protected=[]) for d in range(6)}
        self.assertEqual(len(conflicts.preview(reports[:5], {}, policy)["proposals"]), 32)
        report = conflicts.preview(reports, {}, policy)
        self.assertEqual((report["status"], report["reason"]), ("unresolved", "too_many_ties"))
        self.assertEqual(report["proposals"], [])


class Repairs(CrossingFixture):
    def setUp(self):
        super().setUp()
        self.policy = {}
        for route, slot in zip(self.routes, self.claims.copy()):
            d = route["decision"]
            route["any_of"].append(group("South", self.south, self.dispatch))
            self.claims.append(claim(d, "South", slot["scope"]))
            self.policy[d] = dict(current="North", allowed=["South"], protected=["endorsement"])

    def preview(self, permissions=None, extra=(), **kwargs):
        path = self.root.parent / "permissions.json"
        path.write_text(json.dumps(self.policy) if permissions is None else permissions)
        return self.check(extra=("--repair", path, *extra), **kwargs)

    def test_documented_permissions(self):
        text = (HERE / "README.md").read_text().split("## Preview a repair")[1]
        raw = text.split("```json\n")[1].split("```")[0]
        claims = [c for c in self.claims if c["decision"] != self.c]
        report = self.preview(raw, routes=self.routes[:2], claims=claims)
        self.assertEqual(len(report["proposals"]), 2)
        data = (HERE / "eval/crossings.json").read_text()
        missing = self.preview(raw, routes=self.routes[:2], raw=data)
        self.assertEqual(missing["status"], "unresolved")
        locked = {d: dict(p, allowed=[]) for d, p in json.loads(raw).items()}
        report = self.preview(json.dumps(locked), routes=self.routes[:2], raw=data)
        self.assertEqual(report["status"], "no_repair")

    def test_all_smallest_changes_and_citations(self):
        ordinary = self.check()
        self.assertEqual(ordinary["status"], "compatible")
        self.assertNotIn("proposals", ordinary)
        before = {p: p.read_bytes() for p in self.root.glob("vaults/**/*.md")}
        report = self.preview()
        self.assertEqual(report["status"], "repairable")
        self.assertEqual(report["minimum_changes"], 1)
        self.assertEqual(len(report["proposals"]), 2)
        self.assertEqual(report["collisions"][0]["scope"], "first tide")
        self.assertEqual(report["decisions"], ordinary["decisions"])
        for plan, moving in zip(report["proposals"], (self.b, self.a)):
            self.assertEqual(plan["for_review"],
                             {d: "South" if d == moving else "North" for d in self.policy})
            change, = plan["changes"]
            self.assertEqual(change["decision"], moving)
            self.assertEqual((change["from"], change["to"]), ("North", "South"))
            role, = change["roles"]
            self.assertEqual(role["role"], "berth")
            for side, source in (("before", self.north), ("after", self.south)):
                self.assertEqual(role[side]["ref"], source["ref"])
                self.assertEqual(role[side]["source_id"], source["source_id"])
                self.assertEqual(role[side]["exclusive"]["slot"], source["origin"])
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(self.preview(actor="agent:scout", extra=("--for", "person:tomas")), report)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.glob("vaults/**/*.md")})

    def test_protection_overrides_permission(self):
        self.policy[self.a]["protected"].append("berth")
        plan, = self.preview()["proposals"]
        self.assertEqual(plan["for_review"][self.b], "South")
        self.policy[self.b]["allowed"] = []
        self.assertEqual(self.preview()["status"], "no_repair")
        # The same evidence with a different allocation is still a change.
        self.routes[0]["any_of"][1]["all_of"][0] = self.north
        self.assertEqual(self.preview()["status"], "no_repair")
        self.policy[self.a]["protected"] = ["endorsement"]
        self.routes[0]["any_of"][1]["all_of"].pop()
        self.assertEqual(self.preview()["status"], "no_repair")
        # A different endorsement does not preserve the protected one.
        other = self.evidence("endorsement", "Harbor", "Harbor approves the crossing.")
        self.sync()
        self.routes[0]["any_of"][1] = group("South", self.south, other)
        self.assertEqual(self.preview()["status"], "no_repair")

    def test_unavailable_protected_requirement_cannot_be_replaced(self):
        self.policy[self.b]["allowed"] = []
        self.routes[0]["any_of"][0]["all_of"][1] = dict(role="endorsement", ref=None)
        report = self.preview()
        self.assertEqual(report["status"], "unresolved")
        self.assertEqual(report["proposals"], [])

    def test_disputed_protected_requirement_keeps_a_possible_switch_open(self):
        reports = self.check()["decisions"]
        self.policy[self.b]["allowed"] = []
        self.line("issue", "Review", "contradiction",
                  "Disputed [[Dispatch report#^" + self.dispatch["ref"][-12:] + "]]")
        self.sync()
        report = self.preview()
        self.assertEqual(report["status"], "unresolved")
        for g in report["decisions"][0]["groups"]:
            endorsement = g["requirements"][1]
            self.assertEqual(endorsement["reason"], "disputed")
            self.assertEqual(endorsement["ref"], self.dispatch["ref"])

        # There is no common snapshot. Simulate the dispute arriving
        # between reads of the same protected requirement.
        reports[0]["groups"][1] = report["decisions"][0]["groups"][1]
        _, slots = conflicts.parse(json.dumps(dict(rules=self.routes, exclusive=self.claims)),
                                   list(self.policy))
        for allowed in ([], ["South"]):
            self.policy[self.b]["allowed"] = allowed
            answer = conflicts.preview(reports, slots, self.policy)
            self.assertEqual(answer["status"], "unresolved")
            self.assertEqual(answer["proposals"], [])

    def test_second_conflict_outside_first_pair(self):
        fir = self.line("fir", "Fir", "decision", "Sail Fir on the next tide.")
        self.sync()
        self.routes.append(rule(fir, *self.routes[2]["any_of"]))
        self.claims.extend(claim(fir, s, "next tide") for s in ("North", "South"))
        self.policy[fir] = self.policy[self.c].copy()
        report = self.preview()
        self.assertEqual(report["minimum_changes"], 2)
        self.assertEqual({tuple(p["for_review"].values()) for p in report["proposals"]},
                         {first + second for first in [("North", "South"), ("South", "North")]
                          for second in [("North", "South"), ("South", "North")]})
        self.policy[fir]["allowed"] = self.policy[self.c]["allowed"] = []
        self.assertEqual(self.preview()["status"], "no_repair")

    def test_unknown_tie_and_failed_route(self):
        private = self.evidence("berth", "Restricted", "Secret clearance.", "person/maya")
        self.sync()
        leaves = self.routes[0]["any_of"][1]["all_of"]
        leaves[0] = private
        scope = ("--vault", "person/maya")
        self.assertEqual(len(self.preview(actor="person:maya", extra=scope)["proposals"]), 2)
        hidden = self.preview(extra=scope)
        self.assertEqual(hidden["status"], "unresolved")
        self.assertEqual(hidden["proposals"], [])
        self.assertEqual(hidden, self.preview(actor="person:maya"))
        for value in ("maya", "restricted", "secret", private["ref"], private["source_id"]):
            self.assertNotIn(value, json.dumps(hidden).lower())
        leaves[0] = dict(role="berth", ref=None)
        self.policy[self.b]["allowed"] = []
        self.assertEqual(self.preview()["status"], "unresolved")
        leaves[0] = dict(self.south, result="unmet")
        self.assertEqual(self.preview()["status"], "no_repair")
        self.policy[self.b].update(current="South", allowed=[])
        leaves[0] = dict(role="berth", ref=None)
        report = self.preview()
        self.assertEqual((report["status"], report["minimum_changes"]), ("unchanged", 0))

    def test_invalid_permissions_and_stale_decision_withhold_details(self):
        empty = dict(status="unresolved", decisions=[], proposals=[])
        valid = json.dumps(self.policy)
        for raw in ("{}", " " * 65537, "[" * 2000, '{"x":1,"x":2,' + valid[1:]):
            self.assertEqual(self.preview(raw), empty)
        for change in (dict(allowed=["West"]), dict(current="West"), dict(protected=["typo"]),
                       dict(allowed=["North"]), dict(allowed=["South", "South"]),
                       dict(allowed="South"), dict(protected=None), dict(override=True)):
            self.assertEqual(self.preview(json.dumps({
                **self.policy, self.a: dict(self.policy[self.a], **change)})), empty)
        self.line("change", "Change", "supersedes", f"Withdrawn: sailing [[Alder#^{self.a[-12:]}]]")
        self.sync()
        self.assertEqual(self.preview(), empty)
