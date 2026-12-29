"""Run with python3 scripts/ci-scope/test_scope.py. No network or third-party packages."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import scope


def workflow_jobs(workflow):
    jobs = workflow.split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([\w-]+):\n", jobs, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


def range_step(job):
    # The range step ends the scope job. Preserve blank lines in its shell.
    return job.split("      - id: range\n", 1)[1].rstrip()


class Routing(unittest.TestCase):
    def test_paths(self):
        for path in ("site/index.html", "README.md", "CONTRIBUTING.md", "demo/README.md",
                     "docs/GUIDE.md", "docs/BENCHMARKS.md", "docs/decisions/change.md",
                     "docs/ui/ACCEPTANCE.md"):
            self.assertEqual(scope.route([path, "site/a b\nc"]), "editorial", path)
        for path in ("ui/src/app.tsx", "ui/e2e/app.e2e.ts", "ui/public/logo.svg", "ui/index.html"):
            self.assertEqual(scope.route([path]), "ui", path)
        for path in ("Cargo.lock", "src/lib.rs", "rattle/rt/a.rt", "rattle/rust/a.rs",
                     ".github/workflows/ci.yml", "scripts/ci-scope/scope.py", "ui/scripts/x",
                     "ui/package-lock.json", "unknown.md", "docs/unknown.md", "docs/EVAL.md",
                     "docs/CONTRACT.md", "docs/ASSUMPTIONS.md", "docs/ui/DESIGN.md",
                     "docs/contract/tools-v2.json", "docs/landscape/matrix.md",
                     "docs/audits/harness/test.rs"):
            self.assertEqual(scope.route([path]), "full", path)
        self.assertEqual(scope.route(["site/index.html", "ui/src/app.tsx"]), "full")
        self.assertEqual(scope.route(["README.md"] * 301 + ["Cargo.toml"]), "full")
        self.assertEqual(scope.route([]), "full")

    def test_range(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(
            os.environ, HOME=home, GIT_CONFIG_NOSYSTEM="1"
        ):
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=home, text=True).strip()

            def commit():
                git("add", "-A")
                git("-c", "user.name=Test", "-c", "user.email=test@example.test",
                    "commit", "-qm", "fixture")
                return git("rev-parse", "HEAD")

            def merge(first, second):
                return git("-c", "user.name=Test", "-c", "user.email=test@example.test",
                           "commit-tree", second + "^{tree}", "-p", first, "-p", second,
                           "-m", "test merge")

            git("init", "-q")
            source = Path(home, "src.rs")
            source.write_text("example")
            base = commit()
            site = Path(home, "site")
            site.mkdir()
            source.rename(site / "file\nname")
            renamed = commit()
            readme = Path(home, "README.md")
            readme.write_text("example")
            head = commit()
            readme.unlink()
            deleted = commit()

            def check(start, end, expected, event="push", ref="refs/heads/main"):
                self.assertEqual(scope.classify(event, ref, start, end, home), expected)

            # A push to main runs everything: a newer push cancels the older main
            # runs, which may have needed the full route.
            check(renamed, head, "full")
            check(head, deleted, "full")
            # The range logic applies to pull request merges.
            pr = ("pull_request", "refs/pull/1/merge")
            check(base, merge(base, renamed), "full", *pr)  # Old name matters too.
            check(base, merge(base, head), "full", *pr)  # Last commit alone is editorial.
            check(head, merge(head, deleted), "editorial", *pr)
            check(renamed, merge(renamed, head), "editorial", "pull_request", "refs/pull/1/merge")
            check(renamed, head, "full", "pull_request", "refs/pull/1/merge")
            # A stale event base can hide a change. The merge restores src.rs
            # to its earlier state (absent) and adds only README relative to
            # that old base, but removes code relative to its first parent.
            source.write_text("new code")
            updated_base = commit()
            restored = merge(updated_base, head)
            check(renamed, restored, "full", "pull_request", "refs/pull/1/merge")
            check(updated_base, restored, "full", "pull_request", "refs/pull/1/merge")
            check(renamed, head, "full", "workflow_dispatch")
            check(renamed, head, "full", "release")
            check(renamed, head, "full", "push", "refs/tags/v1")
            for missing in ("", "0" * 40, "f" * 40, "HEAD", deleted):
                check(missing, merge(renamed, head), "full", "pull_request", "refs/pull/1/merge")


class Required(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[2]
        path = ".github/workflows/ci.yml"
        self.trusted = (root / path).read_text()
        self.workflow = self.trusted
        if os.environ.get("GITHUB_ACTIONS") == "true":
            # Read the tested blob directly, never a supplied copy or symlink.
            self.workflow = subprocess.check_output(
                ["git", "cat-file", "blob", os.environ["GITHUB_SHA"] + ":" + path],
                cwd=root.parent / "inspected", text=True)
        self.jobs = workflow_jobs(self.workflow)

    def test_scope_keeps_the_inspected_tree_separate(self):
        job = self.jobs["scope"]
        self.assertIn("    outputs:\n      route: ${{ steps.range.outputs.route }}\n"
                      "    steps:\n", job)
        self.assertEqual(job.count("persist-credentials: false"), 2)
        self.assertIn("ref: ${{ github.event.pull_request.base.sha || 'main' }}\n"
                      "          path: trusted\n", job)
        self.assertIn("path: inspected\n          fetch-depth: 0\n", job)
        self.assertIn('python3 -Es ../trusted/scripts/ci-scope/audit.py "$GITHUB_SHA"', job)
        self.assertIn("python3 -Es ../trusted/scripts/ci-scope/scope.py", job)
        self.assertIn("python3 -Es trusted/scripts/ci-scope/test_audit.py", job)
        self.assertIn("python3 -Es trusted/scripts/ci-scope/test_scope.py", job)

        # Pin the job around the trusted replay too. A new step or an
        # ignored failure can bypass an otherwise unchanged range step.
        self.assertEqual(job, workflow_jobs(self.trusted)["scope"])

    def test_workflow_selects_the_required_jobs(self):
        # Workflow edits always take the full route. Pin the other routes too.
        self.assertIn("    uses: ./.github/workflows/web.yml\n", self.jobs["web"])

        self.assertIn("    needs: rust\n", self.jobs["demo"])
        self.assertIn("shellcheck -s sh ui/scripts/check-web.sh", self.jobs["checks"])
        self.assertIn("run: ui/scripts/check-web.sh checks\n", self.jobs["checks"])
        self.assertIn("run: ui/scripts/check-web.sh journeys --project=local "
                      "--grep 'the published quickstart'\n", self.jobs["checks"])
        self.assertIn("run: cargo test --locked --test site\n", self.jobs["content"])
        self.assertIn("run: cargo test --locked --manifest-path rattle/rust/Cargo.toml "
                      "-p exograph -p exo_cli --test site --test first_prompt\n",
                      self.jobs["content"])
        for name in ("scope", "deny", "scripts", "comparison", "demo"):
            self.assertNotIn("\n    if:", self.jobs[name])
        for name, selector in {
            "web": "!= 'editorial'",
            "checks": "== 'editorial'",
            "content": "!= 'full'",
            "rust": "== 'full'",
            "rewrite": "== 'full'",
            "props": "== 'full'",
            "examples": "== 'full'",
        }.items():
            self.assertTrue("    needs: scope\n" in self.jobs[name] or "    needs: [scope, place]\n" in self.jobs[name], name)
            self.assertIn(f"    if: needs.scope.outputs.route {selector}\n", self.jobs[name])

    def test_workflow_cancels_superseded_pull_request_and_main_runs(self):
        block = self.workflow.split("\nconcurrency:\n", 1)[1].split("\n\n", 1)[0]
        self.assertEqual(block + chr(10), (
            "  group: ${{ github.workflow }}-${{ github.run_attempt == 1 && "
            "github.event_name == 'pull_request' && "
            "format('pr-{0}', github.event.pull_request.number) || "
            "github.run_attempt == 1 && github.event_name == 'push' && "
            "github.ref == 'refs/heads/main' && 'push-main' || "
            "format('run-{0}', github.run_id) }}\n"
            "  cancel-in-progress: ${{ github.run_attempt == 1 && "
            "(github.event_name == 'pull_request' || (github.event_name == 'push' "
            "&& github.ref == 'refs/heads/main')) }}\n"
        ))

    def test_aggregate_sees_all_jobs_and_exits_nonzero_on_failure(self):
        aggregate = self.jobs["required"]
        self.assertIn("    if: always()\n", aggregate)
        self.assertIn("NEEDS: ${{ toJSON(needs) }}", aggregate)
        self.assertIn("run: python3 scripts/ci-scope/scope.py check", aggregate)
        dependencies = re.search(r"    needs: \[(.*)\]", aggregate).group(1).split(", ")
        self.assertEqual(set(dependencies), set(self.jobs) - {"required"})

        needs = {job: {"result": "success"} for job in dependencies}
        needs["scope"]["outputs"] = {"route": "full"}
        for result, code in (("success", 0), ("failure", 1)):
            needs["web"]["result"] = result
            run = subprocess.run([sys.executable, scope.__file__, "check"], capture_output=True,
                                 env={**os.environ, "NEEDS": json.dumps(needs)})
            self.assertEqual(run.returncode, code, run.stderr)

    def test_every_required_result_counts(self):
        always = {"scope", "deny", "scripts", "comparison"}
        jobs = always | {"rust", "rewrite", "props", "demo", "content", "checks", "web",
                         "examples"}
        for route, selected in [
            ("full", {"rust", "rewrite", "props", "demo", "web", "examples"}),
            ("ui", {"content", "web"}),
            ("editorial", {"content", "checks"}),
        ]:
            required = always | selected
            needs = {job: {"result": "success" if job in required else "skipped"}
                     for job in jobs}
            needs["scope"]["outputs"] = {"route": route}
            self.assertTrue(scope.passed(needs))
            for job in required:
                for result in ("failure", "cancelled", "skipped"):
                    bad = {**needs, job: {**needs[job], "result": result}}
                    self.assertFalse(scope.passed(bad), (route, job, result))
                self.assertFalse(scope.passed({k: v for k, v in needs.items() if k != job}))
            needs["scope"]["outputs"] = {}
            self.assertFalse(scope.passed(needs))


if __name__ == "__main__":
    unittest.main()
