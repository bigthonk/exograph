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

import placement
import scope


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
        ci = Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml"
        jobs = ci.read_text().split("\njobs:\n", 1)[1]
        parts = re.split(r"^  ([\w-]+):\n", jobs, flags=re.M)
        self.jobs = dict(zip(parts[1::2], parts[2::2]))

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
        }.items():
            self.assertIn("    needs: scope\n", self.jobs[name])
            self.assertIn(f"    if: needs.scope.outputs.route {selector}\n", self.jobs[name])

    def test_workflow_cancels_superseded_pull_request_and_main_runs(self):
        ci = (Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml").read_text()
        block = ci.split("\nconcurrency:\n", 1)[1].split("\n\n", 1)[0]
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
        jobs = always | {"rust", "rewrite", "props", "demo", "content", "checks", "web"}
        for route, selected in [
            ("full", {"rust", "rewrite", "props", "demo", "web"}),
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


class Placement(unittest.TestCase):
    root = Path(__file__).resolve().parents[2]

    @staticmethod
    def job(name, status, local=False):
        return {"name": name, "status": status, "started_at": None,
                "labels": ["self-hosted", "linux", "x64", "rattle-builder"] if local else ["ubuntu-latest"]}

    def choose(self, runs, **env):
        env = {"SLOTS": "6", "TRUSTED": "true", "ROUTE": "full", "GH_TOKEN": "x",
               "GITHUB_RUN_ID": "1", **env}
        return placement.choose(env, read=lambda token, run: runs)

    def test_knows_the_jobs_of_the_workflows(self):
        ci = (self.root / ".github/workflows/ci.yml").read_text()
        web = (self.root / ".github/workflows/web.yml").read_text()
        matrix = web.split("        part:\n", 1)[1].split("\n    env:", 1)[0]
        self.assertEqual([l.strip()[2:] for l in matrix.splitlines() if l.strip()], placement.WEB_PARTS)
        for name, key in placement.NAMES.items():
            if not key.startswith("web"):
                self.assertIn(f"  {key}:\n    name: {name}\n", ci)
                self.assertIn(f"contains(needs.scope.outputs.self_hosted, ',{key},')", ci)

    def test_every_self_hosted_runner_choice_requires_a_trusted_run(self):
        trusted = ("github.actor == github.repository_owner && "
                   "github.triggering_actor == github.repository_owner && "
                   "((github.event_name == 'push' && github.ref == 'refs/heads/main') || "
                   "(github.event_name == 'pull_request' && "
                   "github.event.pull_request.head.repo.full_name == github.repository && "
                   "github.event.pull_request.user.login == github.repository_owner))")
        found = 0
        for path in (self.root / ".github/workflows").glob("*.yml"):
            text = path.read_text()
            lines = [l for l in text.splitlines()
                     if "runs-on:" in l and ("'self-hosted'" in l or '"self-hosted"' in l
                                             or "self-hosted," in l or ": self-hosted" in l
                                             or "rattle-builder" in l)]
            if lines:
                self.assertIn(path.name, ("ci.yml", "web.yml"))
            for line in lines:
                found += 1
                self.assertIn(f" && {trusted} && '[", line)
                self.assertRegex(line, r""" \|\| '"(ubuntu-latest|ubuntu-24\.04)"'\) \}\}$""")
        self.assertEqual(found, 6)

    def test_off_untrusted_or_failing_means_hosted(self):
        self.assertTrue(self.choose([]))
        for env in ({"SLOTS": ""}, {"SLOTS": "0"}, {"SLOTS": "yes"}, {"TRUSTED": "false"},
                    {"ROUTE": "other"}):
            self.assertEqual(self.choose([], **env), [])

        def broken(token, run):
            raise OSError("down")
        env = {"SLOTS": "6", "TRUSTED": "true", "ROUTE": "full", "GH_TOKEN": "x", "GITHUB_RUN_ID": "1"}
        self.assertEqual(placement.choose(env, read=broken), [])

    def test_follows_the_queue(self):
        name = "Rattle rewrite (fmt, clippy, build, test)"
        busy = [self.job("other", "queued")] * 400
        self.assertEqual(set(self.choose([busy])), set(placement.ROUTES["full"]))
        self.assertEqual(self.choose([[self.job(name, "in_progress", True)] * 12]), [])
        self.assertLessEqual(set(self.choose([busy], ROUTE="ui")), set(placement.ROUTES["ui"]))
        together = self.choose([busy + [self.job("CI scope", "in_progress")] * 3])
        self.assertLess(len(together), len(placement.ROUTES["full"]))

if __name__ == "__main__":
    unittest.main()
