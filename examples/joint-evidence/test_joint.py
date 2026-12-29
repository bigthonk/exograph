"""Replay the release question and synthetic variants with fresh readers."""
from datetime import date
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
from unittest.mock import patch

import joint

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "eval/continuity"))
import timeline  # noqa: E402
sys.path.insert(0, str(REPO / "eval/reasoning_gate"))
from followup import QUESTIONS  # noqa: E402

BINARY = os.environ.get("EXOGRAPH", REPO / "rattle/rust/target/debug/exograph")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def group(name, *requirements):
    return {"id": name, "all_of": list(requirements)}


class Reader(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = dict(HOME=tmp.name, XDG_CONFIG_HOME=tmp.name, PATH=os.environ["PATH"])
        self.root = Path(tmp.name) / "root"
        self.root.mkdir()
        (self.root / "exograph.toml").write_text(
            'schema = 2\norganisation = "fernway"\n[people.tomas]\n[people.maya]\n'
            '[agents.scout]\nowner = "person:tomas"\n')
        self.decision = self.line("release", "Release", "decision",
                                  "Consider rc3 for everyone after review.")

    def write(self, vault, path, content):
        file = self.root / "vaults" / vault / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)
        return file

    def line(self, name, title, category, words, vault="org"):
        text = f"[{category}] {words} #stated (2026-03-20)"
        self.write(vault, name + ".md", f"# {title}\n\n- {text}\n")
        return f"{vault}:{name}.md#^{digest(text)[:12]}"

    def evidence(self, role, title, words, vault="org", source=None, result="met"):
        source = source or f"# {title}\n\nm1 {words}\n"
        name = title.split()[0].lower()
        self.write(vault, f"sources/{name}.md", source)
        ref = self.line(name + "-report", title + " report", "status",
                        f"{words} src:[[{title}]]", vault)
        return dict(role=role, ref=ref, result=result, origin=title,
                    source_id="sha256:" + digest(source))

    def sync(self):
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"],
                       env=self.env, check=True, stdout=subprocess.DEVNULL, timeout=30)

    def read(self, *groups, actor="person:tomas", extra=(), decision=None, raw=None):
        data = {"decision": self.decision, "any_of": groups}
        proc = subprocess.run(
            [sys.executable, HERE / "joint.py", "--root", self.root, "--binary", BINARY,
             "--as", actor, "--decision", decision or self.decision, *extra],
            input=json.dumps(data) if raw is None else raw, env=self.env,
            text=True, capture_output=True, timeout=30)
        self.assertEqual(proc.stderr, "")
        report = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, {"qualifies": 0, "fails": 1, "unknown": 2}[report["status"]])
        return report


