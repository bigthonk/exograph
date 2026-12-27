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

    def test_export_1(self):
        refs = [self.location(16), self.loc]
        result = self.preview(refs, self.allow)
        self.assertEqual(result["payload"], json.dumps([NEXT]))
        self.assertEqual(result["included"], [2])
        self.assertEqual(result["omitted"], {"unapproved": [1]})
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
        self.assertEqual(raw, self.invoke(*args))
        shutil.rmtree(self.root / "index")
        subprocess.check_output(sync, env=self.env)
        self.assertEqual(raw, self.invoke(*args))

    def test_only_explicit_refs_in_order_under_agent_chain(self):
        with (self.root / "exograph.toml").open("a") as config:
            config.write('\n[agents.reader]\nkind = "ai"\nowner = "person:mira"\n')
        self.caller[3:] = ["agent:reader", "--for", "person:mira"]
        old = self.location(16)
        load_test = "Load test the sync with 500 queued counts"
        allowed = [dict(loc=old, quote=load_test), *self.allow]
        one = self.preview([self.loc], allowed)
        self.assertEqual(json.loads(one["payload"]), [NEXT])
        both = self.preview([self.loc, old], allowed)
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
