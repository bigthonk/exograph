"""Offline upgrade question and safety checks, all in temporary homes."""

import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval/launch_upgrade"))
import clients  # noqa: E402

SECRET = "private-canary"
LOGS = Path("vaults/org/.exograph/writes/2026-12")
SESSION = "123456abcdef"
STAMP = " #stated (by:alice@8f5c015b 2026-12-11) src:[[Meeting]] @m2 (2026-12-10)"


def pointer(title, line):
    identifier = hashlib.sha256(line[2:].strip().encode()).hexdigest()[:12]
    return f"[[{title}#^{identifier}]]"


def trees(*roots):
    return {p: (p.lstat().st_mtime_ns, p.read_bytes() if not p.is_symlink() and p.is_file() else None)
            for root in roots for p in [root, *root.rglob("*")]}


def write(root, number, before, after, note=SECRET + ".md"):
    folder = root / LOGS
    folder.mkdir(parents=True, exist_ok=True)
    entry = dict(v=1, vault="org", id=f"{SESSION}.{number}", session=SESSION,
                 author="fedcba98", time=f"2026-12-11T00:00:{number:02}Z",
                 note=note, before="sha256:" + before * 64 if before else None,
                 after="sha256:" + after * 64, lines=[SECRET], credential=SECRET)
    path = folder / (SESSION + ".jsonl")
    with path.open("a") as log:
        print(json.dumps(entry), file=log)
    return path


def launcher(root):
    return {"command": "exograph", "args": ["serve", "--root", str(root)],
            "env": {"TOKEN": SECRET}}


