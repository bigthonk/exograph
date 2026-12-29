"""Exercise the kitchen sign-offs with disposable homes and real portable receipts."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "eval/integrity"), str(HERE.parent / "decision-policy")]
import run as kitchen
from evaluate import digest

BINARY = os.environ.get("EXOGRAPH_BINARY", ROOT / "rattle/rust/target/debug/exograph")
PIN = digest({"action": "delivery", "revision": 1})
DAY = "2098-01-01"


class Explanation(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, XDG_CONFIG_HOME=home))
        # Fix the observation day in both our calls and the original drill's sign_offs.
        decision = kitchen.decision

        def dated(text):
            observation, = decision(text)
            return [dict(observation, date="2026-12-02")]

        self.enterContext(patch.object(kitchen, "decision", dated))
        self.root = Path(home) / "root"
        self.root.mkdir()
        (self.root / "exograph.toml").write_text(
            'schema = 2\norganisation = "kitchen"\n[people.alice]\n[people.bob]\n')
        self.policy = json.loads((HERE / "kitchen.json").read_text())
        self.record = dict(action="delivery", rule="all", slots=[])
        for name, role in [("alice", "dispatch"), ("bob", "safety")]:
            self.record["slots"].append(dict(
                reviewer=name, role=role, expires="2099-01-01", proposal=PIN, receipt=None))
        self.first, self.second = self.record["slots"]

    def sign(self, slot, verb="Approve", target="delivery", **dates):
        args = dict(vault="org", note="delivery.md", verbosity="detailed",
                    observations=kitchen.decision(f"{verb} the {target}."))
        args["observations"][0].update(dates)
        if slot is self.first:
            args["title"] = "Delivery"
        else:
            args["expected_checksum"] = self.first["receipt"]["checksum"]
        slot["receipt"] = kitchen.restore.call(
            BINARY, self.root, "note_append", args, slot["reviewer"])

    def sync(self):
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"],
                       capture_output=True, check=True)

    def read(self):
        self.sync()
        return kitchen.restore.call(BINARY, self.root, "read", dict(
            vault="org", note="delivery.md", verbosity="detailed"))

    def explain(self, read=None, expected=PIN, on=DAY, omit=None):
        root = self.root / "missing" if omit == "root" else self.root
        args = [sys.executable, "-I", "-B", HERE / "explain.py", "--root", root,
                "--expected", expected, "--on", on]
        for name, value in [("record", self.record), ("trusted-policy", self.policy),
                            ("read", self.read() if read is None else read)]:
            path = self.root.parent / name
            if name == omit:
                path.unlink(missing_ok=True)
            else:
                path.write_text(json.dumps(value))
            args.extend(["--" + name, path])
        result = subprocess.run(args, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        for item in [report, *report.get("checks", [])]:
            self.assertTrue(item["condition"] and item["next"])
        return report

    def test_lost_log_with_both_required_or_either_sufficient(self):
        self.sign(self.first)
        self.sign(self.second)
        receipt = self.second["receipt"]
        self.assertEqual(self.explain()["reason"], "supported")
        log = kitchen.restore.log_file(self.root, "org", receipt["write_id"])
        saved = log.read_bytes()
        log.unlink()
        report = self.explain()
        self.assertEqual(report["reason"], "missing_second_vote")
        self.assertEqual(report["checks"][1]["reason"], "missing_write")
        self.assertEqual(report["checks"][1]["line"], receipt["written"][0]["line"])
        examples = (HERE / "README.md").read_text().split("```json\n")[1:]
        record, sample = [json.loads(block.split("```")[0]) for block in examples]
        self.assertEqual(record["rule"], self.record["rule"])
        self.assertEqual([slot["proposal"] for slot in record["slots"]], [PIN, PIN])
        self.assertEqual(report, sample)
        self.record["rule"] = "any"
        self.assertEqual(self.explain()["reason"], "valid_alternative")
        log.write_bytes(saved)
        self.record["rule"] = "all"
        self.assertEqual(self.explain()["reason"], "supported")

    def test_kitchen_outcomes_before_and_after_loss(self):
        sources = self.root / "vaults/org/sources"
        sources.mkdir(parents=True)
        (sources / "recipe.md").write_text("# Recipe\nBake until golden.\n")
        # The drill waits for each server but leaves its stdout open.
        class Server(kitchen.restore.mcp.Server):
            def close(self):
                try:
                    return super().close()
                finally:
                    self.proc.stdout.close()

        with patch.object(kitchen.restore.mcp, "Server", Server):
            votes = kitchen.sign_offs(BINARY, self.root)
        bob = votes["delivery"][kitchen.BOB]
        log = kitchen.restore.log_file(self.root, "org", bob["write_id"])
        author = sources.parent / ".exograph/authors" / (bob["author"]["id"] + ".md")
        outcomes = dict(supported="approved", valid_alternative="approved",
                        missing_second_vote="hold", hold="hold", explicit_denial="denied")
        saved = log.read_bytes()
        for loss in ("complete", "log", "both", "author"):
            if loss == "log":
                log.unlink()
            elif loss == "both":
                author.unlink()
            elif loss == "author":
                log.write_bytes(saved)
            self.sync()
            for action, (rule, reviewers) in kitchen.POLICY.items():
                with self.subTest(action=action, loss=loss):
                    read = kitchen.restore.call(BINARY, self.root, "read", dict(
                        vault="org", note=f"{action}.md", verbosity="detailed"))
                    expected, _, _ = kitchen.check.decision_review(
                        self.root, read, action, rule, reviewers, votes[action])
                    proposal = digest({"action": action, "revision": 1})
                    slots = [dict(slot, proposal=proposal, receipt=votes[action][actor])
                             for slot, actor in zip([self.first, self.second], reviewers)]
                    self.record = dict(action=action, rule=rule, slots=slots)
                    report = self.explain(read, proposal)
                    self.assertEqual(outcomes[report["reason"]], expected)
                    if action == "restart" and loss != "complete":
                        self.assertEqual(report["reason"], "missing_second_vote")
                        reason = "missing_write" if loss == "log" else "missing_authorship"
                        self.assertEqual(report["checks"][1]["reason"], reason)

    def test_missing_author_and_receipt_are_distinct(self):
        self.sign(self.first)
        self.assertEqual(self.explain()["checks"][1]["reason"], "missing_receipt")
        self.sign(self.second)
        author = self.second["receipt"]["author"]["id"]
        (self.root / f"vaults/org/.exograph/authors/{author}.md").unlink()
        report = self.explain()
        self.assertEqual(report["reason"], "missing_second_vote")
        self.assertEqual(report["checks"][1]["reason"], "missing_authorship")

    def test_empty_note_is_visible(self):
        org = self.root / "vaults/org"
        org.mkdir(parents=True)
        (org / "delivery.md").write_text("# Delivery\n")
        report = self.explain()
        self.assertEqual(report["reason"], "hold")
        self.assertEqual([item["reason"] for item in report["checks"]], ["missing_receipt"] * 2)

    def test_missing_line_and_malformed_read_are_distinct(self):
        self.sign(self.first)
        self.sign(self.second)
        read = self.read()
        self.second["receipt"]["written"][0]["line_id"] = "abcdef012345"
        report = self.explain(read)
        self.assertEqual(report["reason"], "missing_second_vote")
        self.assertEqual(report["checks"][1]["reason"], "missing_line")
        self.assertNotIn("abcdef012345", json.dumps(report))
        del read["lines"][1]["loc"]["lines"]
        self.assertEqual(self.explain(read)["reason"], "invalid_read")

    def test_wrong_reviewer_and_unreadable_author_record(self):
        self.sign(self.first)
        receipt = self.first["receipt"]
        self.second["receipt"] = receipt
        self.assertEqual(self.explain()["checks"][1]["reason"], "unverified")
        self.record["slots"] = [self.first]
        self.assertEqual(self.explain()["reason"], "supported")
        author = receipt["author"]["id"]
        (self.root / f"vaults/org/.exograph/authors/{author}.md").write_text("incomplete")
        self.assertEqual(self.explain()["checks"][0]["reason"], "invalid_author")

    def test_two_roles_one_owner(self):
        self.sign(self.first)
        self.policy["principals"]["person:alice"]["roles"].append("safety")
        self.second.update(reviewer="person:alice", receipt=self.first["receipt"])
        self.assertEqual(self.explain()["reason"], "shared_owner")
        self.record["rule"] = "any"
        self.assertEqual(self.explain()["reason"], "supported")
        kitchen.restore.log_file(self.root, "org", self.first["receipt"]["write_id"]).unlink()
        report = self.explain()
        self.assertEqual(report["reason"], "hold")
        self.assertEqual([item["reason"] for item in report["checks"]], ["missing_write"] * 2)
        self.assertEqual(report["next"], report["checks"][0]["next"])

    def test_one_explicit_refusal_covers_both_roles_only_when_verified_for_each(self):
        self.sign(self.first, "Deny")
        self.record["rule"] = "any"
        self.policy["principals"]["person:alice"]["roles"].append("safety")
        self.second.update(reviewer="person:alice", receipt=self.first["receipt"])
        report = self.explain()
        self.assertEqual([item["reason"] for item in report["checks"]], ["denial"] * 2)
        self.assertEqual(report["reason"], "explicit_denial")
        self.second["expires"] = DAY
        self.assertEqual(self.explain()["reason"], "hold")
        self.record["rule"] = "all"
        self.assertEqual(self.explain()["reason"], "explicit_denial")
        kitchen.restore.log_file(self.root, "org", self.first["receipt"]["write_id"]).unlink()
        self.assertEqual(self.explain()["reason"], "hold")
        self.record["rule"] = "any"
        self.assertEqual(self.explain()["reason"], "hold")

    def test_missing_arguments_print_only_usage(self):
        result = subprocess.run([sys.executable, "-I", "-B", HERE / "explain.py"],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertTrue(result.stderr.startswith("usage:"))

    def test_conflicting_votes_from_one_person_need_review(self):
        self.sign(self.first)
        self.policy["principals"]["person:alice"]["roles"].append("safety")
        self.second["reviewer"] = "alice"
        self.sign(self.second, "Deny")
        for rule in ("any", "all"):
            self.record["rule"] = rule
            report = self.explain()
            self.assertEqual(report["reason"], "hold")
            self.assertIn("conflicting", report["condition"])

    def test_agent_roles_do_not_establish_direct_votes(self):
        self.sign(self.first)
        self.sign(self.second)
        for slot in self.record["slots"]:
            actor = "agent:" + slot["role"]
            self.policy["principals"][actor] = dict(
                kind="ai", owner="person:alice", roles=[slot["role"]], aliases=[])
            slot["reviewer"] = actor
        report = self.explain()
        self.assertEqual(report["reason"], "shared_owner")
        self.assertEqual([item["reason"] for item in report["checks"]], ["indirect"] * 2)
        self.assertIn("direct votes", report["next"])

    def test_proposal_changed_and_vote_for_another_action(self):
        self.sign(self.first)
        self.sign(self.second, target="restart")
        self.assertEqual(self.explain()["checks"][1]["reason"], "wrong_action")
        changed = self.explain(expected=digest({"action": "delivery", "revision": 2}))
        self.assertEqual(changed["reason"], "hold")
        self.assertEqual(changed["checks"][0]["reason"], "changed_proposal")

    def test_receipt_for_another_shared_note(self):
        self.sign(self.first)
        self.second["receipt"] = kitchen.restore.call(BINARY, self.root, "note_append", dict(
            vault="org", note="restart.md", title="Restart", verbosity="detailed",
            observations=kitchen.decision("Deny the restart.")), "bob")
        report = self.explain()
        self.assertEqual(report["reason"], "missing_second_vote")
        self.assertEqual(report["checks"][1]["reason"], "wrong_note")
        self.assertNotIn("restart", json.dumps(report))

    def test_recheck_the_faulty_input(self):
        self.sign(self.first)
        read = self.read()
        for name, reason in [("record", "invalid_record"), ("trusted-policy", "invalid_policy"),
                             ("read", "invalid_read"), ("root", "invalid_root")]:
            with self.subTest(name=name):
                self.assertEqual(self.explain(read, omit=name)["reason"], reason)
        self.assertEqual(self.explain(read, expected="bad")["reason"], "invalid_digest")
        self.assertEqual(self.explain(read, on="2098-02-31")["reason"], "invalid_date")
        self.assertEqual(self.explain(dict(read, lines=[None]))["reason"], "invalid_read")
        self.policy["vault"] = "person/bob"
        self.assertEqual(self.explain(read)["reason"], "invalid_policy")
        self.policy["vault"] = "org"
        del self.record["rule"]
        self.assertEqual(self.explain(read)["reason"], "invalid_record")
        self.assertEqual(self.explain(dict(read, truncated=True))["reason"], "unavailable")

    def test_expiry_is_exclusive_and_role_is_current(self):
        self.sign(self.first)
        self.sign(self.second)
        self.second["expires"] = DAY
        check = self.explain()["checks"][1]
        self.assertEqual(check["reason"], "expired_authority")
        self.assertIn(DAY, check["condition"])
        self.second["expires"] = "2099-01-01"
        self.policy["principals"]["person:bob"]["roles"].clear()
        self.assertEqual(self.explain()["checks"][1]["reason"], "missing_role")

    def test_expired_vote_cannot_deny(self):
        self.sign(self.first, "Deny", effective_from="2097-01-01", effective_to=DAY)
        report = self.explain()
        self.assertEqual(report["reason"], "hold")
        self.assertEqual(report["checks"][0]["reason"], "outside_dates")

    def test_only_a_verified_negative_rules_out_a_path(self):
        self.sign(self.first, "Deny")
        self.assertEqual(self.explain()["reason"], "explicit_denial")
        self.record["rule"] = "any"
        self.assertEqual(self.explain()["reason"], "hold")
        self.sign(self.second, "Deny")
        self.assertEqual(self.explain()["reason"], "explicit_denial")
        self.second["proposal"] = "a" * 64
        self.assertEqual(self.explain()["reason"], "hold")

    def test_incomplete_or_stale_evidence_never_counts(self):
        self.sign(self.first)
        self.sign(self.second)
        read = self.read()
        for change, reason in [(dict(provenance="inferred"), "unverified"),
                               (dict(superseded_by=[{}]), "unverified"),
                               (dict(valid={"from": "2099-01-01"}), "outside_dates"),
                               (dict(write_id="other"), "unverified")]:
            other = dict(read, lines=[read["lines"][0], dict(read["lines"][1], **change)])
            report = self.explain(other)
            self.assertEqual(report["reason"], "missing_second_vote")
            self.assertEqual(report["checks"][1]["reason"], reason)
        self.second["proposal"] = None
        self.assertEqual(self.explain()["checks"][1]["reason"], "missing_proposal")
        self.second.update(proposal=PIN, expires=None)
        self.assertEqual(self.explain()["checks"][1]["reason"], "unknown_expiry")
        self.second["receipt"]["cut"] = True
        self.assertEqual(self.explain()["checks"][1]["reason"], "unavailable")
        self.record["rule"] = "any"
        self.second["receipt"] = {}
        self.assertEqual(self.explain()["reason"], "valid_alternative")

    def test_restricted_views_disclose_nothing_about_the_record(self):
        self.sign(self.first)
        self.sign(self.second)
        read = self.read()
        missing = self.explain({"error": {"code": "not_found"}})
        self.assertEqual(missing["reason"], "unavailable")
        self.assertNotIn("checks", missing)
        for hidden in [dict(read, truncated=True), dict(read, cut=True),
                       dict(read, loc=dict(read["loc"], vault="person/bob")),
                       dict(read, lines=[])]:
            self.assertEqual(self.explain(hidden), missing)
        read["lines"][1]["author"]["cut"] = True
        self.assertEqual(self.explain(read), missing)
        self.assertNotIn("bob", json.dumps(missing))

    def test_real_private_note_and_absent_note_are_indistinguishable(self):
        self.sign(self.first)
        private = dict(vault="person/bob", note="private.md", verbosity="detailed")
        kitchen.restore.call(BINARY, self.root, "note_append", dict(
            private, title="Private", observations=kitchen.decision("Secret.")), "bob")
        self.sync()
        hidden = kitchen.restore.call(BINARY, self.root, "read", private, missing=True)
        absent = kitchen.restore.call(BINARY, self.root, "read", dict(
            private, vault="org", note="absent.md"), missing=True)
        self.assertEqual(self.explain(hidden), self.explain(absent))
        self.assertEqual(self.explain(hidden)["reason"], "unavailable")

    def test_no_private_receipt_details_or_inferred_refusal(self):
        self.sign(self.first)
        self.sign(self.second, "Deny")
        self.second["receipt"].update(vault="person/hidden", note="secret.md")
        report = self.explain()
        self.assertEqual(report["reason"], "missing_second_vote")
        self.assertEqual(report["checks"][1]["reason"], "unavailable")
        for text in ("secret", "hidden", "bob", "Deny", self.second["receipt"]["write_id"]):
            self.assertNotIn(text, json.dumps(report))

    def test_rebuild_and_read_only(self):
        self.sign(self.first)
        self.sign(self.second)

        def files():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        read = self.read()
        before = files()
        report = self.explain(read)
        self.assertEqual(before, files())
        shutil.rmtree(self.root / "index")
        without_index = files()
        self.assertEqual(self.explain(read), report)
        self.assertEqual(without_index, files())
        self.assertEqual(self.explain(), report)


if __name__ == "__main__":
    unittest.main()
