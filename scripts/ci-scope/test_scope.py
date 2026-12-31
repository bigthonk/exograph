"""Run with python3 scripts/ci-scope/test_scope.py. No network or third-party packages."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import placement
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
        # The base branch runs this test against the incoming workflow. Keep
        # both site suites mandatory until #352 removes the nested workspace.
        nested = (Path(__file__).resolve().parents[2] / "rattle/rust/Cargo.toml").exists()
        if os.environ.get("GITHUB_ACTIONS") == "true":
            inspected = Path(__file__).resolve().parents[3] / "inspected"
            tree = subprocess.check_output(
                ["git", "ls-tree", os.environ["GITHUB_SHA"], "--", "rattle/rust/Cargo.toml"],
                cwd=inspected, text=True)
            nested = bool(tree)
        manifest = "rattle/rust/Cargo.toml" if nested else "Cargo.toml"
        if nested:
            self.assertIn("run: cargo test --locked --test site\n", self.jobs["content"])
        self.assertIn(f"run: cargo test --locked --manifest-path {manifest} "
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
            if name == "examples":
                # The examples job stays on GitHub-hosted runners and is pinned to
                # "needs: scope" by scripts/example-tests/test_run.py.
                self.assertIn("    needs: scope\n", self.jobs[name])
            else:
                self.assertIn("    needs: [scope, place]\n", self.jobs[name])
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
                self.assertIn(f"contains(needs.place.outputs.self_hosted, ',{key},')", ci)
        # GitHub names a called job "<caller job id> / <called job name>" when the
        # caller has no name of its own. strategy.job-index counts the parts from 0.
        ci_scope = f"  scope:\n    name: {placement.SCOPE}\n"
        self.assertIn(ci_scope, ci)
        self.assertIn("shellcheck scripts/ci-scope/runner-gate.sh\n", ci)
        self.assertIn("  web:\n    needs: [scope, place]\n    if: needs.scope.outputs.route != 'editorial'\n"
                      "    uses: ./.github/workflows/web.yml\n"
                      "    with:\n      self_hosted: ${{ needs.place.outputs.self_hosted }}\n", ci)
        self.assertIn("  place:\n", ci)
        self.assertIn(f"    name: {placement.PLACE}\n", ci)
        self.assertIn("    name: web (${{ matrix.part }})\n", web)
        self.assertIn("contains(inputs.self_hosted, format(',web{0},', strategy.job-index))", web)
        self.assertEqual(web.split("      matrix:\n", 1)[1].split("\n    env:", 1)[0].count(":\n"), 1)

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

        for path in ("ci.yml", "web.yml"):
            text = (self.root / ".github/workflows" / path).read_text()
            for job in re.split(r"^  [\w-]+:\n", text.split("\njobs:\n", 1)[1], flags=re.M):
                if '"rattle-builder"' in job:
                    self.assertRegex(job, r"\n    timeout-minutes: (30\n|\$\{\{ contains\(needs\.place"
                                          r"\.outputs\.self_hosted, ',\w+,'\) && \d+ \|\| 360 \}\}\n)")

    def test_output_marks_each_job_once(self):
        self.assertEqual(placement.encode([]), "")
        self.assertEqual(placement.encode(["rust", "web0"]), ",rust,web0,")
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            subprocess.run([sys.executable, placement.__file__], check=True, capture_output=True,
                           env={**os.environ, "SLOTS": "", "GITHUB_OUTPUT": str(out)})
            self.assertEqual(out.read_text(), "self_hosted=\n")

    def test_reading_the_queue_is_bounded(self):
        calls, ends = [], set()

        def fetch(path, token, end):
            calls.append(path)
            ends.add(end)
            if path.startswith("workflows/ci.yml/runs?status=queued"):
                return {"workflow_runs": [{"id": i} for i in range(100)]}
            return {"workflow_runs": [], "jobs": [{"name": path}]}

        with patch.object(placement, "fetch", fetch):
            runs = placement.observe_queue("x", "0")
        self.assertEqual(placement.MAX_RUNS, 16)
        self.assertEqual(placement.DEADLINE, 20)
        self.assertEqual(len(calls), 18)
        self.assertEqual(len(runs), 99)
        # One deadline covers every request, and passing it abandons placement.
        self.assertEqual(len(ends), 1)
        self.assertLessEqual(ends.pop(), time.monotonic() + 20)
        with patch.object(placement, "DEADLINE", -1):
            env = {"SLOTS": "6", "TRUSTED": "true", "ROUTE": "full", "GH_TOKEN": "x", "GITHUB_RUN_ID": "1"}
            with patch("sys.stderr") as errors:
                self.assertEqual(placement.choose(env), [])
        self.assertIn("TimeoutError", "".join(str(c.args[0]) for c in errors.write.call_args_list))

    def test_off_untrusted_or_failing_means_hosted(self):
        self.assertTrue(self.choose([]))
        for env in ({"SLOTS": ""}, {"SLOTS": "0"}, {"SLOTS": "yes"}, {"TRUSTED": "false"},
                    {"ROUTE": "other"}):
            self.assertEqual(self.choose([], **env), [])

        def broken(token, run):
            raise OSError("down")
        env = {"SLOTS": "6", "TRUSTED": "true", "ROUTE": "full", "GH_TOKEN": "x", "GITHUB_RUN_ID": "1"}
        with patch("sys.stderr"):
            self.assertEqual(placement.choose(env, read=broken), [])

    def test_follows_the_queue(self):
        name = "Rattle rewrite (fmt, clippy, build, test)"
        busy = [self.job("other", "queued")] * 400
        self.assertEqual(set(self.choose([busy])), set(placement.ROUTES["full"]))
        self.assertEqual(self.choose([[self.job(name, "in_progress", True)] * 12]), [])
        self.assertLessEqual(set(self.choose([busy], ROUTE="ui")), set(placement.ROUTES["ui"]))
        together = self.choose([busy + [self.job("CI scope", "in_progress")] * 3])
        self.assertLess(len(together), len(placement.ROUTES["full"]))
        # After CI scope finishes, a run that is choosing is in CI placement.
        placing = self.choose([busy + [self.job("CI scope", "completed"),
                                      self.job("CI placement", "in_progress")]] * 3)
        self.assertLess(len(placing), len(placement.ROUTES["full"]))
        waiting = self.choose([busy + [self.job("CI scope", "completed"),
                                      self.job("CI placement", "queued")]] * 3)
        self.assertLess(len(waiting), len(placement.ROUTES["full"]))
        decided = self.choose([busy + [self.job("CI scope", "completed"),
                                      self.job("CI placement", "completed")]] * 3)
        self.assertEqual(set(decided), set(placement.ROUTES["full"]))
        # Untrusted runs (forks, workflow_dispatch, other actors) still run CI scope
        # and CI placement on hosted runners, but never claim self-hosted slots.
        idle_untrusted = [{"trusted": False,
                           "jobs": [self.job("CI placement", "in_progress")]}] * 3
        self.assertEqual(set(self.choose(idle_untrusted)), set(self.choose([])))
        idle_trusted = [{"trusted": True,
                         "jobs": [self.job("CI placement", "in_progress")]}] * 3
        self.assertLess(len(self.choose(idle_trusted)), len(self.choose([])))
        self.assertTrue(placement.trusted_run({
            "event": "push", "head_branch": "main",
            "actor": {"login": "bigthonk"}, "triggering_actor": {"login": "bigthonk"},
        }))
        self.assertTrue(placement.trusted_run({
            "event": "pull_request", "head_repository": {"full_name": "bigthonk/exograph"},
            "actor": {"login": "bigthonk"}, "triggering_actor": {"login": "bigthonk"},
        }))
        for run in (
            {"event": "workflow_dispatch", "head_branch": "main", "actor": {"login": "bigthonk"}},
            {"event": "pull_request", "head_repository": {"full_name": "other/exograph"},
             "actor": {"login": "bigthonk"}},
            {"event": "pull_request", "head_repository": {"full_name": "bigthonk/exograph"},
             "actor": {"login": "other"}},
            {"event": "push", "head_branch": "other", "actor": {"login": "bigthonk"}},
        ):
            self.assertFalse(placement.trusted_run(run), run)

class RunnerGate(unittest.TestCase):
    gate = Path(__file__).resolve().parent / "runner-gate.sh"
    repo = "bigthonk/exograph"

    def pull(self, head=repo, fork=False, author="bigthonk"):
        return {"repository": {"full_name": self.repo}, "sender": {"login": "bigthonk"},
                "pull_request": {"user": {"login": author},
                                 "head": {"repo": {"full_name": head, "fork": fork}},
                                 "base": {"repo": {"full_name": self.repo}}}}

    def push(self, ref="refs/heads/main"):
        return {"repository": {"full_name": self.repo}, "sender": {"login": "bigthonk"}, "ref": ref}

    def admits(self, event, name="pull_request", ref="refs/pull/7/merge", **env):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "event.json"
            path.write_text(event if isinstance(event, str) else json.dumps(event))
            result = subprocess.run(["bash", str(self.gate), "--check"], capture_output=True, text=True, env={
                "PATH": os.environ["PATH"], "GITHUB_REPOSITORY": self.repo,
                "GITHUB_EVENT_PATH": str(path), "GITHUB_EVENT_NAME": name, "GITHUB_REF": ref,
                "GITHUB_WORKFLOW_REF": f"{self.repo}/.github/workflows/ci.yml@{ref}",
                "GITHUB_ACTOR": "bigthonk", "GITHUB_TRIGGERING_ACTOR": "bigthonk", **env})
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return result.returncode == 0

    def test_admits_the_owners_runs(self):
        self.assertTrue(self.admits(self.pull()))
        self.assertTrue(self.admits(self.push(), "push", "refs/heads/main"))

    def test_refuses_everything_else(self):
        gone = self.pull()
        gone["pull_request"]["head"]["repo"] = None
        for event in (self.pull("someone/exograph", True), self.pull(fork=True),
                      self.pull(author="someone"), gone, "not json", {}):
            self.assertFalse(self.admits(event), event)
        for name in ("pull_request_target", "workflow_dispatch", "workflow_run", "issue_comment"):
            self.assertFalse(self.admits(self.pull(), name), name)
        self.assertFalse(self.admits(self.push("refs/heads/x"), "push", "refs/heads/x"))
        self.assertFalse(self.admits(self.push("refs/tags/v1"), "push", "refs/tags/v1"))
        for env in ({"GITHUB_ACTOR": "someone"}, {"GITHUB_TRIGGERING_ACTOR": "someone"},
                    {"GITHUB_REPOSITORY": "someone/exograph"}, {"GITHUB_EVENT_PATH": ""},
                    {"GITHUB_WORKFLOW_REF": f"{self.repo}/.github/workflows/release.yml@refs/heads/main"}):
            self.assertFalse(self.admits(self.pull(), **env), env)
        self.assertEqual(subprocess.run(["bash", str(self.gate)], capture_output=True).returncode, 2)
        with tempfile.TemporaryDirectory() as empty:
            result = subprocess.run(["/bin/bash", str(self.gate), "--check"], capture_output=True,
                                    text=True, env={"PATH": empty})
        self.assertEqual(result.returncode, 1)
        self.assertIn("jq is not installed", result.stdout)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the runners are Linux")
    def test_enforcing_a_refusal_ends_the_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            # A stand-in whose process name is the one of the Actions worker. The real
            # worker above this test is never reached: the stand-in is nearer.
            worker = Path(folder) / "Runner.Worker"
            shutil.copy(shutil.which("bash"), worker)
            result = subprocess.run([str(worker), "-c", '/bin/bash "$0" --enforce; echo survived',
                                     str(self.gate)], capture_output=True, text=True,
                                    env={"PATH": os.environ["PATH"]}, timeout=30)
        self.assertEqual(result.returncode, -9, result.stdout + result.stderr)
        self.assertNotIn("survived", result.stdout)


if __name__ == "__main__":
    unittest.main()
