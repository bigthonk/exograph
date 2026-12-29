"""Check Cedar's two review policies with isolated homes and fresh stdio readers."""

from datetime import date, timedelta
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
POLICY = HERE.parent / "decision-policy"
sys.path[:0] = [str(POLICY), str(HERE.parent / "joint-evidence")]
import evaluate  # noqa: E402
from test_joint import BINARY, Reader, group  # noqa: E402


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Mapping(Reader):
    def setUp(self):
        super().setUp()
        self.decision = self.line("cedar", "Cedar", "decision", "Staff Cedar through 14:00.")
        self.left = load(POLICY / "policy.json")
        self.right = load(HERE / "staffing.json")
        self.draft = dict(load(POLICY / "cedar.json"), reviewer="person:dee")
        self.schedule = {**self.draft, "reviewer": "lead", "class": "publication"}
        self.mapping = {"decision": self.decision}
        self.bind()

    def bind(self):
        for side, policy, case, issuer in (
                ("left", self.left, self.draft, "Ferries"),
                ("right", self.right, self.schedule, "Staffing")):
            participant = evaluate.directory(policy)[case["reviewer"]]
            role = policy["classes"][case["class"]]["role"]
            words = f"{participant} reviews Cedar {case['class']} as {role}."
            self.mapping[side] = {
                "issuer": issuer, "policy_digest": evaluate.digest(policy),
                "participant": participant, "scope": case["scope"], "class": case["class"],
                "from": "2026-03-20", "to": "2100-01-01",
                "evidence": self.evidence(role, issuer, words, policy["vault"]),
            }
        self.editor = self.mapping["left"]["evidence"]
        self.lead = self.mapping["right"]["evidence"]
        self.sync()

    def check(self, status, *, actor="person:tomas", vaults=(), omit=False, raw=None):
        args = [sys.executable, "-I", "-B", HERE / "mapping.py", "--root", self.root,
                "--binary", BINARY, "--as", actor, "--decision", self.decision]
        for vault in vaults:
            args.extend(["--vault", vault])
        files = {"left-policy": self.left, "right-policy": self.right,
                 "left-case": self.draft, "right-case": self.schedule}
        if not omit:
            files["mapping"] = self.mapping
        for name, value in files.items():
            path = self.root.parent / name
            data = raw if name == "mapping" and raw is not None else json.dumps(value)
            path.write_text(data, encoding="utf-8")
            args.extend(["--" + name, path])
        run = subprocess.run(args, env=self.env, text=True, capture_output=True, timeout=30)
        self.assertEqual(run.stderr, "")
        result = json.loads(run.stdout)
        self.assertEqual(result["status"], status, result)
        self.assertEqual(run.returncode, {"eligible": 0, "ineligible": 1, "unknown": 2}[status])
        if status == "unknown":
            self.assertEqual(result, {"status": "unknown"})
        return result

    def test_cedar_publication_requires_a_person_on_both_sides(self):
        self.draft["reviewer"] = "desk"
        self.bind()
        # Both existing checks pass independently. Neither applies the other human gate.
        for policy, case in ((self.left, self.draft), (self.right, self.schedule)):
            self.assertEqual(evaluate.evaluate(policy, case, None)["status"], "eligible")
        self.assertEqual(self.read(group("pair", self.editor, self.lead))["status"], "qualifies")
        report = self.check("ineligible")
        self.assertTrue(report["human_only"])
        self.assertEqual(report["reason"], "human_required")

    def test_different_titles_cite_both_and_survive_rebuild(self):
        self.assertEqual(self.mapping, load(HERE / "mapping.json"))
        report = self.check("eligible")
        self.assertEqual(report["decision"], self.decision)
        for side, policy in (("left", self.left), ("right", self.right)):
            row = report[side]
            for key, value in self.mapping[side].items():
                if key != "evidence":
                    self.assertEqual(row[key], value)
            self.assertEqual(row["version"], policy["version"])
            self.assertEqual(row["vault"], policy["vault"])
            for key, value in self.mapping[side]["evidence"].items():
                self.assertEqual(row["evidence"][key], value)
            self.assertEqual(row["evidence"]["source"]["checksum"], row["evidence"]["source_id"])
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(self.check("eligible"), report)

    def test_same_title_confers_no_authority(self):
        self.right["classes"]["publication"]["role"] = "editor"
        self.bind()
        self.check("unknown", omit=True)
        self.assertEqual(self.check("ineligible")["reason"], "missing_role")
        self.right["principals"]["person:maya"]["roles"] = ["editor"]
        self.bind()
        self.check("unknown", omit=True)
        self.check("eligible")

    def test_visible_withdrawal(self):
        self.check("eligible")
        self.line("withdraw", "Withdrawal", "supersedes",
                  f"Withdraw the mapping [[Staffing report#^{self.lead['ref'][-12:]}]]")
        self.sync()
        report = self.check("ineligible")
        self.assertEqual(report["right"]["evidence"]["reason"], "superseded")

    def test_one_agent_or_owner_cannot_review_twice(self):
        self.right["classes"]["publication"]["human_only"] = False
        self.draft["reviewer"] = "desk"
        self.schedule["reviewer"] = "other"
        for actor in ("agent:reader", "agent:second"):
            self.right["principals"][actor] = dict(kind="ai", owner="person:dee",
                                                  aliases=["other"], roles=["duty lead"])
            self.bind()
            self.assertEqual(self.check("ineligible")["reason"], "shared_owner")
            del self.right["principals"][actor]

    def test_agents_need_both_permissions_and_consistent_owners(self):
        self.right["classes"]["publication"]["human_only"] = False
        self.right["principals"]["agent:second"] = dict(
            kind="ai", owner="person:maya", aliases=[], roles=["duty lead"])
        self.schedule["reviewer"] = "agent:second"
        self.draft["reviewer"] = "desk"
        self.bind()
        self.assertFalse(self.check("eligible")["human_only"])
        self.right["principals"]["agent:reed"]["owner"] = "person:maya"
        self.bind()
        self.check("unknown")
        self.right["principals"]["agent:reed"]["owner"] = "person:ana"
        self.draft["reviewer"] = "person:dee"
        self.draft["class"] = "publication"
        self.bind()
        self.assertEqual(self.check("ineligible")["reason"], "human_required")

    def test_independence_includes_other_roster_and_aliases(self):
        self.schedule["participants"] = self.schedule["participants"] + ["helper"]
        self.right["principals"]["agent:second"] = dict(
            kind="ai", owner="person:dee", aliases=["helper"], roles=[])
        self.bind()
        self.assertEqual(self.check("ineligible")["reason"], "participant")
        self.right["principals"]["agent:second"]["owner"] = None
        self.check("unknown")

    def test_interval_and_negative_evidence(self):
        start = date.today()
        tomorrow = start + timedelta(days=1)
        self.mapping["left"]["from"] = tomorrow.isoformat()
        self.assertEqual(self.check("ineligible")["reason"], "not_yet_valid")
        self.mapping["left"]["from"] = start.isoformat()
        self.mapping["left"]["to"] = tomorrow.isoformat()
        self.check("eligible")
        self.mapping["left"]["to"] = start.isoformat()
        self.check("unknown")
        self.mapping["left"]["from"] = (start - timedelta(days=1)).isoformat()
        self.assertEqual(self.check("ineligible")["reason"], "expired")
        self.bind()
        self.lead["result"] = "unmet"
        self.assertEqual(self.check("ineligible")["reason"], "unmet")

    def test_scope_and_pins(self):
        for field in ("issuer", "participant", "scope", "class", "policy_digest"):
            self.bind()
            self.mapping["right"][field] = self.mapping["left"][field] if field == "issuer" else "x"
            self.check("unknown")
        self.bind()
        self.mapping["decision"] = self.editor["ref"]
        self.check("unknown")
        self.mapping["decision"] = self.decision
        self.lead["role"] = "editor"
        self.check("unknown")
        self.lead["role"] = "duty lead"
        self.right["classes"]["publication"]["human_only"] = False
        self.check("unknown")

    def test_private_missing_and_out_of_scope_are_indistinguishable(self):
        self.right["vault"] = self.schedule["vault"] = "person/maya"
        self.bind()
        extra = ("person/maya",)
        self.check("eligible", actor="person:maya", vaults=extra)
        self.check("unknown", actor="person:maya")
        self.check("unknown", vaults=extra)
        self.editor["result"] = "unmet"
        self.check("unknown", vaults=extra)
        self.editor["result"] = "met"
        self.lead["result"] = "unmet"
        self.check("unknown", vaults=extra)
        self.check("ineligible", actor="person:maya", vaults=extra)
        (self.root / "vaults/person/maya/staffing-report.md").unlink()
        self.sync()
        self.check("unknown", actor="person:maya", vaults=extra)

    def test_incomplete_ambiguous_and_shared_inputs(self):
        self.check("unknown", raw='{"left":null,' + json.dumps(self.mapping)[1:])
        self.draft["complete"] = False
        self.check("unknown")
        self.draft["complete"] = True
        self.draft["corrections"] = {"m8": dict(corrects="sources/radio.md@m6", text="Wrong day.")}
        self.check("unknown")
        self.draft["corrections"] = {}
        self.lead["origin"] = self.editor["origin"]
        self.assertEqual(self.check("ineligible")["reason"], "shared_origin")
        self.lead["source_id"] = "sha256:" + "0" * 64
        self.check("unknown")
        self.mapping["right"]["evidence"] = dict(role="duty lead", ref=None)
        self.check("unknown")


if __name__ == "__main__":
    unittest.main()
