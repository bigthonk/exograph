"""Release handoff checks with the existing forge test reader and a real bare repository."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import forge_test as forge
import release
import run


class Release(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, HOME=home.name)
        env.start()
        self.addCleanup(env.stop)
        self.repo = os.path.join(home.name, "dispatch.git")
        release.history(self.repo)
        reader = forge.Identity()
        self.readers = {
            "sam": {"identity": reader.replay(forge.DISPATCH, forge.FIRST, forge.SECOND)},
            "lee": {"identity": reader.replay(forge.DISPATCH)},
        }
        self.questions = forge.CASE["identity"]["questions"]
        self.answers = self.readers["sam"]["identity"]["answers"]

    def score(self):
        return release.check(self.repo, forge.CASE, forge.EXPORTS, self.readers)

    def test_same_review_different_releases(self):
        report = self.score()
        old, new = report["sam"]["dispatch-v1"], report["sam"]["dispatch-v2"]
        legacy, missing = report["sam"]["dispatch-legacy"], report["sam"]["dispatch-unverified"]
        self.assertEqual(old["review"]["quote"]["seconds"], 45)
        self.assertEqual(old["review"]["upstream"]["seconds"], 30)
        self.assertEqual(old["review"]["local"], {"status": "unrecorded"})
        self.assertEqual(old["code"]["seconds"], 20)
        self.assertEqual(new["review"], legacy["review"])
        self.assertEqual(new["review"]["local"]["seconds"], 60)
        self.assertEqual(new["change_in_history"], "present")
        self.assertNotEqual(new["commit"], new["change"])
        self.assertEqual(new["code"]["seconds"], 60)
        self.assertEqual(legacy["change_in_history"], "absent")
        self.assertEqual(report["review_only"]["rejected_by"], legacy["code"])
        self.assertEqual(legacy["code"]["seconds"], 15)
        self.assertEqual(missing["review"], new["review"])
        self.assertIsNone(missing["commit"])
        self.assertIsNone(missing["code"])
        self.assertEqual(missing["change_in_history"], "unknown")
        self.assertEqual(run.git_process(self.repo, "merge-base", new["commit"], legacy["commit"]).returncode, 1)

    def test_the_change_is_the_override_not_the_release_commit(self):
        change = release.CHANGE
        self.assertIn("pull/14#issuecomment-2103", run.git(self.repo, "log", "-1", "--format=%s", change))
        self.assertIn("return 20", run.git(self.repo, "show", change + "^:retry.py"))
        self.assertIn("return 60", run.git(self.repo, "show", change + ":retry.py"))

    def test_which_maintenance_releases_still_carry_the_override(self):
        report = self.score()
        for person in ("sam", "lee"):
            rows = report[person]
            original = rows["dispatch-v2"]
            picked = rows["dispatch-backport"]
            guarded = rows["dispatch-guarded"]
            reverted = rows["dispatch-reverted"]
            for row in (picked, guarded, reverted):
                self.assertEqual(row["review"], original["review"])
                self.assertEqual(row["change_in_history"], "absent")
                self.assertTrue(row["code"]["anchor"].endswith("@" + row["commit"]))
            self.assertEqual(original["backport_in_history"], {"status": "not_declared"})
            self.assertEqual(picked["backport_in_history"], {"status": "exact", "commit": picked["commit"]})
            self.assertEqual(picked["code"]["seconds"], 60)
            self.assertEqual(guarded["backport_in_history"], {"status": "uncertain", "commit": guarded["commit"]})
            self.assertIsNone(guarded["code"]["seconds"])
            self.assertEqual(guarded["code"]["guard"], "attempt > 1")
            self.assertEqual(reverted["backport_in_history"], picked["backport_in_history"])
            self.assertEqual(reverted["code"]["seconds"], 20)

    def test_replay_the_cherry_pick_on_its_maintenance_base(self):
        with tempfile.TemporaryDirectory() as work:
            def git(*args):
                return run.git(self.repo, "--work-tree=" + work, *args, cwd=work).strip()

            git("read-tree", "-u", "-m", "dispatch-backport^")
            git("cherry-pick", "--no-commit", release.CHANGE)
            self.assertEqual(git("write-tree"), git("rev-parse", "dispatch-backport^{tree}"))
            self.assertNotEqual(git("write-tree"), git("rev-parse", release.CHANGE + "^{tree}"))
            self.assertEqual(git("rev-parse", "dispatch-reverted^{tree}"),
                             git("rev-parse", "dispatch-backport^^{tree}"))

    def test_same_file_needs_a_unique_claim_and_the_same_change(self):
        tag = "dispatch-backport"
        at, picked = release.BUILDS[tag]
        tree = run.git(self.repo, "rev-parse", picked + "^{tree}").strip()
        claim = run.git(self.repo, "show", "-s", "--format=%B", picked).rstrip("\n")
        marker = f"(cherry picked from commit {release.CHANGE})"
        original = run.git(self.repo, "rev-parse", release.CHANGE + "^{tree}").strip()
        blob = run.git(self.repo, "rev-parse", release.CHANGE + ":retry.py").strip()
        executable = run.git(self.repo, "mktree", input=f"100755 blob {blob}\tretry.py\n".encode()).strip()
        cases = [
            (picked + "^", tree, "Set the wait independently", "not_declared"),
            (picked + "^", tree, claim.replace(release.CHANGE, picked), "not_declared"),
            (picked + "^", tree, claim.replace(release.CHANGE, release.CHANGE[:7]), "not_declared"),
            (picked + "^", tree, f"Compare with {marker} for details", "not_declared"),
            (picked + "^", tree, f"Compare with\f{marker}", "not_declared"),
            (picked + "^", tree, claim + "\nSigned-off-by: Sam <sam@example.test>", "exact"),
            (picked + "^", tree, claim + f"\n(cherry picked from commit {picked})", "exact"),
            ("dispatch-v1", tree, claim, "uncertain"),  # Also adds NEWS.
            ("dispatch-reverted", tree, claim, "uncertain"),  # Two matching picks.
            ("dispatch-legacy", original, claim, "uncertain"),  # Starts at 15 seconds.
            ("dispatch-v1", executable, claim, "uncertain"),  # Also changes the file mode.
        ]
        for parent, result_tree, message, status in cases:
            with self.subTest(parent=parent, tree=result_tree, message=message):
                other = run.git(self.repo, "-c", "user.name=Sam", "-c", "user.email=sam@example.test",
                                "commit-tree", result_tree, "-p", parent, "-m", message).strip()
                run.git(self.repo, "update-ref", "refs/tags/" + tag, other)
                with patch.dict(release.BUILDS, {tag: (at, other)}):
                    row = release.answer(self.repo, tag, self.questions, self.answers)
                self.assertEqual(row["code"]["seconds"], 60)
                self.assertEqual(row["backport_in_history"]["status"], status)
                if parent == "dispatch-reverted":
                    self.assertCountEqual(row["backport_in_history"]["commits"], [picked, other])

    def test_root_commits_have_no_parent_change_to_compare(self):
        root = release.BUILDS["dispatch-v1"][1]
        claim = f"Copy the initial interval\n\n(cherry picked from commit {root})"
        other = run.git(self.repo, "-c", "user.name=Sam", "-c", "user.email=sam@example.test",
                        "commit-tree", root + "^{tree}", "-m", claim).strip()
        with patch.object(release, "CHANGE", root):
            self.assertEqual(release.backport(self.repo, [other]), {"status": "uncertain", "commit": other})

    def test_wrong_backport_citation_fails_even_with_the_right_wait(self):
        backport = release.backport

        def wrong(directory, commits):
            result = backport(directory, commits)
            if result["status"] == "exact":
                result["commit"] = release.CHANGE
            return result

        with patch.object(release, "backport", wrong), self.assertRaisesRegex(
                RuntimeError, "sam dispatch-backport: .*backport_in_history.commit"):
            self.score()

    def test_no_upstream_sources_for_lee(self):
        lee = self.score()["lee"]
        self.assertNotIn("team/webhooks", json.dumps(lee))
        for row in lee.values():
            self.assertEqual(row["review"]["status"], "unavailable")
            self.assertNotIn("local", row["review"])
        self.readers["lee"]["identity"]["answers"]["overridden"] = self.answers["overridden"]
        with self.assertRaisesRegex(RuntimeError, "lee dispatch-v2"):
            self.score()

    def test_later_comment_cannot_answer_old_question(self):
        self.answers["corrected"] = self.answers["overridden"]
        with self.assertRaisesRegex(RuntimeError, "review.local"):
            self.score()

    def test_exact_citations_even_for_the_right_wait(self):
        for field in ("vault", "note", "checksum"):
            with self.subTest(field=field), patch.dict(self.answers["overridden"]["local"]["place"], {field: "wrong"}):
                with self.assertRaisesRegex(RuntimeError, "review.local.place." + field):
                    self.score()

    def test_no_nearest_date_or_same_number_fallback(self):
        for change in ({"quote": release.COPY.replace("dispatch", "webhooks")},
                       {"as_of": "2026-03-03T11:00:00Z"}):
            with patch.dict(self.questions["corrected"], change), self.assertRaisesRegex(RuntimeError, "dated question"):
                self.score()

    def test_missing_or_moved_tag_cannot_prove_absence(self):
        ref = "refs/tags/dispatch-v1"
        run.git(self.repo, "update-ref", "-d", ref)
        # Even a same-named branch at the right commit is insufficient.
        run.git(self.repo, "update-ref", "refs/heads/dispatch-v1", release.BUILDS["dispatch-v1"][1])
        for target in (None, release.CHANGE):
            if target:
                run.git(self.repo, "update-ref", ref, target)
            answer = release.answer(self.repo, "dispatch-v1", self.questions, self.answers)
            self.assertEqual(answer["provenance"], "unknown")
            self.assertEqual(answer["change_in_history"], "unknown")
            self.assertEqual(answer["backport_in_history"], {"status": "unknown"})
            self.assertIsNone(answer["code"])

    def test_history_missing_but_the_tagged_file_is_readable(self):
        for tag in ("dispatch-v2", "dispatch-backport"):
            commit = release.BUILDS[tag][1]
            Path(self.repo, "shallow").write_text(commit + "\n", encoding="ascii")
            result = release.artifact(self.repo, tag)
            self.assertEqual(result["change_in_history"], "unknown")
            self.assertEqual(result["backport_in_history"], {"status": "unknown"})
            self.assertEqual(result["code"]["seconds"], 60)

    def test_unavailable_diff_does_not_erase_ancestry_or_prove_a_mismatch(self):
        git = run.git

        def missing_tree(directory, command, *args):
            if command == "diff-tree":
                raise RuntimeError("missing tree")
            return git(directory, command, *args)

        with patch.object(run, "git", missing_tree):
            result = release.artifact(self.repo, "dispatch-backport")
        self.assertEqual(result["change_in_history"], "absent")
        self.assertEqual(result["backport_in_history"], {"status": "unknown"})
        self.assertEqual(result["code"]["seconds"], 60)

    def test_missing_change_object_is_not_a_negative(self):
        with patch.object(release, "CHANGE", "a" * 40):
            result = release.answer(self.repo, "dispatch-legacy", self.questions, self.answers)
        self.assertEqual(result["change_in_history"], "unknown")
        self.assertEqual(result["backport_in_history"], {"status": "unknown"})
        self.assertEqual(result["code"]["seconds"], 15)

    def test_revert_keeps_the_change_in_history(self):
        tag = "dispatch-v2"
        at, parent = release.BUILDS[tag]
        original = run.git(self.repo, "rev-parse", "refs/tags/dispatch-v1^{tree}").strip()
        revert = run.git(self.repo, "-c", "user.name=Sam", "-c", "user.email=sam@example.test",
                         "commit-tree", original, "-p", parent, "-m", "Restore original interval").strip()
        run.git(self.repo, "update-ref", "refs/tags/" + tag, revert)
        with patch.dict(release.BUILDS, {tag: (at, revert)}):
            result = release.answer(self.repo, tag, self.questions, self.answers)
        self.assertEqual(result["change_in_history"], "present")
        self.assertEqual(result["review"]["local"]["seconds"], 60)
        self.assertEqual(result["code"]["seconds"], 20)
        self.assertTrue(result["code"]["anchor"].endswith("@" + revert))


if __name__ == "__main__":
    unittest.main()
