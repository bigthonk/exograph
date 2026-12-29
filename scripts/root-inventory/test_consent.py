"""Offline consent checks with disposable profiles and real inventory snapshots."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE.parents[1] / "rattle/rust/crates/exograph/cargo/workflow.md"
PRIVATE = "Standing consent covers only these private project changes. Skip on request without asking again."
ASK = "Show the exact draft and destination. Wait for explicit permission before each write. Silence means skip."
VAULT = "person/alice"


def block(project, owner="alice", policy=PRIVATE, tag="new "):
    body = f"Only when starting in the exact directory {project}. Ignore this section elsewhere.\n"
    body += TEMPLATE.read_text().format(policy=policy, binding="a" * 64,
                                        person=owner, project="orchard")
    checksum = hashlib.sha256((tag + body).encode()).hexdigest()
    return f"\n<!-- exograph-workflow {tag}{checksum} -->\n{body}<!-- /exograph-workflow -->"


class Consent(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="private-canary")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.profile = self.home / "profile"
        self.profile.mkdir()
        self.policy = self.profile / "AGENTS.md"
        self.policy.write_text("unrelated instructions" + block(self.home))
        self.old = self.home / "old"
        self.clone = self.home / "clone"
        (self.old / "vaults" / VAULT / ".exograph/writes").mkdir(parents=True)
        shutil.copytree(self.old, self.clone)
        self.alias = self.home / "alias"
        self.alias.symlink_to(self.old)
        self.client = self.profile / "config.toml"
        trap = self.home / "exograph"
        trap.write_text("#!/bin/sh\nexit 42 > called\n")
        trap.chmod(0o700)
        self.client.write_text('[mcp_servers.exograph]\ncommand = ' + json.dumps(str(trap))
                               + '\nargs = ' + json.dumps(["serve", "--root", str(self.alias),
                                                         "--as", "agent:codex", "--for", "person:alice"]))
        self.approved = self.home / "approved.json"
        self.before = self.snapshot("before")

    def invoke(self, command, *args, code=0):
        result = subprocess.run([sys.executable, "-IB", HERE / command, *args],
                                cwd=self.home, env={"HOME": str(self.home)}, timeout=8,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        for private in ("private-canary", "orchard", "alice", "Traceback", "a" * 64):
            self.assertNotIn(private, result.stdout + result.stderr)
        self.assertFalse((self.home / "called").exists())
        if code == 2:
            self.assertFalse(result.stdout)
            return
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def snapshot(self, name, code=0, client=None, vault=VAULT):
        data = self.invoke("inventory.py", "--snapshot", "--vault", vault,
                           "--root", self.old, "--root", self.clone, "--root", self.alias,
                           "--client", client or self.client, code=code)
        path = self.home / name
        path.write_text(json.dumps(data))
        return path

    def check(self, snapshot, *mode, profile=None, workflow=None, client=1, code=0):
        profile = profile or self.profile
        return self.invoke("consent.py", "--vault", VAULT, "--inventory", snapshot,
                           "--client", str(client), "--profile", profile,
                           "--workflow", workflow or profile / "AGENTS.md",
                           *(mode or ("--approved", self.approved)), code=code)

    def capture(self):
        data = self.check(self.before, "--capture", "1")
        self.approved.write_text(json.dumps(data))

    def contents(self, *directories):
        return {p: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for d in directories for p in [d, *d.rglob("*")]}

    def test_switch_with_unchanged_registration(self):
        original = self.contents(self.profile, self.old, self.clone)
        self.capture()
        link = self.home / "profile-link"
        link.symlink_to(self.profile)
        same = self.check(self.snapshot("same"), profile=link)
        self.assertEqual(same, dict(client=1, roots=[1, 3], memory="same", profile="same",
                                    workflow="same", review=False))
        self.alias.unlink()
        self.alias.symlink_to(self.clone)
        switched = self.check(self.snapshot("after"), code=1)
        self.assertEqual(switched, same | dict(roots=[2, 3], memory="different", review=True))
        self.assertEqual(original, self.contents(self.profile, self.old, self.clone))

    def test_cloned_profile_and_changed_policy(self):
        self.capture()
        clone = self.home / "another-profile"
        shutil.copytree(self.profile, clone)
        original = self.contents(self.profile, clone)
        after = self.snapshot("after", client=clone / "config.toml")
        result = self.check(after, profile=clone, code=1)
        self.assertEqual(result["memory"], "same")
        self.assertEqual(result["workflow"], "same")
        self.assertEqual(result["profile"], "different")
        self.assertTrue(result["review"])
        self.assertEqual(original, self.contents(self.profile, clone))
        self.policy.write_text("unrelated edit" + block(self.home))
        self.assertFalse(self.check(after)["review"])
        self.policy.write_text(block(self.home, policy=ASK, tag=""))
        self.assertEqual(self.check(after, code=1)["workflow"], "different")

    def test_unavailable_and_absent(self):
        self.capture()
        self.old.rename(self.home / "offline")
        after = self.snapshot("after", code=1)
        result = self.check(after, code=1)
        self.assertEqual(result["memory"], "unknown")
        self.assertTrue(result["review"])
        self.check(after, "--capture", "3", code=1)
        self.policy.write_text("No policy installed")
        self.assertEqual(self.check(after, code=1)["workflow"], "absent")
        self.policy.unlink()
        self.assertEqual(self.check(after, code=1)["workflow"], "unknown")
        self.assertEqual(self.check(after, profile=self.old, code=1)["profile"], "unknown")

    def test_incomplete_or_ambiguous_evidence(self):
        after = self.snapshot("after")
        self.assertEqual(self.check(after, code=1)["memory"], "unknown")
        self.check(self.before, "--capture", "2", code=1)
        self.capture()
        self.assertTrue(self.check(self.before, code=1)["review"])
        bad = self.home / "bad"
        for text in (block(self.home, "bob"), block(self.home) * 2,
                     block(self.home).replace("orchard", "another"), "<!-- exograph-workflow "):
            bad.write_text(text)
            self.assertEqual(self.check(after, workflow=bad, code=1)["workflow"], "unknown")
        bad.unlink()
        bad.symlink_to(self.policy)
        self.assertEqual(self.check(after, workflow=bad, code=1)["workflow"], "unknown")
        self.assertTrue(self.check(bad, code=1)["review"])
        self.approved.write_text('{"version":1,"version":1}')
        self.assertTrue(self.check(after, code=1)["review"])
        self.client.write_text("[mcp_servers]\n")
        missing = self.snapshot("absent")
        self.assertEqual(self.check(missing, code=1)["memory"], "no_named_entry")

    def test_scope_and_selection(self):
        self.capture()
        after = self.snapshot("after")
        other_client = self.home / "other.toml"
        other_client.write_text(self.client.read_text().replace(str(self.alias), str(self.clone)))
        reordered = self.invoke("inventory.py", "--snapshot", "--vault", VAULT,
                                "--root", self.clone, "--root", self.alias,
                                "--client", other_client, "--client", self.client)
        after.write_text(json.dumps(reordered))
        self.assertEqual(self.check(after, code=1)["memory"], "different")
        self.assertEqual(self.check(after, client=2)["roots"], [2])
        self.assertEqual(self.check(after, client=3, code=1)["memory"], "unknown")
        self.check(after, "--vault", "person/bob", "--approved", self.approved, code=2)
        self.check(after, "--capture", "0", code=2)
        other = self.snapshot("other", vault="person/bob", code=1)
        self.assertEqual(self.check(other, code=1)["memory"], "unknown")
        self.client.write_text(self.client.read_text().replace(str(self.alias), str(self.home)))
        result = self.check(self.snapshot("unselected", code=1), code=1)
        self.assertEqual(result["memory"], "unselected")
        self.assertIsNone(result["roots"])
        # Deleting the live roots cannot change what the selected snapshot recorded.
        shutil.rmtree(self.old)
        self.assertFalse(self.check(after, client=2)["review"])

    @unittest.skipUnless(os.getenv("EXOGRAPH_TEST_BINARY"), "optional Cargo binary")
    def test_installed_workflow(self):
        binary = Path(os.environ["EXOGRAPH_TEST_BINARY"]).resolve()
        repo = self.home / "repo"
        repo.mkdir()
        cli = self.home / "codex"
        shutil.copyfile(HERE.parents[1] / "eval/codex_workflow/codex.py", cli)
        cli.chmod(0o700)
        env = dict(HOME=str(self.home), PATH=str(self.home) + os.pathsep + os.defpath,
                   CODEX_HOME=str(self.profile), GIT_CONFIG_NOSYSTEM="1")

        def run(*args, consent=""):
            subprocess.run(args, cwd=repo, env=env, capture_output=True, check=True,
                           input=consent, text=True, timeout=90)

        self.policy.unlink()
        self.client.unlink()
        (self.home / "exograph").unlink()
        (self.home / "exograph").symlink_to(binary)
        self.client = self.profile / "entry.json"
        run("git", "init", "-q")
        run(binary, "init", "--client", "codex", "--root", self.alias, "--name", "alice")
        for mode in ("ask", "private"):
            run(binary, "codex-workflow", mode, self.old, "alice", "orchard", consent=mode + "\n")
            original = self.contents(self.profile)
            self.before = self.snapshot("verified")
            self.capture()
            self.assertFalse(self.check(self.snapshot("fresh"))["review"])
            self.assertEqual(original, self.contents(self.profile))


if __name__ == "__main__":
    unittest.main()
