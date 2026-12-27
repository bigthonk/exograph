"""Exercise the companion over stdio while a separate hosted writer stays open."""

from datetime import date
import json
import os
import select
import subprocess
import sys
import unittest

import action_check
from test_hosted import BINARY, HERE, READER, SCOPE, VAULT, HostedFixture

INIT = {"protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "handoff-test", "version": "1"}}
STOP = {"status": "unavailable", "changes": [], "reason": "cannot_verify"}


class Companion(HostedFixture):
    def setUp(self):
        super().setUp()
        self.proxy = self.tls_proxy()
        self.args = dict(action=SCOPE, handoff=self.packet)
        self.proc = subprocess.Popen(
            [sys.executable, HERE / "server.py", "--server", self.url, "--expect", READER,
             "--vault", VAULT, "--scope", SCOPE],
            env=dict(os.environ, EXOGRAPH_TOKEN=self.token, SSL_CERT_FILE=self.certificate),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.close)
        self.number = 0

    def close(self):
        try:
            out, err = self.proc.communicate(timeout=15)
            self.assertEqual(self.proc.returncode, 0)
            self.assertFalse(out or err)
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.communicate()

    def request(self, method, params=None, notify=False):
        msg = dict(jsonrpc="2.0", method=method)
        if params is not None:
            msg["params"] = params
        if not notify:
            self.number += 1
            msg["id"] = str(self.number)
        self.proc.stdin.write(json.dumps(msg).encode() + b"\n")
        self.proc.stdin.flush()
        if notify:
            return
        self.assertTrue(select.select([self.proc.stdout], [], [], 15)[0])
        line = self.proc.stdout.readline()
        self.assertTrue(line)
        for token in self.token, self.writer_token:
            self.assertFalse(token.encode() in line)
        reply = json.loads(line)
        self.assertEqual(reply["jsonrpc"], "2.0")
        self.assertEqual(reply["id"], msg["id"])
        return reply

    def initialize(self):
        result = self.request("initialize", INIT)["result"]
        self.assertEqual(result["protocolVersion"], INIT["protocolVersion"])
        self.assertEqual(result["capabilities"], {"tools": {}})
        self.request("notifications/initialized", notify=True)

    def check(self, **args):
        before = self.files()
        reply = self.request("tools/call", dict(name="action_check", arguments={**self.args, **args}))
        self.assertEqual(self.files(), before)
        result = reply["result"]
        block, = result["content"]
        self.assertEqual(block["type"], "text")
        self.assertEqual(json.loads(block["text"]), result["structuredContent"])
        return result["structuredContent"]

    def test_current(self):
        self.initialize()
        self.assertEqual(self.check(), dict(status="proceed", action=SCOPE, changes=[],
                                            revisions=self.packet["evidence"]))
        ack = self.correct_launch()
        self.assertEqual(self.read(self.note)["loc"]["checksum"], self.loc["checksum"])
        answer = self.check()
        self.assertEqual(answer["status"], "review")
        self.assertEqual(answer["action"], SCOPE)
        self.assertEqual(answer["revisions"], self.packet["evidence"])
        change, = answer["changes"]
        self.assertEqual(change["ref"], self.loc)
        self.assertIn("superseded", change["reasons"])
        replacement, = change["superseded_by"]
        self.assertEqual(replacement, self.read("changes.md")["lines"][0]["loc"])
        self.assertEqual(replacement["line_id"], ack["written"][0]["line_id"])
        self.assertNotIn("Friday", json.dumps(answer))
        reads = [("read", action_check.arguments(ref)) for ref in self.packet["evidence"]]
        calls = [(s["tool"], s["arguments"]) for s in self.proxy.seen if s["method"] == "tools/call"]
        self.assertEqual(calls, [("status", {}), *reads, *reads, ("status", {})] * 2)
        self.assertTrue(all(s["token"] == self.token for s in self.proxy.seen))

        self.packet["evidence"].append(dict(self.source, note="sources/missing.md"))
        self.assertEqual(self.check(), STOP)  # Withhold even the visible correction.
        self.packet["evidence"].pop()
        subprocess.run([BINARY, "credential", "revoke", "--root", self.root, self.token.split("_")[1]],
                       capture_output=True, check=True, timeout=10)
        self.assertEqual(self.check(), STOP)

    def test_expired_handoff(self):
        self.initialize()
        self.packet["expires"] = date.today().isoformat()
        self.assertEqual(self.check(), dict(status="review", action=SCOPE,
                                            revisions=self.packet["evidence"],
                                            changes=[dict(reasons=["handoff_expired"])]))

    def test_changed_source_and_incomplete_reply(self):
        self.initialize()
        self.packet["evidence"][1] = dict(self.source, checksum="sha256:" + "0" * 64)
        result = self.check()
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["revisions"], [self.loc, self.source])
        self.assertEqual(result["changes"][0]["reasons"], ["revision"])
        self.proxy.cut = lambda seen: seen["tool"] == "read"
        self.assertEqual(self.check(), STOP)

    def test_changed_note_does_not_claim_old_line_at_new_revision(self):
        self.initialize()
        write = self.case["sessions"][0]["writes"][0]
        unrelated = write["lines"][2]
        obs = {key: unrelated[key] for key in ("category", "text", "date", "provenance", "sources")}
        self.writer.tool("note_append", dict(vault=VAULT, note=self.note, observations=[obs],
                                             expected_checksum=self.loc["checksum"]))
        current = self.read(self.note)["loc"]
        self.assertNotEqual(current["checksum"], self.loc["checksum"])
        result = self.check()
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["revisions"], [current, self.source])
        self.assertEqual(result["changes"], [dict(ref=self.loc, checksum=current["checksum"],
                                                  reasons=["revision"])])

    def test_bad_frames_do_not_execute_or_desynchronize(self):
        self.initialize()
        msg = dict(jsonrpc="2.0", id=5, method="tools/call",
                   params=dict(name="action_check", arguments=self.args))
        data = json.dumps(msg).encode()
        duplicate = data.replace(b'"action":', b'"action":"other","action":')
        for line in (duplicate, b" " * 70000 + data, b"\xff", b"[]"):
            self.proc.stdin.write(line + b"\n")
            self.proc.stdin.flush()
            self.assertTrue(select.select([self.proc.stdout], [], [], 15)[0])
            reply = json.loads(self.proc.stdout.readline())
            self.assertIsNone(reply["id"])
            self.assertIn("error", reply)
        self.assertEqual(self.request("ping")["result"], {})
        self.assertFalse(self.proxy.seen)

    def test_only_configured_action_and_reader(self):
        call = dict(name="action_check", arguments=self.args)
        self.assertIn("error", self.request("tools/call", call))
        self.initialize()
        tool, = self.request("tools/list")["result"]["tools"]
        self.assertEqual(tool["name"], "action_check")
        self.assertTrue(tool["annotations"]["readOnlyHint"])
        self.assertEqual(set(tool["inputSchema"]["required"]), {"action", "handoff"})
        self.request("tools/call", call, notify=True)
        self.assertIn("error", self.request("tools/call", dict(call, name="note_append")))
        self.assertEqual(self.request("ping")["result"], {})
        for args in (dict(action="other"), dict(handoff=dict(self.packet, scope="other")),
                     dict(action="other", handoff=dict(self.packet, scope="other")),
                     dict(handoff=dict(self.packet, server="https://elsewhere.example/mcp")),
                     dict(handoff=dict(self.packet, evidence=[dict(self.loc, vault="person/alice")])),
                     dict(handoff=dict(self.packet, evidence=[dict(self.loc, lines=[1, 2])])),
                     dict(handoff=dict(self.packet, evidence=[])),
                     dict(handoff=dict(self.packet, token=self.writer_token)),
                     dict(expect="person:alice"), dict(token=self.writer_token), dict(root="local")):
            self.assertEqual(self.check(**args), STOP)
        self.assertFalse(self.proxy.seen)
        self.assertEqual(self.check(handoff=dict(self.packet, organisation="other")), STOP)
        self.assertFalse(self.proxy.tools("read"))


if __name__ == "__main__":
    unittest.main()