class Continuity(Reader):
    def test_kestrel_followup(self):
        # Manually classified views of the Kestrel "first" snapshot.
        self.decision = self.line("crossing", "Kestrel", "decision", "Choose a crossing.")
        withdrawn = self.evidence("Dispatch:Alder", "Withdrawal", "Alder withdrawn.", result="unmet")
        endorsed = self.evidence("Dispatch:Birch", "Dispatch", "Birch endorsed.")
        north = dict(role="Safety:North", ref=None, kind="observation")
        south = dict(role="Safety:South", ref=None, kind="observation")
        passed = self.evidence("Safety:South", "Inspection", "South passed.")
        cleared = self.evidence("Safety:North", "North", "North passed.")
        pending = dict(role="Dispatch:Birch", ref=None, kind="human_choice")
        self.sync()
        for view, inspection, birch in (("inspection", north, group("Birch", endorsed, south)),
                                        ("approval", north, group("Birch", pending, passed)),
                                        ("complete", cleared, group("Birch", endorsed, passed))):
            with self.subTest(view=view):
                review = self.read(group("Alder", withdrawn, inspection), birch)["review"]
                expected = QUESTIONS[view, "first"]
                kind = "human_choice" if view == "approval" else "observation"
                item = dict(role=expected, kind=kind, reason="unrecorded")
                self.assertEqual(review["conditions"], {"c1": item} if expected else {})
                route = dict(group="Birch", needs=["c1"])
                self.assertEqual(review["alternatives"], [route] if expected else [])

    def test_continuity_release_rc3(self):
        story = timeline.load()
        sources = timeline.window(story, "2026-03-20")["sources"]
        activity, thread = sources[:2]
        tests = self.evidence("tests", activity["title"], activity["messages"][-1],
                              source=timeline.source_text(activity))
        pending = self.evidence("Maya approval", thread["title"], thread["messages"][4],
                                source=timeline.source_text(thread), result="unmet")
        self.sync()
        expected = story["expected"]["2026-03-20"]["release"]
        # Accepting any positive link alone gives the wrong disposition.
        self.assertNotEqual(any(r["result"] == "met" for r in [tests, pending]), expected["allowed"])
        report = self.read(group("everyone", tests, pending))
        self.assertEqual(report["status"], "fails")
        self.assertEqual(report["review"]["alternatives"], [])
        self.assertEqual(bool(report["qualifying"]), expected["allowed"])
        missing, = [r for r in report["groups"][0]["requirements"] if r["status"] == "fails"]
        self.assertEqual(missing["role"], "Maya approval")
        self.assertEqual(missing["source_id"], pending["source_id"])
        self.assertEqual(timeline.message(story, expected["pending"]), thread["messages"][4])


