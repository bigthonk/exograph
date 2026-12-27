"""Offline controls and end-to-end checks with the portable Exograph server."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import demo
import what_if


class Replay(unittest.TestCase):
    """Extend the public lineage transcript with scope and empty incoming pages."""

    def setUp(self):
        self.server = what_if.lineage.Replay()
        self.hidden = None
        self.missing_edge = False
        self.cut_incoming = False

    def call(self, tool, args):
        self.assertIn(tool, ("status", "read", "links"))
        if tool == "status":
            self.assertEqual(args, {})
            return True, {"server": {"vaults": ["org"]}, "vault": {"skipped": {}}}, 0
        self.assertEqual(args["vault"], "org")
        if args.get("direction") == "in":
            if self.cut_incoming:
                return True, {"cut": True}, 0
            return True, {"edges": [], "more": False}, 0
        if args["note"] == self.hidden:
            return False, {"message": "private diagnostic"}, 0
        if self.missing_edge and tool == "links" and args["note"] == "paper.md":
            return True, {"edges": [], "more": False}, 0
        return self.server.call(tool, args)

    def compare(self, decision=("claims.md", "41dd9bed37a1")):
        before = json.dumps(self.server.rows)
        report = what_if.compare(self, "org", decision, ("digest.md", "59d8a6ff7488"))
        self.assertEqual(json.dumps(self.server.rows), before)
        return report

    def claim_and_edges(self):
        for tool, args, body in self.server.rows:
            if args["note"] != "claims.md":
                continue
            if tool == "read":
                claim = body["lines"][1]
            elif args["line_id"] == "41dd9bed37a1" and "anchor" in args["kind"]:
                return claim, body["edges"]
        self.fail("missing replay")

    def test_file_versions_share_an_origin_but_whole_commits_do_not(self):
        claim, edges = self.claim_and_edges()
        for digit in ("a", "b"):
            commit = digit * 40
            for path in ("lib.rs", None):
                target = dict(repo="city/app", commit=commit)
                if path:
                    target["path"] = path
                pin = "code://city/app" + ("/lib.rs" if path else "") + "@" + commit
                drift = dict(anchor=pin, drift="none")
                claim["anchors"].append(drift)
                edges.append({"kind": "anchor", "depth": 1, "drift": drift,
                              "from": claim["loc"], "to": target})
        report = self.compare()
        self.assertEqual(report["result"], "support remains")
        self.assertEqual(report["origins_remaining"], 5)
        self.assertEqual(sum(p[-1]["via"] == "anchor" for p in report["remaining"]), 4)

    def test_different_review_targets_with_the_same_id_need_both_edges(self):
        claim, edges = self.claim_and_edges()
        claim["category"] = "contradiction"
        claim["pointers"] = [dict(type="contradicts", target=title, line_id="59d8a6ff7488",
                                  resolved=True) for title in ("Digest", "Twin")]
        digest = next(body["lines"][0]["loc"] for tool, args, body in self.server.rows
                      if tool == "read" and args["note"] == "digest.md")
        edges.append({"kind": "relation", "name": "contradicts", "depth": 1,
                      "from": claim["loc"], "to": digest})
        report = self.compare()
        self.assertEqual(report["result"], "unknown")
        self.assertEqual(len(report["reviews"]), 1)

        # A second edge to the same note with different metadata survives
        # lineage's whole-edge deduplication. It cannot stand in for Twin.
        edges.append(dict(edges[-1], by={"actor": "person:alex", "kind": "human"}))
        self.assertEqual(self.compare()["result"], "unknown")
        edges[-1]["to"] = dict(digest, note="twin.md")
        self.assertEqual(self.compare()["result"], "support remains")

    def test_empty_derived_read_cannot_become_a_source(self):
        read = what_if.lineage.read

        def empty_paper(server, target):
            if target["note"] == "paper.md":
                return None
            return read(server, target)

        with patch.object(what_if.lineage, "read", empty_paper):
            report = self.compare()
        self.assertEqual(report["result"], "unknown")
        self.assertEqual(len(report["remaining"]), 2)
        self.assertTrue(all(p[-1]["loc"]["note"].startswith("sources/")
                            for p in report["lost"] + report["remaining"]))

    def test_continuity_lift_excluding_only_the_digest(self):
        report = self.compare()
        self.assertEqual(report["result"], "support remains")
        self.assertEqual((len(report["lost"]), len(report["remaining"])), (2, 3))
        self.assertEqual((report["origins_before"], report["origins_remaining"]), (2, 2))
        endorsed = self.compare(("review.md", "202c8133b040"))
        self.assertEqual(len(endorsed["lost"]), 2)
        self.assertEqual(endorsed["remaining"][0][1]["via"], "endorses")
        self.assertEqual(endorsed["origins_remaining"], 1)

    def test_overlapping_omissions_lose_each_path_once(self):
        decision = ("claims.md", "41dd9bed37a1")
        digest = ("digest.md", "59d8a6ff7488")
        scout = ("scout.md", "a3247ed037ce")
        paper = ("paper.md", "db64faaa580c")
        report = what_if.compare(self, "org", decision, scout, paper, digest)
        self.assertEqual(report["result"], "support remains")
        self.assertIs(report["joint_loss"], False)
        self.assertEqual([row["paths_remaining"] for row in report["single_omissions"]],
                         [3, 4, 4])
        self.assertEqual(len(report["lost"]), 3)  # Scout already goes through Digest.
        self.assertEqual(report["origins_remaining"], 2)
        self.assertEqual({p[-1]["loc"]["note"] for p in report["remaining"]},
                         {"sources/notice.md", "sources/visit.md"})
        self.assertEqual(report, what_if.compare(self, "org", decision, digest, scout, paper))

    def test_invalid_sets_fail_before_reading(self):
        with tempfile.TemporaryDirectory() as home:
            base = demo.command("no-such-binary", home)
            for extra in (["--exclude", "dispatch.md", demo.line_id(demo.NOTICE)],
                          ["--exclude", "route.md", demo.line_id(demo.CHOICE)],
                          ["--exclude", "visit.md", "invalid"],
                          [arg for i in range(8) for arg in ("--exclude", f"{i}.md", "0" * 12)]):
                result = subprocess.run(base + extra, capture_output=True,
                                        env={"HOME": home, "PATH": os.environ["PATH"]})
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertEqual(result.stdout, b"")

    def test_failed_origin_read_does_not_erase_other_paths(self):
        self.hidden = "sources/notice.md"
        report = self.compare()
        self.assertEqual(report["result"], "unknown")
        self.assertEqual(len(report["remaining"]), 1)
        self.assertEqual(report["lost"], [])
        self.assertNotIn("private diagnostic", json.dumps(report))
        self.assertNotIn(self.hidden, json.dumps(report))

    def test_limits_cannot_produce_a_negative_result(self):
        with patch.object(what_if.lineage, "MAX_VISITS", 1):
            report = self.compare()
        self.assertEqual(report["result"], "unknown")
        self.assertIn("walk limit", {gap["reason"] for gap in report["unknowns"]})

    def test_missing_edge_and_cut_reviews_are_unknown(self):
        self.missing_edge = True
        report = self.compare()
        self.assertEqual(report["result"], "unknown")
        self.assertIn("citation targets disagree", {gap["reason"] for gap in report["unknowns"]})
        self.missing_edge = False
        self.cut_incoming = True
        report = self.compare()
        self.assertEqual(report["result"], "unknown")
        self.assertEqual(len(report["remaining"]), 3)
        self.assertIn("incoming relations incomplete", {gap["reason"] for gap in report["unknowns"]})


def inputs(root):
    return {p.relative_to(root): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in root.rglob("*") if p.is_file()}


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to the portable executable")
class Portable(unittest.TestCase):
    binary = os.environ.get("EXOGRAPH")

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        self.env = {"HOME": home.name, "PATH": os.environ["PATH"]}

    def seed(self, **extra):
        demo.seed(self.binary, self.root, self.env, {**demo.NOTES, **extra})

    def run_case(self, code=0, **args):
        before = inputs(self.root)
        result = subprocess.run(demo.command(self.binary, self.root, **args), env=self.env,
                                text=True, capture_output=True)
        self.assertEqual(inputs(self.root), before)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        self.assertTrue(report["hypothetical"])
        self.assertEqual(report["result"] == "unknown", code == 1)
        self.assertEqual(bool(report["unknowns"]), code == 1)
        return report

    def test_lift_copies_two_origins_dispute_and_rebuild(self):
        self.seed()
        report = self.run_case()
        self.assertEqual(report["result"], "support remains")
        self.assertEqual((report["origins_before"], report["origins_remaining"]), (2, 1))
        self.assertEqual(len(report["lost"]), 4)
        self.assertEqual(len(report["remaining"]), 1)
        self.assertEqual({path[1]["loc"]["note"] for path in report["lost"]},
                         {"dispatch.md", "digest.md", "scout.md", "paper.md"})
        for path in report["lost"]:
            self.assertEqual(path[-2]["loc"], report["excluded"])
            self.assertEqual(path[-1]["loc"]["note"], "sources/bulletin.md")
        self.assertEqual(report["remaining"][0][-1]["loc"]["note"], "sources/visit.md")
        for path in report["lost"] + report["remaining"]:
            self.assertEqual(path[0]["loc"], report["decision"])
            for hop in path:
                self.assertEqual(hop["loc"]["vault"], "org")
                self.assertTrue(hop["loc"]["checksum"].startswith("sha256:"))
        dispute, = report["reviews"]
        self.assertEqual(dispute["name"], "contradicts")
        self.assertEqual(dispute["from"]["line_id"], demo.line_id(demo.OBJECTION))
        self.assertEqual(dispute["to"], report["decision"])
        joint = self.run_case(extra_excludes=[("visit", demo.VISIT)])
        shutil.rmtree(self.root / "index")
        subprocess.run([self.binary, "sync", "--root", self.root, "--no-fetch"], check=True,
                       env=self.env, stdout=subprocess.DEVNULL)
        self.assertEqual(self.run_case(), report)
        self.assertEqual(self.run_case(extra_excludes=[("visit", demo.VISIT)]), joint)

    def test_single_origin_and_unrelated_same_id(self):
        choice = demo.CHOICE.replace(" src:[[Visit]]", "")
        self.seed(early=("Early", choice), twin=("Twin", demo.NOTICE))
        report = self.run_case(decision=("early", choice))
        self.assertEqual(report["result"], "no remaining paths")
        self.assertEqual(report["origins_before"], 1)
        self.assertEqual(report["remaining"], [])
        other = self.run_case(exclude=("twin", demo.NOTICE))
        self.assertEqual(other["result"], "unchanged")
        self.assertEqual(other["lost"], [])
        self.assertEqual(len(other["remaining"]), 5)
        self.assertEqual(self.run_case(exclude=("objection", demo.OBJECTION))["reviews"],
                         other["reviews"])

    def test_joint_loss_matches_both_singles_and_preserves_dissent(self):
        self.seed()
        dispatch = ("dispatch", demo.NOTICE)
        visit = ("visit", demo.VISIT)
        joint = self.run_case(extra_excludes=[visit])
        self.assertEqual(joint["result"], "no remaining paths")
        self.assertIs(joint["joint_loss"], True)
        self.assertEqual(joint["remaining"], [])
        self.assertEqual((joint["origins_before"], joint["origins_remaining"]), (2, 0))
        self.assertEqual(len(joint["lost"]), 5)
        objection, = joint["reviews"]
        self.assertEqual(objection["name"], "contradicts")
        self.assertEqual(objection["from"]["line_id"], demo.line_id(demo.OBJECTION))
        self.assertEqual(joint, self.run_case(exclude=visit, extra_excludes=[dispatch]))
        for index, (pair, paths_left) in enumerate(((dispatch, 1), (visit, 4))):
            single = self.run_case(exclude=pair)
            self.assertEqual(single["result"], "support remains")
            self.assertEqual(len(single["remaining"]), paths_left)
            self.assertEqual(single["origins_remaining"], 1)
            self.assertEqual(joint["excluded"][index], single["excluded"])
            self.assertEqual(joint["single_omissions"][index], dict(
                excluded=single["excluded"], paths_remaining=len(single["remaining"]),
                origins_remaining=single["origins_remaining"]))
            self.assertEqual(joint["reviews"], single["reviews"])
            self.assertCountEqual(joint["lost"], single["lost"] + single["remaining"])

    def test_copies_share_one_origin_and_dispatch_alone_removes_it(self):
        choice = "- [decision] Use the ramp. #stated src:[[Digest]] src:[[Paper]] (2026-03-20)"
        self.seed(copies=("Copies", choice))
        digest = ("digest", demo.report("Dispatch"))
        paper = ("paper", digest[1])  # Identical line IDs in different notes.
        report = self.run_case(decision=("copies", choice), exclude=digest, extra_excludes=[paper])
        self.assertIs(report["joint_loss"], True)
        self.assertEqual(report["origins_before"], 1)
        self.assertEqual(len(report["lost"]), 2)
        self.assertEqual([row["origins_remaining"] for row in report["single_omissions"]], [1, 1])
        overlap = self.run_case(decision=("copies", choice), exclude=("dispatch", demo.NOTICE),
                                extra_excludes=[digest])
        self.assertEqual(overlap["result"], "no remaining paths")
        self.assertIs(overlap["joint_loss"], False)
        self.assertEqual([s["paths_remaining"] for s in overlap["single_omissions"]], [1, 0])

    def test_eight_unrelated_observations_with_the_dispatch_id(self):
        copies = {f"twin{i}": (f"Twin {i}", demo.NOTICE) for i in range(8)}
        self.seed(**copies)
        first, *others = [(name, demo.NOTICE) for name in copies]
        report = self.run_case(exclude=first, extra_excludes=others)
        self.assertEqual(report["result"], "unchanged")
        self.assertEqual(len(report["single_omissions"]), 8)
        self.assertEqual(len(report["remaining"]), 5)
        self.assertEqual(report["origins_remaining"], 2)

    def test_cycle_and_invisible_origin_keep_partial_paths(self):
        choice = demo.CHOICE.replace("src:[[Visit]]", "src:[[Loop]] src:[[Hidden]]")
        self.seed(broken=("Broken", choice), loop=("Loop", demo.report("Back")),
                  back=("Back", demo.report("Loop")),
                  **{"person/alex/sources/secret": ("Hidden", "private field notes")})
        report = self.run_case(1, decision=("broken", choice), actor="person:bob")
        self.assertEqual(len(report["lost"]), 4)
        self.assertEqual(report["remaining"], [])
        reasons = {gap["reason"] for gap in report["unknowns"]}
        self.assertIn("cycle", reasons)
        self.assertIn("unresolved citation", reasons)
        for private in ("Hidden", "person/alex", "secret", "private field notes"):
            self.assertNotIn(private, json.dumps(report))
        denied = self.run_case(1, actor="person:bob", vault="person/alex")
        self.assertIsNone(denied["remaining"])

    def test_cycle_or_restricted_path_prevents_apparent_joint_loss(self):
        loop = demo.CHOICE.replace(" #stated", " #stated src:[[Loop]]")
        hidden = demo.CHOICE.replace(" #stated", " #stated src:[[Hidden]]")
        self.seed(cyclic=("Cyclic", loop), restricted=("Restricted", hidden),
                  loop=("Loop", demo.report("Back")), back=("Back", demo.report("Loop")),
                  **{"person/alex/sources/secret": ("Hidden", "private field notes")})
        for name, choice, reason in (("cyclic", loop, "cycle"),
                                     ("restricted", hidden, "unresolved citation")):
            joint = self.run_case(1, decision=(name, choice), actor="person:bob",
                                  extra_excludes=[("visit", demo.VISIT)])
            self.assertIsNone(joint["joint_loss"])
            self.assertEqual(joint["remaining"], [])
            self.assertEqual([s["paths_remaining"] for s in joint["single_omissions"]], [1, 4])
            self.assertIn(reason, {gap["reason"] for gap in joint["unknowns"]})
            for private in ("Hidden", "person/alex", "secret", "private field notes"):
                self.assertNotIn(private, json.dumps(joint))

    def test_missing_and_ambiguous_exclusions_have_no_verdict(self):
        self.seed(twice=("Twice", demo.NOTICE + "\n" + demo.NOTICE))
        for name in ("absent", "twice"):
            report = self.run_case(1, exclude=(name, demo.NOTICE))
            self.assertIsNone(report["lost"])
            self.assertIsNone(report["remaining"])
            self.assertIsNone(report["excluded"])
            self.assertEqual(len(report["reviews"]), 1)
            joint = self.run_case(1, extra_excludes=[(name, demo.NOTICE)])
            self.assertIsNone(joint["joint_loss"])
            self.assertIsNone(joint["single_omissions"])
            self.assertIsNone(joint["remaining"])
            self.assertEqual(joint["reviews"], report["reviews"])

    def test_ambiguous_derived_note_is_not_an_origin(self):
        self.seed(dispatch=("Dispatch", demo.NOTICE + "\n" + demo.VISIT))
        report = self.run_case(1, exclude=("visit", demo.VISIT))
        self.assertEqual(report["origins_before"], 1)
        self.assertEqual(report["remaining"], [])
        self.assertEqual(len(report["lost"]), 1)

    def test_status_counts_skips_across_readable_vaults_only(self):
        self.seed(**{"person/alex/large": ("Large", "x" * (8 * 1024 * 1024))})
        report = self.run_case(1)
        self.assertIn("index skipped inputs", {g["reason"] for g in report["unknowns"]})
        self.assertEqual(self.run_case(actor="person:bob")["result"], "support remains")

    def test_only_incoming_stated_reasons_count(self):
        pointer = f"[[Route#^{demo.line_id(demo.CHOICE)}]]"
        reason = f"- [reason] Avoid steps. {pointer} #stated src:[[Field visit]] (2026-03-20)"
        self.seed(reasons=("Reasons", reason + "\n" + reason.replace("#stated", "#hunch")))
        report = self.run_case(exclude=("reasons", reason))
        path, = report["lost"]
        self.assertEqual([hop["via"] for hop in path], ["decision", "stated reason", "src"])
        self.assertEqual(len(report["remaining"]), 5)
        self.assertEqual(report["origins_remaining"], 2)

    def test_unsourced_stated_reason_leaves_cited_support_intact(self):
        pointer = f"[[Route#^{demo.line_id(demo.CHOICE)}]]"
        reason = f"- [reason] Avoid steps. {pointer} #stated (2026-03-20)"
        self.seed(reasons=("Reasons", reason))
        report = self.run_case()
        self.assertEqual(report["result"], "support remains")
        self.assertEqual(len(report["lost"]), 4)
        path, = report["remaining"]
        self.assertEqual(path[-1]["loc"]["note"], "sources/visit.md")
        self.assertEqual(self.run_case(exclude=("reasons", reason))["result"], "unchanged")

    def test_stated_reason_with_unresolved_source_still_reports_a_gap(self):
        pointer = f"[[Route#^{demo.line_id(demo.CHOICE)}]]"
        reason = f"- [reason] Avoid steps. {pointer} #stated src:[[Missing]] (2026-03-20)"
        self.seed(reasons=("Reasons", reason))
        report = self.run_case(1)
        self.assertIn("unresolved citation", {gap["reason"] for gap in report["unknowns"]})
        self.assertEqual(len(report["remaining"]), 1)

    def test_decision_mention_of_a_question_is_neither_support_nor_a_review(self):
        question = "- [question] Which route? #stated src:[[Bulletin]] (2026-03-20)"
        choice = (f"- [decision] Use the ramp. [[Plan#^{demo.line_id(question)}]] "
                  "#stated src:[[Visit]] (2026-03-20)")
        self.seed(plan=("Plan", question + "\n" + choice))
        report = self.run_case(decision=("plan", choice), exclude=("visit", demo.VISIT))
        self.assertEqual(report["result"], "no remaining paths")
        self.assertEqual(len(report["lost"]), 1)
        self.assertEqual(report["reviews"], [])

    def test_reviews_on_a_lost_path_survive_the_comparison(self):
        pointer = f"[[Dispatch#^{demo.line_id(demo.NOTICE)}]]"
        update = f"- [supersedes] Lift open. {pointer} #stated (2026-03-21)"
        self.seed(update=("Update", update))
        report = self.run_case()
        self.assertEqual({r["name"] for r in report["reviews"]}, {"supersedes", "contradicts"})
        replacement, = [r for r in report["reviews"] if r["name"] == "supersedes"]
        self.assertEqual(replacement["to"], report["excluded"])


if __name__ == "__main__":
    unittest.main()
