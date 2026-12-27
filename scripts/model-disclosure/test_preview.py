"""Offline exercise of export-1 with a real local caller and the Tern fixture."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import preview

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parents[1] / "examples/context-export/fixture"
BINARY = os.environ.get("EXOGRAPH", "exograph")
NEXT = "Rehearse a full day offline on the spare tablet before any load test"
DEST = "example.test/reader-v1"


class Preview(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.env = {"HOME": home.name, "PATH": os.environ["PATH"]}
        self.root = shutil.copytree(FIXTURE, Path(home.name) / "root")
        self.team = self.root / "vaults/team/survey"
        self.caller = ["--root", self.root, "--as", "person:mira"]
        self.policy = Path(home.name) / "policy.json"
        self.loc = self.location(20)
        self.allow = [{"loc": self.loc, "quote": NEXT}]

    def location(self, line, note="projects/tern.md"):
        args = dict(vault="team/survey", note=note, lines=[line, line], verbosity="detailed")
        raw = subprocess.check_output(
            [BINARY, "call", *self.caller, "read", json.dumps(args)], env=self.env
        )
        return json.loads(raw)["lines"][0]["loc"]

    def invoke(self, refs, policy, *flags, code=0):
        self.policy.write_text(policy, encoding="utf-8")
        job = subprocess.run(
            [sys.executable, "-B", HERE / "preview.py", "--binary", BINARY, *self.caller,
             "--policy", self.policy, *flags],
            input=json.dumps(refs).encode(), capture_output=True, env=self.env,
            timeout=5 + 10 * len(refs),  # Allow one full read timeout per reference.
        )
        self.assertEqual(job.returncode, code, job)
        self.assertEqual(job.stderr, b"")
        return job.stdout

    def preview(self, refs, allow, *, dest=DEST, check=None, code=0):
        flags = ["--destination", dest]
        if check is not None:
            flags.extend(["--check", check])
        raw = self.invoke(refs, json.dumps(dict(destination=DEST, allow=allow)), *flags, code=code)
        result = json.loads(raw)
        self.assertEqual(result["bytes"], len(result["payload"].encode("utf-8")))
        if code:
            self.assertEqual(result["payload"], "")
            self.assertNotIn("receipt", result)
        return result

    def release(self, refs, allow, *flags, dest=DEST, policy_dest=DEST, error=None):
        self.policy.write_text(json.dumps(dict(destination=policy_dest, allow=allow)), encoding="utf-8")
        job = subprocess.run(
            [sys.executable, "-B", HERE / "preview.py", "--binary", BINARY, *self.caller,
             "--policy", self.policy, "--destination", dest, "--release", *flags],
            input=json.dumps(refs).encode(), capture_output=True, env=self.env,
            timeout=15 + 20 * len(refs),
        )
        if error:
            self.assertEqual(job.stdout, b"")
            self.assertEqual(job.returncode, 2 if error == "invalid_input" else 1, job)
            self.assertEqual(job.stderr, f"Review required: {error}\n".encode())
        else:
            self.assertEqual(job.returncode, 0, job)
            self.assertEqual(job.stderr, b"")
        return job.stdout

    def test_release_requires_explicit_matching_approval(self):
        args = ([self.loc], self.allow)
        receipt = self.preview(*args)["receipt"]
        policy = json.dumps(dict(destination=DEST, allow=self.allow))
        repeated = self.invoke([self.loc], policy, "--destination", DEST, "--destination", DEST)
        self.assertEqual(json.loads(repeated)["receipt"], receipt)
        for flags in ([], [""], ["--help"], [receipt, "--check", receipt],
                      [receipt, "--destination", DEST],
                      [receipt, "--release", receipt]):
            self.release(*args, *flags, error="invalid_input")
        self.release([dict(self.loc, note="../canary.md")], self.allow, receipt, error="invalid_input")
        self.release(*args, "sha256:" + "0" * 64, error="approval_mismatch")
        self.release(*args, receipt, dest="other", error="wrong_destination")
        self.release(*args, receipt, dest="other", policy_dest="other", error="approval_mismatch")
        self.release([self.loc], [dict(loc=self.loc, quote="Rehearse")], receipt,
                     error="approval_mismatch")
        self.release([self.loc, self.location(16)], self.allow, receipt, error="approval_mismatch")
        self.caller[1] = shutil.copytree(FIXTURE, self.root.with_name("copy"))
        self.release(*args, receipt, error="approval_mismatch")
        self.caller[1] = self.root
        self.caller[-1] = "person:jonas"
        self.release(*args, receipt, error="approval_mismatch")
        self.caller[-1] = "person:mira"
        with (self.team / "projects/tern.md").open("a") as note:
            note.write("\nChanged elsewhere\n")
        self.release(*args, receipt, error="changed")
        stale = self.preview(*args, check="sha256:" + "0" * 64, code=1)
        self.assertEqual(stale["status"], "changed")

    def test_release_rechecks_other_notes_before_writing_any_quote(self):
        first = self.location(15)
        refs = [first, self.loc]
        allow = [dict(loc=first, quote="Syncing over mobile data"), *self.allow]
        report = self.preview(refs, allow)
        receipt = report["receipt"]
        self.assertEqual(self.release(refs, allow, receipt), report["payload"].encode())
        for category, error in (("supersedes", "replaced"), ("contradiction", "contradicted"),
                                ("endorsed", None), ("fact", None)):
            (self.team / "review.md").write_text(
                "---\ntitle: Review\n---\n## Observations\n\n"
                f"- [{category}] Private correction [[Tern#^{self.loc['line_id']}]] "
                "#stated (by:mira 2026-11-22) (2026-11-22)\n", encoding="utf-8",
            )
            self.assertEqual(self.location(20), self.loc)
            self.assertEqual(self.preview(refs, allow, check=receipt), report)
            output = self.release(refs, allow, receipt, error=error)
            if not error:
                self.assertEqual(output, report["payload"].encode())

    def test_release_refuses_incomplete_vault_and_revoked_read(self):
        args = ([self.loc], self.allow)
        receipt = self.preview(*args)["receipt"]
        skipped = self.team / "skipped.md"
        skipped.symlink_to("projects/tern.md")
        self.release(*args, receipt, error="unavailable")
        skipped.unlink()
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace('teams = ["survey"]', 'teams = []'))
        self.release(*args, receipt, error="unavailable")
        shutil.copyfile(FIXTURE / "exograph.toml", config)
        (self.team / "projects/tern.md").unlink()
        self.release(*args, receipt, error="unavailable")

    def test_release_needs_complete_scoped_evidence(self):
        options = argparse.Namespace(binary=BINARY, root=self.root, actor="person:mira",
                                     owners=[], destination=DEST,
                                     check=self.preview([self.loc], self.allow)["receipt"])
        policy = dict(destination=DEST, allow=self.allow)
        command = [BINARY, "call", f"--root={self.root}", "--as=person:mira"]
        query = dict(vault="team/survey", note="projects/tern.md", lines=[20, 20], verbosity="detailed")
        with patch.dict(os.environ, self.env, clear=True):
            status = preview.verify.call(command, "status", {})
            read = preview.verify.call(command, "read", query)
        line, = read["lines"]
        links = dict(vaults=status["server"]["vaults"], more=False, edges=[])
        for body, incoming in (
            (dict(read, truncated=True), links),
            (dict(read, lines=[dict(line, superseded_by=[self.loc])]), links),
            (dict(read, lines=[dict(line, pointers=[dict(resolved=False)])]), links),
            (read, dict(links, more=True)),
            (read, dict(links, vaults=[])),
            (read, dict(links, edges=[dict(cut=True)])),
            (read, dict(links, edges=None)),
        ):
            with patch.object(preview.verify, "call", side_effect=[status, body, incoming]):
                report = preview.preview(options, [self.loc], policy, release=True)
                self.assertEqual(report, preview.empty("unavailable"))

    def test_export_1(self):
        refs = [self.location(16), self.loc]
        result = self.preview(refs, self.allow)
        self.assertEqual(result["payload"], json.dumps([NEXT]))
        self.assertEqual(result["included"], [2])
        self.assertEqual(result["omitted"], {"unapproved": [1]})
        self.assertEqual(self.release(refs, self.allow, result["receipt"]), result["payload"].encode())
        self.assertIn("sources", result["excluded"])
        self.assertNotIn("Tern", json.dumps(result))
        self.assertNotIn("500 queued", json.dumps(result))
        self.assertEqual(self.preview(refs, self.allow, check=result["receipt"]), result)

    def test_nested_sources_and_private_metadata_stay_out(self):
        quote = 'Wait for "Sørvágur"'
        note = "private/canary-plan.md"
        (self.team / "private").mkdir()
        (self.team / note).write_text(
            "---\ntitle: canary-title\n---\n## Observations\n\n"
            f"- [rule] {quote} token_canary #stated src:[[canary-first]] (2026-10-10)\n",
            encoding="utf-8",
        )
        (self.team / "sources/canary-first.md").write_text(
            "---\ntitle: canary-first\n---\nsrc:[[canary-second]]\n"
        )
        (self.team / "sources/canary-second.md").write_text("nested-token-canary\n")
        self.env["MODEL_TOKEN"] = "environment-canary"
        loc = self.location(6, note)
        policy = json.dumps(dict(destination=DEST, allow=[dict(loc=loc, quote=quote)]))
        args = ([loc], policy, "--destination", DEST)
        sync = [BINARY, "sync", "--no-fetch", "--root", self.root]
        subprocess.check_output(sync, env=self.env)
        raw = self.invoke(*args)
        self.assertNotIn(b"canary", raw)
        self.assertNotIn(b"private/", raw)
        result = json.loads(raw)
        # Observe the real calls too. Even discarding the result of a source
        # lookup would still mean the preview followed a private link.
        options = argparse.Namespace(binary=BINARY, root=self.root, actor="person:mira",
                                     owners=[], destination=DEST, check=None)
        with patch.dict(os.environ, self.env, clear=True), patch.object(
            preview.verify, "call", wraps=preview.verify.call
        ) as call:
            self.assertEqual(preview.preview(options, [loc], json.loads(policy)), result)
        call.assert_called_once_with(
            [BINARY, "call", f"--root={self.root}", "--as=person:mira"], "read",
            dict(vault="team/survey", note=note, lines=[6, 6], verbosity="detailed"),
        )
        expected = '["Wait for \\"Sørvágur\\""]'.encode()
        self.assertEqual(result["payload"].encode(), expected)
        self.assertEqual(result["bytes"], len(expected))
        self.assertEqual(self.release([loc], json.loads(policy)["allow"], result["receipt"]), expected)
        self.assertEqual(raw, self.invoke(*args))
        shutil.rmtree(self.root / "index")
        subprocess.check_output(sync, env=self.env)
        self.assertEqual(raw, self.invoke(*args))
        self.assertEqual(self.release([loc], json.loads(policy)["allow"], result["receipt"]), expected)

    def test_only_explicit_refs_in_order_under_agent_chain(self):
        with (self.root / "exograph.toml").open("a") as config:
            config.write('\n[agents.reader]\nkind = "ai"\nowner = "person:mira"\n')
        self.caller[3:] = ["agent:reader", "--for", "person:mira"]
        old = self.location(16)
        load_test = "Load test the sync with 500 queued counts"
        allowed = [dict(loc=old, quote=load_test), *self.allow]
        one = self.preview([self.loc], allowed)
        self.assertEqual(json.loads(one["payload"]), [NEXT])
        self.assertEqual(self.release([self.loc], allowed, one["receipt"]), one["payload"].encode())
        both = self.preview([self.loc, old], allowed)
        self.release([self.loc, old], allowed, both["receipt"], error="replaced")
        self.assertEqual(json.loads(both["payload"]), [NEXT, load_test])
        self.assertEqual(both["payload"].encode(), f'["{NEXT}","{load_test}"]'.encode())
        reordered = self.preview([old, self.loc], allowed, check=both["receipt"], code=1)
        self.assertEqual(reordered["status"], "approval_mismatch")
        self.caller[-1] = "person:jonas"
        self.assertEqual(self.preview([self.loc], allowed, code=1)["status"], "unavailable")

    def test_changed_scope_and_revision(self):
        digest = self.preview([self.loc], self.allow)["receipt"]
        redirected = json.dumps(dict(destination="other", allow=self.allow))
        raw = self.invoke([self.loc], redirected, "--destination", "other", "--check", digest, code=1)
        self.assertEqual(json.loads(raw), dict(status="approval_mismatch", bytes=0, payload=""))
        wrong = self.preview([self.loc], self.allow, dest="other", check=digest, code=1)
        self.assertEqual(wrong["status"], "wrong_destination")
        self.assertNotIn("Rehearse", json.dumps(wrong))
        for refs, allowed in (
            ([self.loc, self.location(16)], self.allow),
            ([self.loc], [dict(loc=self.loc, quote="Rehearse")]),
        ):
            result = self.preview(refs, allowed, check=digest, code=1)
            self.assertEqual(result["status"], "approval_mismatch")
            self.assertNotIn("Rehearse", json.dumps(result))
        self.caller[-1] = "person:jonas"
        other = self.preview([self.loc], self.allow, check=digest, code=1)
        self.assertEqual(other["status"], "approval_mismatch")
        self.caller[-1] = "person:mira"
        with (self.team / "projects/tern.md").open("a") as note:
            note.write("\nChanged elsewhere\n")
        self.assertEqual(self.preview([self.loc], self.allow, code=1)["status"], "changed")
        stale = self.preview([self.loc], self.allow, check=digest, code=1)
        self.assertEqual(stale["status"], "changed")
        fresh = self.preview([self.location(20)], self.allow, code=1)
        self.assertEqual(fresh["status"], "withheld")

    def test_only_one_scoped_read_and_no_fallback(self):
        policy = dict(destination=DEST, allow=self.allow)
        args = argparse.Namespace(binary=BINARY, root=self.root, actor="person:mira",
                                  owners=[], destination=DEST, check=None)
        refs = [self.loc, self.location(16)]
        command = [BINARY, "call", f"--root={self.root}", "--as=person:mira"]
        query = dict(vault="team/survey", note="projects/tern.md", lines=[20, 20], verbosity="detailed")
        with patch.dict(os.environ, self.env, clear=True):
            read = preview.verify.call(command, "read", query)
        for body, expected in (
            (read, "preview"),
            (dict(read, truncated=True), "unavailable"),
            (dict(read, loc=dict(read["loc"], note="other.md")), "unavailable"),
            (dict(read, lines=[]), "unavailable"),
        ):
            with patch.object(preview.verify, "call", return_value=body) as call:
                report = preview.preview(args, refs, policy)
                self.assertEqual(report["status"], expected)
                call.assert_called_once_with(command, "read", query)

    def test_missing_and_revoked_are_indistinguishable(self):
        self.caller[-1] = "person:jonas"
        digest = self.preview([self.loc], self.allow)["receipt"]
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace('teams = ["survey"]', 'teams = []'))
        denied = self.preview([self.loc], self.allow, check=digest, code=1)
        self.assertEqual(denied["status"], "unavailable")
        (self.team / "projects/tern.md").unlink()
        shutil.copyfile(FIXTURE / "exograph.toml", config)
        self.assertEqual(denied, self.preview([self.loc], self.allow, check=digest, code=1))

    def test_no_permitted_evidence_or_bad_quote(self):
        for refs in ([], [self.loc]):
            self.assertEqual(self.preview(refs, [], code=1)["status"], "withheld")
        wrong = self.preview([self.loc], self.allow, dest="wrong", code=1)
        self.assertEqual(wrong["status"], "wrong_destination")
        bad = self.preview([self.loc], [dict(loc=self.loc, quote="Load test")], code=1)
        self.assertEqual(bad["status"], "quote_mismatch")
        absent = dict(self.loc, note="missing.md")
        partial = self.preview([self.loc, absent], self.allow + [dict(loc=absent, quote=NEXT)], code=1)
        self.assertEqual(partial["status"], "unavailable")

    def test_malformed_inputs_do_not_echo(self):
        valid = json.dumps(dict(destination=DEST, allow=self.allow))
        for refs, policy in (
            ([dict(self.loc, note="../canary.md")], valid),
            ([dict(self.loc, lines=[True, True])], valid),
            ([self.loc, self.loc], valid),
            ([self.loc], '{"destination":"canary","allow":[],"allow":[]}'),
            ([self.loc], json.dumps(dict(destination=DEST, allow=self.allow * 2))),
            ([self.loc], json.dumps(dict(destination=DEST, allow=[
                dict(loc=self.loc, quote="src:[[canary]]")
            ]))),
        ):
            raw = self.invoke(refs, policy, "--destination", DEST, code=2)
            self.assertNotIn(b"canary", raw)
            self.assertEqual(json.loads(raw)["status"], "invalid_input")


if __name__ == "__main__":
    unittest.main()