class Inventory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix=SECRET)
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.main = self.home / "current"
        self.main.mkdir()
        self.log = write(self.main, 1, None, "a")
        (self.main / "vaults/org" / (SECRET + ".md")).write_text(SECRET)

    def export(self, name, doc):
        path = self.home / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(doc))
        return path

    def run_cli(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-IB", HERE / "inventory.py", *args], capture_output=True,
            text=True, cwd=self.home, env={"HOME": str(self.home)}, timeout=8)
        self.assertEqual(result.returncode, code, result.stderr)
        output = result.stdout
        if "--snapshot" in args:
            for digit in "abcde":
                self.assertNotIn(digit * 64, output)
            # An opaque capture ID or fingerprint can contain a short hex
            # canary by chance. Still reject raw IDs, paths and checksums.
            output = re.sub(r'"(?:[a-f0-9]{32}|[a-f0-9]{64})"', '""', output)
        for secret in (SECRET, SESSION, "fedcba98", "sha256:", "Traceback"):
            self.assertNotIn(secret, output + result.stderr)
        if code == 2:
            self.assertFalse(result.stdout)
            return
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def inventory(self, roots, exports=(), **kwargs):
        return self.run_cli("--vault", "org",
                            *(arg for root in roots for arg in ("--root", root)),
                            *(arg for path in exports for arg in ("--client", path)), **kwargs)

    def snapshot(self, name, roots, exports=(), code=0, notes=False):
        data = self.run_cli("--snapshot", "--vault", "org",
                            *(["--with-notes"] if notes else []),
                            *(arg for root in roots for arg in ("--root", root)),
                            *(arg for path in exports for arg in ("--client", path)), code=code)
        return self.export(name, data)

    def changes(self, before, after, code=0, vault="org"):
        return self.run_cli("--compare", before, after, "--vault", vault,
                            "--old", "1", "--current", "2", code=code)

    def preview(self, after, old, current, attempt, code=0):
        unchanged = trees(old.resolve(), current.resolve())
        result = self.run_cli("--preview", after, "--vault", "org", "--old", "1",
                              "--current", "2", "--root", old, "--root", current,
                              "--attempt", str(attempt), "--plan", self.home / "plan", code=code)
        self.assertEqual(trees(old.resolve(), current.resolve()), unchanged)
        if code != 2:
            self.assertIs(result["plan"], result["state"] == "missing")
        return result

    def recovery_pair(self):
        old = self.home / "old"
        for root in (old, self.main):
            (root / LOGS).mkdir(parents=True, exist_ok=True)
            authors = root / "vaults/org/.exograph/authors"
            authors.mkdir()
            (authors / "8f5c015b.md").write_text(
                "---\ntype: author\nid: 8f5c015b\nkind: human\nactor: person:alice\n"
                "chain: person:alice\nidentity_trust: local\ncreated: 2026-12-11\n---\n")
        alias = self.home / "alias"
        alias.symlink_to(old)
        self.log.unlink()
        return old, self.main, alias

    def append(self, root, n, note, line, interrupted=False, author="8f5c015b"):
        path = root / "vaults/org" / note
        before = path.read_bytes() if path.exists() else b""
        lines = [line] if isinstance(line, str) else line
        after = before + ("\n".join(lines) + "\n").encode()
        entry = dict(v=1, vault="org", id=f"{SESSION}.{n}", session=SESSION,
                     author=author, time=f"2026-12-11T00:00:{n:02}Z",
                     note=note, lines=lines, served={"notes": [SECRET + "-unrelated"]},
                     before="sha256:" + hashlib.sha256(before).hexdigest() if before else None,
                     after="sha256:" + hashlib.sha256(after).hexdigest())
        with (root / LOGS / (SESSION + ".jsonl")).open("a") as log:
            print(json.dumps(entry), file=log)
        if not interrupted:
            path.write_bytes(after)

    def test_preview_stranded_write(self):
        """Can the upgrade recover an observation once, without reviving a correction?"""
        old, current, alias = roots = self.recovery_pair()
        before = self.snapshot("before", roots)
        stamp = STAMP
        line = "- [decision] " + SECRET + stamp
        self.append(old, 1, "port.md", line)
        self.append(old, 2, "port.md", "- [fact] interrupted" + stamp, interrupted=True)
        for root in (old, current):
            self.append(root, 3, "copy.md", "- [fact] copied" + stamp)
        self.append(old, 4, "other.md", "- [fact] same" + stamp)
        self.append(current, 5, "other.md", "- [fact] same" + stamp.replace("@m2", "@m3"))
        decided = "- [decision] Monday" + stamp
        self.append(old, 6, "date.md", decided)
        self.append(current, 7, "review.md", "- [supersedes] Tuesday " + pointer("Date", decided) + stamp)

        unchanged = trees(old, current)
        after = self.snapshot("after", roots, notes=True)
        self.assertEqual(self.changes(before, after)["old"]["new_only"], [1, 2, 4, 5])
        plan = self.home / "plan"
        for attempt, state in enumerate(("missing", "interrupted", "present",
                                         "different_attribution", "contradicted"), 1):
            with self.subTest(attempt=attempt):
                result = self.preview(after, alias, current, attempt)
                expected = dict(state=state, plan=attempt == 1)
                if attempt != 2:
                    match = {3: "present", 4: "different_attribution"}.get(attempt, "absent")
                    review = ["destination_supersedes"] if attempt == 5 else []
                    expected["items"] = [dict(representation=match, review=review)]
                self.assertEqual(result, expected)
                if attempt == 1:
                    self.assertEqual(plan.stat().st_mode & 0o777, 0o600)
                    data = json.loads(plan.read_text())
                    self.assertEqual(data["source"]["lines"], [line])
                    self.assertEqual(data["source"]["id"], SESSION + ".1")
                    self.assertEqual(data["destination"]["note"], "port.md")
                    self.assertIsNone(data["destination"]["checksum"])
                    self.assertNotIn("unrelated", plan.read_text())
                    plan.unlink()
                self.assertFalse(plan.exists())
        self.assertEqual(trees(old, current), unchanged)

    def test_preview_divergent_approval_and_withdrawal(self):
        old, current, alias = roots = self.recovery_pair()
        original = "- [decision] Hold" + STAMP
        revised = "- [supersedes] Trial " + pointer("policy", original) + STAMP
        for root in (old, current):
            self.append(root, 1, "policy.md", original)
            self.append(root, 2, "trial.md", revised)
        before = self.snapshot("before", roots)
        approval = "- [supersedes] Approve " + pointer("trial", revised) + STAMP
        self.append(old, 3, "approval.md", approval)
        report = "- [fact] " + SECRET + STAMP
        self.append(old, 4, "report.md", report)
        self.append(old, 5, "report.md", "- [fact] interrupted" + STAMP, interrupted=True)
        self.append(current, 6, "copy.md", report)
        withdrawal = "- [superseded] Withdraw " + pointer("policy", original) + STAMP
        self.append(current, 7, "review.md", withdrawal)
        unchanged = trees(old, current)
        after = self.snapshot("after", roots, notes=True)
        self.assertEqual(self.changes(before, after)["old"]["new_only"], [3, 4, 5])
        self.assertEqual(self.preview(after, alias, current, 3), dict(
            state="contradicted", plan=False,
            items=[dict(representation="absent", review=["destination_supersedes"])]))
        self.assertEqual(self.preview(after, alias, current, 4), dict(
            state="present", plan=False, items=[dict(representation="present", review=[])]))
        self.assertEqual(self.preview(after, alias, current, 5),
                         dict(state="interrupted", plan=False))
        self.assertFalse((self.home / "plan").exists())
        self.assertEqual(trees(old, current), unchanged)

    def test_preview_reports_each_line_even_after_a_reversal(self):
        old, current, alias = roots = self.recovery_pair()
        decision = "- [decision] Launch" + STAMP
        report = "- [fact] Completed" + STAMP
        absent = "- [fact] Pending" + STAMP
        self.append(old, 1, "launch.md", [decision, report, absent])
        self.append(current, 2, "launch.md", [report, decision])
        withdrawal = "- [supersedes] Withdraw " + pointer("launch", decision) + STAMP
        self.append(current, 3, "stop.md", withdrawal)
        later = "- [supersedes] Wait " + pointer("stop", withdrawal) + STAMP
        self.append(current, 4, "later.md", later)
        after = self.snapshot("after", roots, notes=True)
        self.assertEqual(self.preview(after, alias, current, 1), dict(
            state="contradicted", plan=False, items=[
                dict(representation="present", review=["destination_supersedes"]),
                dict(representation="present", review=[]),
                dict(representation="absent", review=[])]))
        self.assertFalse((self.home / "plan").exists())

    def test_preview_refuses_ambiguous_ids_and_missing_lineage(self):
        old, current, alias = roots = self.recovery_pair()
        decision = "- [decision] Sail" + STAMP
        self.append(old, 1, "port.md", decision)
        proposal = "- [endorsed] Approved " + pointer("port", decision) + STAMP
        self.append(old, 2, "approval.md", proposal)

        def refused(attempt, reason):
            after = self.snapshot("after", roots, notes=True)
            result = self.preview(after, alias, current, attempt, code=1)
            self.assertEqual(result["state"], "unknown")
            self.assertIn(reason, result["items"][0]["review"])
            self.assertFalse(result["plan"] or (self.home / "plan").exists())

        refused(2, "incomplete_lineage")
        copy = current / "vaults/org/port.md"
        copy.write_text(decision + "\n")
        after = self.snapshot("after", roots, notes=True)
        self.assertEqual(self.preview(after, alias, current, 2), dict(
            state="possible_conflict", plan=False, items=[dict(representation="absent", review=[])]))
        self.append(old, 3, "mixed.md", proposal.replace("Approved", "Approved [[bad#^123]]"))
        refused(3, "incomplete_lineage")
        copy.write_text(decision + "\n" + decision + "\n")
        refused(1, "duplicate_line_id")
        refused(2, "duplicate_line_id")
        copy.write_text(decision + "\n")
        (current / "vaults/org/again.md").write_text(decision + "\n")
        refused(1, "duplicate_line_id")
        copy.unlink()
        self.append(current, 1, "unrelated.md", "- [fact] Other" + STAMP)
        refused(1, "duplicate_write_id")
        self.append(old, 4, "lost.md", "- [supersedes] Missing [[gone#^abcdef012345]]" + STAMP)
        refused(4, "incomplete_lineage")

    def test_preview_missing_cross_note_reversal_is_not_a_negative_result(self):
        old, current, alias = roots = self.recovery_pair()
        decision = "- [decision] Sail" + STAMP
        self.append(old, 1, "port.md", decision)
        withdrawal = "- [supersedes] Withdraw " + pointer("port", decision) + STAMP
        self.append(current, 2, "stop.md", withdrawal)
        (current / "vaults/org/stop.md").unlink()
        after = self.snapshot("after", roots, notes=True)
        result = self.preview(after, alias, current, 1, code=1)
        self.assertEqual(result, dict(state="unknown", plan=False, items=[
            dict(representation="absent", review=["incomplete_lineage"])]))
        self.assertFalse((self.home / "plan").exists())

    def test_preview_refuses_duplicates_elsewhere_in_the_selected_pair(self):
        old, current, alias = roots = self.recovery_pair()
        self.append(old, 1, "port.md", "- [decision] Sail" + STAMP)
        self.append(old, 2, "other.md", "- [fact] Trial" + STAMP)
        report = "- [fact] Report" + STAMP
        self.append(current, 3, "report.md", report)
        copy = current / "vaults/org/copy.md"
        copy.write_text(report + "\n")
        for reason in ("duplicate_line_id", "duplicate_write_id"):
            if reason == "duplicate_write_id":
                copy.unlink()
                self.append(current, 2, "different.md", "- [fact] Cancel" + STAMP)
            after = self.snapshot("after", roots, notes=True)
            self.assertEqual(self.preview(after, alias, current, 1, code=1), dict(
                state="unknown", plan=False, items=[dict(representation="absent", review=[reason])]))
            self.assertFalse((self.home / "plan").exists())

    def test_preview_ignores_checkboxes_and_supports_relation_only_history(self):
        old, current, alias = roots = self.recovery_pair()
        self.append(old, 1, "port.md", "- [fact] Ferry" + STAMP)
        self.append(current, 2, "links.md", "- depends_on [[Port]]")
        tasks = current / "vaults/org/tasks.md"
        tasks.write_text("".join(f"- [{mark}] Ferry\n" * 2 for mark in (" ", "x", "X", "-"))
                         + "- [fact] \n- [supersedes] \n- [fact]  \t\n" * 2)
        after = self.snapshot("after", roots, notes=True)
        self.assertEqual(self.preview(after, alias, current, 1), dict(
            state="missing", plan=True, items=[dict(representation="absent", review=[])]))
        (self.home / "plan").unlink()

        # Server logs include the relation itself. An empty or missing
        # payload could have been a correction whose evidence was lost.
        log = current / LOGS / (SESSION + ".jsonl")
        entry = json.loads(log.read_text())
        self.assertEqual(entry.pop("lines"), ["- depends_on [[Port]]"])
        for record in (entry, dict(entry, lines=[])):
            log.write_text(json.dumps(record) + "\n")
            after = self.snapshot("after", roots, notes=True)
            result = self.preview(after, alias, current, 1, code=1)
            self.assertEqual(result, dict(state="unknown", plan=False, items=[
                dict(representation="absent", review=["incomplete_lineage"])]))
            self.assertFalse((self.home / "plan").exists())

    def test_preview_marks_copies_for_review_when_a_target_is_unknown(self):
        old, current, alias = roots = self.recovery_pair()
        decision = "- [decision] Sail" + STAMP
        report = "- [fact] Report" + STAMP
        self.append(old, 1, "port.md", [decision, report])
        self.append(current, 2, "copy.md", [decision, report.replace("@m2", "@m3")])
        for target in ("[[gone#^123456abcdef]]", pointer("", decision)):
            (current / "vaults/org/review.md").write_text(
                "- [supersedes] Withdraw " + target + STAMP + "\n")
            after = self.snapshot("after", roots, notes=True)
            self.assertEqual(self.preview(after, alias, current, 1, code=1), dict(
                state="unknown", plan=False, items=[
                    dict(representation="present", review=["incomplete_lineage"]),
                    dict(representation="different_attribution", review=["incomplete_lineage"])]))
        self.assertFalse((self.home / "plan").exists())

    def test_preview_withdrawn_endorsement_and_unlinked_correction(self):
        old, current, alias = roots = self.recovery_pair()
        decision = "- [decision] Sail" + STAMP
        self.append(old, 1, "port.md", decision)
        approval = "- [endorsed] Checked " + pointer("port", decision) + STAMP
        self.append(current, 2, "approval.md", approval)
        withdrawal = "- [supersedes] Withdraw " + pointer("approval", approval) + STAMP
        review = current / "vaults/org/review.md"
        review.write_text(withdrawal + "\n")
        after = self.snapshot("after", roots, notes=True)
        result = self.preview(after, alias, current, 1)
        self.assertEqual(result["state"], "contradicted")
        self.assertEqual(result["items"][0]["review"], ["destination_supersedes"])
        for link in ("[[port#^broken]]", "[[gone#^123456abcdef]]", "src:" + pointer("port", decision)):
            review.write_text("- [supersedes] Withdraw " + link + STAMP + "\n")
            after = self.snapshot("after", roots, notes=True)
            result = self.preview(after, alias, current, 1, code=1)
            self.assertEqual(result["state"], "unknown")
            self.assertEqual(result["items"][0]["review"], ["incomplete_lineage"])
        self.assertFalse((self.home / "plan").exists())

    def test_preview_checks_reversals_of_source_only_approvals(self):
        old, current, alias = roots = self.recovery_pair()
        decision = "- [decision] Sail" + STAMP
        approval = "- [endorsed] Checked " + pointer("port", decision) + STAMP
        self.append(old, 1, "port.md", decision)
        self.append(old, 2, "approval.md", approval)
        withdrawal = "- [supersedes] Withdraw " + pointer("approval", approval) + STAMP
        self.append(current, 3, "stop.md", withdrawal)
        after = self.snapshot("after", roots, notes=True)
        result = self.preview(after, alias, current, 1)
        self.assertEqual(result["state"], "contradicted")
        self.assertEqual(result["items"][0]["review"], ["destination_supersedes"])
        self.assertFalse((self.home / "plan").exists())

    def test_preview_compares_reviews_of_reattributed_copies(self):
        old, current, alias = roots = self.recovery_pair()
        decision = "- [decision] Sail" + STAMP
        copy = decision.replace("@m2", "@m3")
        self.append(old, 1, "port.md", decision)
        self.append(current, 2, "report.md", copy)
        self.append(current, 3, "review.md", "- [contradiction] Dispute " +
                    pointer("report", copy) + STAMP)
        self.append(old, 4, "update.md", "- [supersedes] Cancel " + pointer("port", decision) + STAMP)
        after = self.snapshot("after", roots, notes=True)
        self.assertEqual(self.preview(after, alias, current, 1), dict(
            state="contradicted", plan=False, items=[dict(
                representation="different_attribution",
                review=["destination_contradiction", "source_supersedes"])]))
        self.assertFalse((self.home / "plan").exists())

    def test_preview_legacy_author_and_citation_dates(self):
        old, current, alias = roots = self.recovery_pair()
        # The v1 record and independently published ID from contract 5.1.
        record = old / "vaults/org/.exograph/authors/015ee0e9.md"
        record.write_text("---\ntype: author\nid: 015ee0e9\nkind: ai\nprincipal: alex\n"
                          "agent: claude-code\nmodel: anthropic/claude-fable-5-2\n"
                          "model_trust: client-reported\nharness: claude-code 2.1.332\n"
                          "harness_trust: client-reported\ncreated: 2026-11-30\n---\n")
        stamp = STAMP.replace("alice@8f5c015b", "claude-code@015ee0e9")
        for n, at in enumerate(("2026", "2026-11", "2026-11-30", "2026-13"), 1):
            line = "- [fact] ferry" + stamp.replace("m2", at)
            self.append(old, n, f"trip{n}.md", line, author="015ee0e9")
            after = self.snapshot("after", roots, notes=True)
            if n == 4:
                self.assertEqual(self.preview(after, alias, current, n, code=1),
                                 dict(state="incomplete_provenance", plan=False))
            else:
                self.assertEqual(self.preview(after, alias, current, n), dict(
                    state="missing", plan=True, items=[dict(representation="absent", review=[])]))
                plan = self.home / "plan"
                self.assertEqual(json.loads(plan.read_text())["source"]["lines"], [line])
                plan.unlink()
        record.write_text(record.read_text().replace("alex", "bob"))
        after = self.snapshot("broken", roots, notes=True)
        self.assertEqual(self.preview(after, old, current, 1, code=1)["state"],
                         "incomplete_provenance")

    def test_preview_blocks_drift_and_incomplete_inputs(self):
        old, current, alias = roots = self.recovery_pair()
        self.append(old, 1, "fact.md", "- [fact] ferry" + STAMP)
        plain = self.snapshot("ordinary", roots)
        self.preview(plain, old, current, 1, code=2)
        after = self.snapshot("after", roots, notes=True)
        self.preview(after, old, current, 2, code=2)
        self.preview(after, old, alias, 1, code=1)
        note = current / "vaults/org/free.md"
        note.write_text(SECRET)
        self.assertEqual(self.preview(after, old, current, 1, code=1), dict(state="drift", plan=False))
        note.unlink()
        self.append(current, 2, "fact.md", "- [decision] Sunday" + STAMP)
        self.assertEqual(self.preview(after, old, current, 1, code=1), dict(state="drift", plan=False))
        updated = self.snapshot("updated", roots, notes=True)
        self.assertEqual(self.preview(updated, old, current, 1), dict(
            state="possible_conflict", plan=False, items=[dict(representation="absent", review=[])]))
        (current / "vaults/org/fact.md").unlink()
        missing = self.snapshot("missing", roots, notes=True)
        self.assertEqual(self.preview(missing, old, current, 1, code=1)["state"], "unknown")
        shutil.rmtree(current / LOGS.parents[0])
        self.assertEqual(self.preview(after, old, current, 1, code=1)["state"], "unknown")
        self.assertFalse((self.home / "plan").exists())

    def test_preview_checks_copies_and_corrections_across_notes(self):
        old, current, alias = roots = self.recovery_pair()
        line = "- [fact] pier code://example.test/org/repo/a.rs@" + "a" * 40
        line += " #inferred (by:alice@8f5c015b 2026-12-11)"
        self.append(old, 1, "port.md", line)
        self.append(old, 2, "port.md", "- [fact] unrelated" + STAMP)
        other = current / "vaults/org/.other.md"
        other.write_text(f"---\n{line}\n---\n~~~\n{line}\n~~~\n")
        after = self.snapshot("after", roots, notes=True)
        self.assertEqual(self.preview(after, alias, current, 1), dict(
            state="missing", plan=True, items=[dict(representation="absent", review=[])]))
        plan = self.home / "plan"
        self.assertEqual(json.loads(plan.read_text())["source"]["lines"], [line])
        plan.unlink()
        other.write_text(line + "\n")
        after = self.snapshot("after", roots, notes=True)
        self.assertEqual(self.preview(after, alias, current, 1), dict(
            state="present", plan=False, items=[dict(representation="present", review=[])]))
        link = pointer("Port", line).replace("]]", " |later]]")
        other.write_text(f"{line}\n- [contradiction] See {link}\n")
        after = self.snapshot("after", roots, notes=True)
        self.assertEqual(self.preview(after, alias, current, 1), dict(
            state="contradicted", plan=False, items=[
                dict(representation="present", review=["destination_contradiction"])]))
        self.assertFalse(plan.exists())

    def test_preview_requires_durable_lines_and_attribution(self):
        old, current, alias = roots = self.recovery_pair()
        for n, suffix in enumerate(("", " #stated (by:alice@8f5c015b 2026-12-11)",
                                    STAMP.replace("alice", "bob"), STAMP.replace("Meeting", ""),
                                    STAMP.replace("#stated", "#hunch #stated")), 1):
            self.append(old, n, "fact.md", "- [fact] ferry" + suffix)
        self.append(old, 6, "fact.md", "- [fact] ferry" + STAMP)
        self.append(old, 7, "gone.md", "- [fact] absent" + STAMP, interrupted=True)
        self.append(old, 8, "example.md", "- [fact] in code" + STAMP)
        (old / "vaults/org/example.md").write_text("~~~\n- [fact] in code" + STAMP + "\n~~~")
        after = self.snapshot("after", roots, notes=True)
        for n in range(1, 6):
            self.assertEqual(self.preview(after, alias, current, n, code=1)["state"],
                             "incomplete_provenance")
        for n in (7, 8):
            self.assertEqual(self.preview(after, alias, current, n, code=1)["state"], "unknown")
        author = old / "vaults/org/.exograph/authors/8f5c015b.md"
        author.write_text(author.read_text().replace("human", "ai"))
        after = self.snapshot("broken", roots, notes=True)
        self.assertEqual(self.preview(after, old, current, 6, code=1)["state"],
                         "incomplete_provenance")
        self.assertFalse((self.home / "plan").exists())

    def test_preview_never_splits_an_append_or_guesses_retry_credit(self):
        old, current, alias = roots = self.recovery_pair()
        lines = ["- [fact] tide" + STAMP, "- [fact] time" + STAMP]
        self.append(old, 1, "pair.md", lines)
        self.append(current, 4, "pair.md", lines[0])
        partial = self.snapshot("partial", roots, notes=True)
        expected = dict(state="partial", plan=False, items=[
            dict(representation="present", review=[]), dict(representation="absent", review=[])])
        self.assertEqual(self.preview(partial, alias, current, 1), expected)
        retry = "- [fact] Retry only" + STAMP
        self.append(old, 2, "retry.md", retry, interrupted=True)
        self.append(old, 3, "retry.md", retry)
        after = self.snapshot("retry", roots, notes=True)
        self.assertEqual(self.preview(after, alias, current, 1), expected)
        for attempt in (2, 3):
            self.assertEqual(self.preview(after, old, current, attempt, code=1)["state"], "unknown")
        self.append(old, 5, "duplicate.md", lines[1])
        after = self.snapshot("after", roots, notes=True)
        for attempt in (1, 2, 3):
            self.assertEqual(self.preview(after, old, current, attempt, code=1)["state"], "unknown")
        self.assertFalse((self.home / "plan").exists())

    def test_preview_respects_vault_and_output_boundaries(self):
        old, current, alias = roots = self.recovery_pair()
        self.append(old, 1, "fact.md", "- [fact] ferry" + STAMP)
        outside = old / "vaults/person/alice"
        outside.mkdir(parents=True)
        os.mkfifo(outside / "ignored.md")
        after = self.snapshot("after", roots, notes=True)
        plan = self.home / "plan"
        plan.write_text(SECRET)
        self.preview(after, old, current, 1, code=2)
        self.assertEqual(plan.read_text(), SECRET)
        plan.unlink()
        self.run_cli("--preview", after, "--vault", "org", "--old", "1",
                     "--current", "2", "--root", old, "--root", current,
                     "--attempt", "1", "--plan", alias / "plan", code=2)
        self.assertFalse((old / "plan").exists())
        sources = current / "vaults/org/sources"
        sources.symlink_to(outside)
        self.snapshot("linked-sources", roots, notes=True, code=1)
        sources.unlink()
        link = current / "vaults/org/bad.md"
        link.symlink_to(outside / "ignored.md")
        self.snapshot("unsafe", roots, notes=True, code=1)
        self.assertEqual(self.preview(after, old, current, 1, code=1)["state"], "unknown")
        link.unlink()
        os.link(old / "vaults/org/fact.md", link)
        self.assertEqual(self.preview(after, old, current, 1, code=1)["state"], "unknown")
        self.assertFalse(plan.exists())

    def test_stranded_after_switch(self):
        """Can an unchanged registration check miss a write stranded after upgrade?"""
        old = self.home / "old"
        shutil.copytree(self.main, old)
        alias = self.home / "alias"
        alias.symlink_to(old)
        cursor = self.export(".cursor/mcp.json", {"mcpServers": {"exograph": launcher(alias)}})
        claude = self.export(".claude.json", {"mcpServers": {"exograph": launcher(self.main)}})
        exports = [claude, cursor]
        settings = clients.registrations(self.home)
        write(old, 2, "a", "b")  # Already exclusive.
        before = self.snapshot("before", [self.main, alias], exports)
        write(self.main, 2, "a", "c")  # Same ID and second, different outcome.
        write(old, 2, "a", "d")
        write(old, 2, "a", "d")  # Duplicate.
        for root in (old, self.main):
            write(root, 3, None, "e")  # New but shared.
        self.assertEqual(clients.changed_clients(settings, clients.registrations(self.home)), [])

        def trees():
            return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                    for root in (old, self.main) for p in [root, *root.rglob("*")]}

        unchanged = trees()
        after = self.snapshot("after", [old, self.main, alias], exports)
        report = self.changes(before, after)
        self.assertEqual(report["relation"], "distinct")
        self.assertEqual(report["old"]["roots"], [1, 3])
        self.assertEqual(report["old"]["clients"], [2])
        self.assertEqual(report["current"]["clients"], [1])
        self.assertEqual(report["old"]["new_only"], [3])
        self.assertEqual(report["current"]["new_only"], [2])
        self.assertEqual(report["old"]["missing_from_peer"], [])
        self.assertEqual(trees(), unchanged)

    def test_attempt_order_is_independent_of_directory_listing(self):
        earlier = self.log.parent.with_name("2026-11")
        earlier.mkdir()
        for folder, session in ((earlier, "cccccccccccc"), (self.log.parent, "aaaaaaaaaaaa")):
            (folder / (session + ".jsonl")).write_text(self.log.read_text().replace(SESSION, session))
        module = runpy.run_path(str(HERE / "inventory.py"))
        listing = os.listdir
        with patch("os.listdir", lambda fd: sorted(listing(fd), reverse=True)):
            with module["directory"](self.main) as root:
                attempts = module["history"](root, "org")
        self.assertEqual([w.id for w in attempts],
                         ["cccccccccccc.1", SESSION + ".1", "aaaaaaaaaaaa.1"])

    def test_alias_change_and_retargeted_export(self):
        alias = self.home / "alias"
        alias.symlink_to(self.main)
        entry = self.export("client.json", launcher(alias))
        before = self.snapshot("before", [alias], [entry])
        after = self.snapshot("after", [alias, self.main], [entry])
        same = self.changes(before, after)
        self.assertEqual(same["relation"], "alias")
        self.assertEqual(same["old"], same["current"])
        self.assertEqual(same["old"]["new_only"], [])

        clone = self.home / "clone"
        shutil.copytree(self.main, clone)
        before = self.snapshot("both", [self.main, alias, clone], [entry])
        alias.unlink()
        alias.symlink_to(clone)
        after = self.snapshot("switched", [self.main, alias, clone], [entry])
        # Compare the saved evidence even after all live inputs go away.
        entry.unlink()
        alias.unlink()
        shutil.rmtree(self.main)
        shutil.rmtree(clone)
        switched = self.changes(before, after)
        self.assertEqual(switched["relation"], "distinct")
        self.assertEqual(switched["old"]["before_roots"], [1, 2])
        self.assertEqual(switched["current"]["before_roots"], [3])
        self.assertEqual(switched["old"]["clients"], [])
        self.assertEqual(switched["current"]["clients"], [1])
        self.assertEqual(switched["old"]["new_only"], [])

    def test_lost_log_and_replaced_attempt_at_equal_counts(self):
        clone = self.home / "clone"
        shutil.copytree(self.main, clone)
        roots = [self.main, clone]
        original = self.inventory(roots)
        before = self.snapshot("before", roots)
        self.log.unlink()
        write(self.main, 1, None, "b")
        after = self.snapshot("after", roots)
        report = self.changes(before, after)
        self.assertEqual(report["old"]["new_only"], [1])
        self.assertEqual(report["current"]["new_only"], [])
        self.assertEqual(report["current"]["missing_from_peer"], [1])
        self.assertIsNone(report["old"]["clients"])
        self.assertEqual(self.inventory(roots)["groups"], original["groups"])

    def test_disconnected_unknown_or_replaced(self):
        media = self.home / "media"
        shutil.copytree(self.main, media)
        entry = self.export("client.json", launcher(media))
        roots = [media, self.main]
        before = self.snapshot("before", roots)
        media.rename(self.home / "detached")
        offline = self.snapshot("offline", roots, [entry], code=1)
        report = self.changes(before, offline, code=1)
        self.assertEqual(report["relation"], "unknown")
        self.assertEqual(report["old"]["state"], "unavailable")
        self.assertEqual(report["old"]["clients"], [1])
        self.assertIsNone(report["old"]["new_only"])
        self.assertIsNone(report["current"]["missing_from_peer"])
        self.assertFalse(media.exists())

        media.mkdir()
        broken = self.snapshot("broken", roots, code=1)
        write(media, 1, None, "b")
        restored = self.snapshot("restored", roots, [self.home / "missing"], code=1)
        for snapshot, state in ((before, "unmatched"), (offline, "unmatched"), (broken, "unknown")):
            report = self.changes(snapshot, restored, code=1)
            self.assertEqual(report["old"]["before_state"], state)
            self.assertIsNone(report["old"]["new_only"])
            self.assertEqual(report["unmatched"], [dict(client=1, state="unknown")])

    def test_compare_rejects_unusable_or_mixed_inputs(self):
        roots = [self.main, self.main]
        before = self.snapshot("before", roots)
        after = self.snapshot("after", roots)
        self.changes(before, after, vault="team/red", code=2)
        self.changes(before, before, code=2)
        self.run_cli("--compare", before, after, "--root", self.main, "--old", "1",
                     "--current", "2", "--vault", "org", code=2)
        link = self.home / "link"
        link.symlink_to(before)
        self.changes(link, after, code=2)
        fifo = self.home / "fifo"
        os.mkfifo(fifo)
        self.changes(before, fifo, code=2)
        for change in (dict(attempts=None), dict(attempts=[SECRET]), dict(clients=[True]),
                       dict(state=SECRET), dict(roots=[1, 1]), dict(directory=None)):
            doc = json.loads(after.read_text())
            doc["groups"][0].update(change)
            self.changes(before, self.export("invalid", doc), code=2)

    def test_upgrade_clients(self):
        """Do all exported registrations still point at the upgraded memory?"""
        alias = self.home / "alias"
        alias.symlink_to(self.main)
        legacy = self.home / "legacy"
        write(legacy, 4, None, "e", "elsewhere.md")
        clone = self.home / "clone"
        shutil.copytree(self.main, clone)
        write(clone, 3, "a", "c")
        offline = self.home / "disconnected"

        cursor = self.export(".cursor/mcp.json", {"mcpServers": {"exograph": launcher(legacy)}})
        claude = self.export(".claude.json", {"mcpServers": {"exograph": launcher(alias)}})
        codex = clients.files(self.home)["codex"]
        codex.parent.mkdir()
        codex.write_text('[mcp_servers.exograph]\ncommand = "exograph"\nargs = '
                         + json.dumps(["serve", "--root=" + str(self.main)]) + "\n")
        # The upgrade drill sees preserved settings even with a stale Cursor root.
        before = clients.registrations(self.home)
        self.assertEqual(clients.changed_clients(before, clients.registrations(self.home)), [])
        self.assertIn(str(legacy), clients.launch(self.home, "cursor")[0])
        ui = self.export("ui.json", {"command": "exograph", "args": ["ui"],
                                    "env": {"EXOGRAPH_ROOT": str(clone)}})
        other = self.export("other.json", launcher(offline))
        roots = [self.main, alias, legacy, clone, offline]
        exports = [cursor, claude, codex, ui, other]
        data = self.inventory(roots, exports, code=1)
        main, old, copy, missing = data["groups"]
        self.assertEqual(main["roots"], [1, 2])
        self.assertEqual(main["clients"], [2, 3])
        self.assertEqual(old["clients"], [1])
        self.assertEqual(copy["clients"], [4])
        self.assertEqual(missing["clients"], [5])
        self.assertEqual(missing["state"], "unavailable")
        self.assertIsNone(missing["writes"])
        self.assertEqual(copy["writes"], 2)
        self.assertEqual(copy["last_logged_utc"], "2026-12-11T00:00:03Z")
        separate, extension, unknown = data["comparisons"][:3]
        self.assertEqual(separate["shared_notes"], 0)
        self.assertEqual(separate["shared_writes"], 0)
        self.assertEqual(extension, dict(left=1, right=4, shared_notes=1, shared_writes=1,
                                         left_only=0, right_only=1, divergent_notes=0))
        self.assertIsNone(unknown["shared_writes"])
        self.assertEqual(before, clients.registrations(self.home))
        self.assertFalse(offline.exists())

    def test_fork_with_reused_id_and_same_second(self):
        clone = self.home / "copy"
        shutil.copytree(self.main, clone)
        write(self.main, 2, "a", "b")
        write(clone, 2, "a", "c")
        write(clone, 2, "a", "c")  # Duplicate log record.
        report = self.inventory([self.main, clone])
        self.assertEqual(report["comparisons"], [
            dict(left=1, right=2, shared_notes=1, shared_writes=1,
                 left_only=1, right_only=1, divergent_notes=1)])

    def test_no_history_is_different_from_missing_or_damaged(self):
        empty = self.home / "empty"
        (empty / LOGS).mkdir(parents=True)
        no_logs = self.home / "no-logs"
        no_logs.mkdir()
        read = dict(v=1, write=SESSION + ".7", vault="team/red",
                    notes=[dict(path=SECRET, checksum="sha256:" + "f" * 64, at=0)])
        (empty / LOGS / (SESSION + ".jsonl")).write_text(json.dumps(read) + "\n")
        with self.log.open("a") as log:
            log.write('{"note":"' + SECRET)
        data = self.inventory([empty, no_logs, self.main], code=1)
        self.assertEqual([g["writes"] for g in data["groups"]], [0, None, None])
        self.assertEqual([g["state"] for g in data["groups"]], ["observed", "unknown", "unknown"])
        self.assertIsNone(data["comparisons"][-1]["left_only"])

    def test_no_links_or_special_files_below_root(self):
        for part in [*LOGS.parents[:-1], LOGS, self.log.relative_to(self.main)]:
            with self.subTest(part=part):
                root = self.home / "linked"
                link = root / part
                link.parent.mkdir(parents=True)
                link.symlink_to(self.main / part)
                self.assertIsNone(self.inventory([root], code=1)["groups"][0]["writes"])
                shutil.rmtree(root)
        hard = self.home / "hard"
        os.link(self.log, hard)
        self.inventory([self.main], code=1)
        self.log.unlink()
        os.mkfifo(self.log)
        self.inventory([self.main], code=1)

    def test_unselected_vault_and_note_are_untouched(self):
        hidden = self.main / "vaults/person/alice"
        hidden.mkdir(parents=True)
        (hidden / ".exograph").symlink_to(self.main / "vaults/org/.exograph")
        note = self.main / "vaults/org" / (SECRET + ".md")
        note.unlink()
        os.mkfifo(note)
        before = self.log.stat()
        self.assertEqual(self.inventory([self.main])["groups"][0]["writes"], 1)
        self.assertEqual(self.log.stat().st_mtime_ns, before.st_mtime_ns)
        self.run_cli("--vault", "person/../org", "--root", self.main, code=2)
        self.run_cli("--vault", "org", "--vault", "person/alice", "--root", self.main, code=2)
        self.run_cli("--vault", "person/alice", "--root", self.main, code=1)
        self.run_cli("--" + SECRET, code=2)

    def test_targets_from_exports_are_not_resolved(self):
        alias = self.home / "not-selected"
        alias.symlink_to(self.main)
        offline = self.home / "missing"
        exports = [self.export("alias.json", launcher(alias)),
                   self.export("offline.json", launcher(offline))]
        data = self.inventory([self.main, offline, str(offline) + "/."], exports, code=1)
        self.assertEqual(data["unmatched"], [dict(client=1, state="unselected")])
        self.assertEqual(data["groups"][1]["roots"], [2, 3])
        self.assertEqual(data["groups"][1]["clients"], [2])

    def test_untrusted_exports(self):
        export = self.export("one.json", launcher(self.main))
        linked = self.home / "link"
        linked.symlink_to(export)
        broken = self.home / "broken.json"
        broken.write_text('{"args":[], "args":["' + SECRET + '"]}')
        exports = [linked, broken, self.home / "missing",
                   self.export("remote.json", {"url": "https://example.test/" + SECRET}),
                   self.export("relative.json", launcher("current")),
                   self.export("other.json", launcher(self.home)),
                   self.export("empty.json", {"mcpServers": {}})]
        data = self.inventory([self.main], exports, code=1)
        self.assertEqual(data["groups"][0]["clients"], [])
        self.assertEqual(data["unmatched"], [
            dict(client=i, state=state) for i, state in enumerate(
                ["unknown"] * 5 + ["unselected", "no_named_entry"], 1)])

    def test_codex_transport_and_precedence(self):
        entry = launcher(self.main)
        entry["env"]["EXOGRAPH_ROOT"] = str(self.home)
        exports = [self.export("get.json", {"transport": entry}),
                   self.export("disabled.json", dict(entry, enabled=False)),
                   self.export("duplicate.json", dict(entry, args=entry["args"] * 2))]
        data = self.inventory([self.main], exports, code=1)
        self.assertEqual(data["groups"][0]["clients"], [1])
        self.assertEqual([c["state"] for c in data["unmatched"]], ["unknown", "unknown"])

    def test_root_lookalikes_are_not_flags(self):
        entry = launcher(self.main)
        entry["env"]["EXOGRAPH_ROOT"] = str(self.main)
        exports = [
            self.export("end.json", dict(entry, args=["call", "--", "--root", str(self.home)])),
            self.export("value.json", dict(entry, args=["serve", "--allowed-host", "--root=/other"])),
            self.export("help.json", dict(entry, args=["serve", "--help"])),
            self.export("project.json", {"projects": {"test": {"mcpServers": {}}}}),
        ]
        data = self.inventory([self.main], exports, code=1)
        self.assertEqual(data["groups"][0]["clients"], [1, 2])
        self.assertEqual(data["unmatched"], [dict(client=n, state="unknown") for n in (3, 4)])

    def test_session_mismatch_and_invalid_read_number(self):
        self.log.rename(self.log.with_name("abcdefabcdef.jsonl"))
        self.inventory([self.main], code=1)
        self.log.with_name("abcdefabcdef.jsonl").unlink()
        self.log.write_text(json.dumps(dict(v=1, write=f"{SESSION}.{2**64}", notes=[])))
        self.inventory([self.main], code=1)

    def test_unusable_metadata(self):
        entry = json.loads(self.log.read_text())
        for change in (dict(vault="person/alice"), dict(order=0), dict(id="invalid"),
                       dict(note=[]), dict(time="2026-02-30T00:00:00Z"), dict(after=SECRET)):
            with self.subTest(change=change):
                self.log.write_text(json.dumps(entry | change))
                self.assertIsNone(self.inventory([self.main], code=1)["groups"][0]["writes"])

    @unittest.skipUnless(os.getenv("EXOGRAPH_TEST_BINARY"), "optional local binary")
    def test_real_write_log(self):
        binary = Path(os.environ["EXOGRAPH_TEST_BINARY"]).resolve()
        root = self.home / "real"
        env = {"HOME": str(self.home), "PATH": os.defpath, "USER": "alice"}
        subprocess.run([binary, "init", "--root", root, "--name", "alice", "--no-clients"],
                       env=env, cwd=self.home, capture_output=True, check=True)
        args = dict(vault="org", note="test.md", title="Test", observations=[
            dict(category="fact", text=SECRET, provenance="stated", unsourced="Test fixture")])
        subprocess.run([binary, "call", "--root", root, "--as", "person:alice",
                        "note_append", json.dumps(args)], env=env, cwd=self.home,
                       capture_output=True, check=True)
        group, = self.inventory([root])["groups"]
        self.assertEqual(group["writes"], 1)
        self.assertIsNotNone(group["last_logged_utc"])

        clone = self.home / "intended"
        shutil.copytree(root, clone)
        before = self.snapshot("before", [root, clone])
        args.update(note="later.md", title="Later")
        args["observations"][0]["text"] = SECRET + " after switch"
        receipt = subprocess.run([binary, "call", "--root", root, "--as", "person:alice",
                                  "note_append", json.dumps(args)], env=env, cwd=self.home,
                                 capture_output=True, check=True)
        after = self.snapshot("after", [root, clone])
        report = self.changes(before, after)
        self.assertEqual(len(report["old"]["new_only"]), 1)
        self.assertEqual(report["current"]["new_only"], [])
        pinned = self.snapshot("pinned", [root, clone], notes=True)
        attempt, = self.changes(before, pinned)["old"]["new_only"]
        self.assertEqual(self.preview(pinned, root, clone, attempt)["state"], "missing")
        source = json.loads((self.home / "plan").read_text())["source"]
        self.assertIn(SECRET + " after switch", source["lines"][0])
        self.assertIn("unsourced - owner fiat, Test fixture", source["lines"][0])
        pointer = json.loads(receipt.stdout)["written"][0]["line_id"]
        self.assertEqual(source["line_ids"], [pointer])
        (self.home / "plan").unlink()
        args.update(note="correction.md", title="Correction")
        args["observations"][0].update(category="supersedes", text=f"Updated [[Later#^{pointer}]]")
        subprocess.run([binary, "call", "--root", clone, "--as", "person:alice",
                        "note_append", json.dumps(args)], env=env, cwd=self.home,
                       capture_output=True, check=True)
        corrected = self.snapshot("corrected", [root, clone], notes=True)
        self.assertEqual(self.preview(corrected, root, clone, attempt), dict(
            state="contradicted", plan=False,
            items=[dict(representation="absent", review=["destination_supersedes"])]))
        self.assertFalse((self.home / "plan").exists())


if __name__ == "__main__":
    unittest.main()
