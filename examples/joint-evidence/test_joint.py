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
                       [group("bad", dict(self.tests, result="maybe"))]):
            self.assertEqual(self.read(*groups), {"status": "unknown", "groups": [], "qualifying": []})
        duplicate = '{"any_of":[],"decision":"%s","any_of":[%s]}' % (
            self.decision, json.dumps(self.primary))
        for data in ("[" * 2000, " " * 65537, duplicate):
            self.assertEqual(self.read(raw=data)["status"], "unknown")
        self.assertEqual(self.read(self.primary, decision=self.yes["ref"])["groups"], [])


if __name__ == "__main__":
    unittest.main()