class JointEvidence(Reader):
    def setUp(self):
        super().setUp()
        self.tests = self.evidence("tests", "CI", "rc3 passed all tests.")
        self.capacity = self.evidence("capacity", "Lab", "The lab can host 80 testers.")
        self.yes = self.evidence("Maya approval", "Meeting", "Maya approves rc3.")
        self.primary = group("normal", self.tests, self.capacity, self.yes)

    def test_documented_record(self):
        self.sync()
        example = (HERE / "README.md").read_text().split("```json\n")[1].split("```")[0]
        self.assertEqual(self.read(raw=example)["qualifying"], ["normal"])

    def test_shared_gap_one_observation_and_pending_choice(self):
        capacity = dict(role="capacity", ref=None, kind="observation")
        choice = dict(role="Maya extended approval", ref=None, kind="human_choice")
        failed = self.evidence("tests", "Regression", "Mandatory test failed.", result="unmet")
        private = self.evidence("inspection", "Checklist", "Inspection passed.", "person/maya")
        self.sync()

        def check(lab, *extra):
            return self.read(group("extended", lab, choice, private), group("blocked", failed, choice),
                             group("normal", self.tests, lab, self.yes),
                             extra=("--vault", "person/maya", *extra))

        before = check(capacity)
        self.assertEqual(before["status"], "unknown")
        self.assertEqual(before["groups"][1]["requirements"][0]["reason"], "unmet")
        example = (HERE / "README.md").read_text().split("```json\n")[2].split("```")[0]
        self.assertEqual(before["review"], json.loads(example))
        limited = check(capacity, "--limit", "1")
        self.assertTrue(limited["review"]["partial"])
        self.assertTrue(limited["review"]["truncated"])
        self.assertEqual(limited["review"]["alternatives"], before["review"]["alternatives"][:1])
        self.assertEqual(list(limited["review"]["conditions"]), ["c1"])
        self.assertEqual(limited["groups"], before["groups"])
        measured = self.evidence("capacity", "Measurement", "Room for both groups confirmed.")
        self.sync()
        after = check(measured)
        self.assertEqual(after["qualifying"], ["normal"])
        self.assertTrue(after["review"]["partial"])
        self.assertEqual(after["review"]["alternatives"], [dict(group="extended", needs=["c1", "c2"])])
        self.assertEqual(after["review"]["conditions"]["c1"]["kind"], "human_choice")
        self.assertEqual(after["review"]["conditions"]["c2"], dict(role="inspection", reason="unavailable"))
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(check(measured), after)

    def test_separate_slots_and_shared_dispute(self):
        self.line("issue", "Review", "contradiction",
                  "Capacity disputed [[Lab report#^" + self.capacity["ref"][-12:] + "]]")
        self.sync()
        gap = dict(role="test", ref=None)
        changed = dict(self.capacity, source_id=self.tests["source_id"])
        report = self.read(group("one", self.capacity, gap, gap),
                           group("two", self.capacity, dict(self.capacity, role="other"), changed))
        review = report["review"]
        self.assertTrue(review["partial"])
        self.assertFalse(review["truncated"])
        self.assertEqual(review["alternatives"], [dict(group="one", needs=["c1", "c2", "c3"]),
                                                  dict(group="two", needs=["c1", "c4", "c5"])])
        self.assertEqual(review["conditions"]["c1"], dict(
            role="capacity", reason="disputed", ref=self.capacity["ref"],
            source_id=self.capacity["source_id"], origin="Lab", result="met"))
        self.assertEqual(review["conditions"]["c4"]["role"], "other")
        self.assertEqual(review["conditions"]["c5"], dict(role="capacity", reason="unavailable"))

    def test_review_at_both_rule_limits(self):
        self.sync()
        roles = [dict(role="review", ref=None, kind=kind)
                 for kind in ("human_choice", "observation")]
        routes = [group(str(i), *roles, dict(role="tests", ref=None), dict(role=f"site {i}", ref=None))
                  for i in range(16)]
        review = self.read(*routes)["review"]
        self.assertFalse(review["partial"])
        self.assertEqual(len(review["conditions"]), 19)
        self.assertEqual(review["alternatives"], [
            dict(group=str(i), needs=["c1", "c2", "c3", f"c{i + 4}"]) for i in range(16)])

    def test_unclassified_role_cannot_be_assumed_to_be_a_measurement(self):
        self.sync()
        gap = dict(role="review", ref=None)
        review = self.read(group("unknown", gap),
                           group("data", dict(gap, kind="observation")))["review"]
        self.assertEqual(review["alternatives"], [dict(group="unknown", needs=["c1"]),
                                                  dict(group="data", needs=["c2"])])

    def test_each_prerequisite_can_block_the_route_alone(self):
        self.sync()
        for index, leaf in enumerate(self.primary["all_of"]):
            for change, expected in ((dict(leaf, result="unmet"), "fails"),
                                     (dict(role=leaf["role"], ref=None), "unknown")):
                with self.subTest(role=leaf["role"], expected=expected):
                    leaves = self.primary["all_of"].copy()
                    leaves[index] = change
                    report = self.read(group("normal", *leaves))
                    self.assertEqual(report["qualifying"], [])
                    self.assertEqual(report["status"], expected)
                    self.assertEqual(report["groups"][0]["requirements"][index]["status"], expected)

    def test_three_required_retraction_alternative_and_rebuild(self):
        backup = group("separate review",
                       self.evidence("retest", "Run", "New rc3 test passed."),
                       self.evidence("approval", "Call", "Maya approves the retested build."))
        self.sync()
        decision = self.root / "vaults/org/release.md"
        original = decision.read_bytes()
        before = self.read(self.primary, backup)
        self.assertEqual(before["qualifying"], ["normal", "separate review"])
        checks = before["groups"][0]["requirements"]
        self.assertEqual([c["role"] for c in checks], ["tests", "capacity", "Maya approval"])
        self.assertEqual([c["ref"] for c in checks], [c["ref"] for c in self.primary["all_of"]])
        self.line("withdrawal", "Correction", "supersedes",
                  "Withdrawn: rc3 approval [[Meeting report#^" + self.yes["ref"][-12:] + "]]")
        self.sync()
        failed = self.read(self.primary)
        self.assertEqual(failed["status"], "fails")
        self.assertEqual(failed["groups"][0]["requirements"][2]["reason"], "superseded")
        after = self.read(self.primary, backup, actor="agent:scout", extra=("--for", "person:tomas"))
        self.assertEqual(after["qualifying"], ["separate review"])
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(self.read(self.primary, backup), after)
        self.assertEqual(decision.read_bytes(), original)

    def test_copies_do_not_fill_two_slots(self):
        copy = self.line("summary", "Summary", "status", "Another report of rc3. src:[[CI]]")
        mirror = self.evidence("second run", "CI", "rc3 passed all tests.", "person/tomas")
        self.sync()
        repeated = dict(self.tests, ref=copy, role="retest", origin="another label")
        same_origin = dict(self.capacity, origin=self.tests["origin"])
        for other in (repeated, same_origin, self.tests):
            report = self.read(group("two", self.tests, other))
            self.assertEqual(report["status"], "fails")
            self.assertEqual(report["groups"][0]["reason"], "shared_origin")
        # Different documents and labels. Only the source bytes tie the reports together.
        mirror["origin"] = "private copy"
        report = self.read(group("two", self.tests, mirror), extra=("--vault", "person/tomas"))
        self.assertEqual(report["groups"][0]["reason"], "shared_origin")

    def test_restricted_missing_and_out_of_scope_look_alike(self):
        private = self.evidence("approval", "Confidential", "Secret review.", "person/maya")
        route = group("restricted", self.tests, private)
        self.sync()
        scope = ("--vault", "person/maya")
        self.assertEqual(self.read(route, actor="person:maya", extra=scope)["status"], "qualifies")
        hidden = self.read(route, extra=scope)
        self.assertEqual(hidden["status"], "unknown")
        self.assertTrue(hidden["review"]["partial"])
        self.assertEqual(hidden["review"]["conditions"],
                         {"c1": dict(role="approval", reason="unavailable")})
        # Neither equality nor differences between hidden references are public.
        other = dict(private, ref="person/maya:other.md#^0123456789ab")
        repeated = self.read(route, group("second", private), extra=scope)
        self.assertEqual(repeated, self.read(route, group("second", other), extra=scope))
        self.assertEqual(repeated["review"]["alternatives"], [
            dict(group="restricted", needs=["c1"]), dict(group="second", needs=["c2"])])
        self.assertEqual(list(repeated["review"]["conditions"].values()),
                         [dict(role="approval", reason="unavailable")] * 2)
        self.assertEqual(self.read(route, actor="person:maya"), hidden)
        self.assertEqual(self.read(route, self.primary, extra=scope)["qualifying"], ["normal"])
        self.assertEqual(hidden["groups"][0]["requirements"][1],
                         {"role": "approval", "status": "unknown", "reason": "unavailable"})
        for value in ("maya", "confidential", "secret", private["source_id"], private["ref"]):
            self.assertNotIn(value, json.dumps(hidden).lower())
        (self.root / "vaults/person/maya/confidential-report.md").unlink()
        self.sync()
        self.assertEqual(self.read(route, actor="person:maya", extra=scope), hidden)

    def test_unknown_failure_and_no_pooling(self):
        failed = self.evidence("capacity", "Limits", "Lab full.", result="unmet")
        pending = {"role": "approval", "ref": None}
        self.sync()
        a = group("a", self.tests, failed, pending)
        b = group("b", self.capacity, pending)
        report = self.read(a, b)
        self.assertEqual(report["status"], "unknown")
        self.assertEqual(report["qualifying"], [])
        self.assertEqual([g["status"] for g in report["groups"]], ["fails", "unknown"])
        self.assertEqual(report["groups"][0]["requirements"][2]["status"], "unknown")
        self.assertEqual(report["groups"][0]["requirements"][2]["reason"], "unrecorded")

    def test_changed_source_dispute_and_stale_decision(self):
        self.sync()
        self.assertEqual(self.read(self.primary)["status"], "qualifies")
        self.write("org", "sources/ci.md", "# CI\n\nm1 Failed.\n")
        self.sync()
        self.assertEqual(self.read(self.primary)["status"], "unknown")
        self.tests = self.evidence("tests", "CI", "rc3 passed all tests.")
        self.line("issue", "Review", "contradiction",
                  "Capacity disputed [[Lab report#^" + self.capacity["ref"][-12:] + "]]")
        self.sync()
        report = self.read(self.primary)
        self.assertEqual(report["status"], "unknown")
        disputed = report["groups"][0]["requirements"][1]
        self.assertEqual(disputed["status"], "unknown")
        self.assertEqual(disputed["reason"], "disputed")
        self.assertEqual(disputed["ref"], self.capacity["ref"])
        self.assertEqual(disputed["source_id"], self.capacity["source_id"])
        self.write("org", "sources/lab.md", "# Lab\n\nm1 Changed.\n")
        self.sync()
        self.assertEqual(self.read(self.primary)["groups"][0]["requirements"][1],
                         {"role": "capacity", "status": "unknown", "reason": "unavailable"})
        self.line("cancel", "Cancel", "supersedes",
                  "No more rc3 [[Release#^" + self.decision[-12:] + "]]")
        self.sync()
        self.assertEqual(self.read(group("other", self.tests))["groups"], [])

    def test_effective_dates_and_future_replacement(self):
        year = date.today().year
        past = self.line("past", "Old", "status",
                         f"@effective[{year - 2},{year - 1}) Pass src:[[CI]]")
        future = self.line("future", "Plan", "status", f"@effective:{year + 2} Pass src:[[CI]]")
        self.line("plan", "Plan change", "supersedes",
                  f"@effective:{year + 2} New plan [[Lab report#^{self.capacity['ref'][-12:]}]]")
        self.sync()
        report = self.read(group("old", dict(self.tests, ref=past)),
                           group("planned", dict(self.tests, ref=future)),
                           group("pending", self.capacity))
        self.assertEqual([g["requirements"][0]["reason"] for g in report["groups"]],
                         ["expired", "not_yet_valid", "unavailable"])
        self.assertEqual(report["status"], "unknown")

    def test_invalid_decision_never_starts_a_reader(self):
        data = json.dumps({"decision": "not-a-ref", "any_of": [self.primary]}).encode()
        args = ["joint.py", "--root", str(self.root), "--as", "person:tomas",
                "--decision", "not-a-ref"]
        stdin = io.TextIOWrapper(io.BytesIO(data))
        with (patch.object(sys, "argv", args), patch.object(sys, "stdin", stdin),
              patch.object(sys, "stdout", io.StringIO()), patch.object(joint, "Client") as client):
            self.assertEqual(joint.main(), 2)
            client.assert_not_called()

    def test_malformed_empty_duplicate_nested_and_wrong_scope(self):
        self.sync()
        for groups in ([], [group("none")], [self.primary, self.primary],
                       [group("nested", self.primary)], [group("large", *([self.tests] * 65))],
                       [group("bad", dict(self.tests, role=" tests"))],
                       [group("bad", dict(role="tests", ref=None, kind="waiver"))],
                       [group("bad", dict(self.tests, result="maybe"))]):
            self.assertEqual(self.read(*groups), {"status": "unknown", "groups": [], "qualifying": []})
        duplicate = '{"any_of":[],"decision":"%s","any_of":[%s]}' % (
            self.decision, json.dumps(self.primary))
        for data in ("[" * 2000, " " * 65537, duplicate):
            self.assertEqual(self.read(raw=data)["status"], "unknown")
        self.assertEqual(self.read(self.primary, decision=self.yes["ref"])["groups"], [])


if __name__ == "__main__":
    unittest.main()
