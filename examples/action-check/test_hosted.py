"""Run the Juniper handoff across two credential-bound clients."""

from datetime import date
import http.client
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_action_check import BINARY, CASE, HERE, SCOPE, VAULT, handoff
import action_check
import hosted_check

with patch.object(sys, "path", [str(HERE.parent / "hosted-smoke"), *sys.path]):
    from local_root import LocalRoot
    from mcp_http import Client
    from test_smoke import Case, Proxy

WRITER = "person:alice > agent:claude-code"
READER = "person:bob > agent:codex"
MISSING = action_check.unavailable()


class HostedFixture(Case):
    def setUp(self):
        self.server = server = LocalRoot(str(BINARY))
        self.addCleanup(server.remove)
        env = patch.dict(os.environ, dict(server.env, GIT_CONFIG_NOSYSTEM="1",
                                         GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.test"),
                         clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(server.root)
        self.case = json.loads((CASE / "case.json").read_text())
        self.case["people"]["bob"] = {"teams": ["juniper"]}
        self.case["agents"]["codex"]["owner"] = "person:bob"
        handoff.start(BINARY, self.root, self.case)
        self.writer_token, self.token = server.issue(WRITER), server.issue(READER)
        endpoint = server.serve()
        self.url = "http://" + endpoint.authority + endpoint.path
        self.writer = Client("writer", endpoint, self.writer_token, 10)
        self.writer.initialize()
        self.addCleanup(lambda: self.writer.close() if self.writer.session else None)
        first = self.case["sessions"][0]["writes"][0]
        self.note = first["note"]
        self.append(first, first["lines"][0])
        self.loc = self.read(self.note)["lines"][0]["loc"]
        self.source = self.read(self.case["sources"][0]["path"])["loc"]
        self.packet = dict(server=self.url, organisation=self.case["organisation"],
                           scope=SCOPE, evidence=[self.loc, self.source])

    def append(self, write, line):
        obs = {key: line[key] for key in ("category", "text", "date", "provenance", "sources")}
        return self.writer.tool("note_append", dict(vault=VAULT, note=write["note"], title=write["title"],
                                                    type="decision", observations=[obs]))

    def read(self, path):
        return self.writer.tool("read", dict(vault=VAULT, note=path, verbosity="detailed"))

    def files(self):
        # The hosted commit timer owns Git metadata. Include write logs and credentials.
        return {p: p.read_bytes() for p in self.root.rglob("*")
                if p.is_file() and ".git" not in p.parts
                and p.relative_to(self.root).parts[0] in ("vaults", "credentials", "exograph.toml")}

    def hosted(self, code, token=None, extra=()):
        before = self.files()
        result = subprocess.run([sys.executable, HERE / "hosted_check.py", "--server", self.url,
                                 "--expect", READER, "--vault", VAULT, "--scope", SCOPE, *extra],
                                input=json.dumps(self.packet), capture_output=True, text=True, timeout=15,
                                env=dict(os.environ, EXOGRAPH_TOKEN=token or self.token))
        self.assertEqual(self.files(), before)
        for secret in self.token, self.writer_token:
            self.assertFalse(secret in result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, code, result.stdout)
        return json.loads(result.stdout)

    def local(self):
        packet = {k: v for k, v in self.packet.items() if k not in ("server", "organisation")}
        return action_check.check(packet, root=self.root, binary=BINARY, actor="agent:codex",
                                  principals=["person:bob"], vault=VAULT, scope=SCOPE)

    def correct_launch(self):
        correction = self.case["sessions"][-1]["writes"][0]["lines"][0]
        text = correction["text"].replace("{replaces}", f"[[Juniper launch#^{self.loc['line_id']}]]")
        return self.append(dict(note="changes.md", title="Changes"), dict(correction, text=text))

    def tls_proxy(self):
        # The smoke proxy opens a persistent upstream connection for each request.
        connection = http.client.HTTPConnection

        def upstream(*args):
            conn = connection(*args)
            self.addCleanup(conn.close)
            return conn

        connections = patch.object(http.client, "HTTPConnection", upstream)
        connections.start()
        self.addCleanup(connections.stop)
        proxy = Proxy(self.pair, self.writer.endpoint)
        self.addCleanup(proxy.server_close)
        self.addCleanup(proxy.shutdown)
        self.packet["server"] = self.url = proxy.url
        return proxy


class Shared(HostedFixture):
    def test_current(self):
        self.assertEqual(self.local()["status"], "proceed")
        self.assertEqual(self.hosted(0), self.local())
        self.assertEqual(self.hosted(2, self.writer_token), MISSING)
        ack = self.correct_launch()
        self.assertEqual(self.read(self.note)["loc"]["checksum"], self.loc["checksum"])
        result = self.hosted(1)
        self.assertEqual(result, self.local())
        change, = result["changes"]
        self.assertEqual(change["superseded_by"][0]["line_id"], ack["written"][0]["line_id"])
        self.assertNotIn("Friday", json.dumps(result))

        self.packet["evidence"].append(dict(self.source, note="sources/missing.md"))
        self.assertEqual(self.local(), MISSING)
        self.assertEqual(self.hosted(2), MISSING)
        self.packet["evidence"].pop()
        self.case["people"]["bob"]["teams"] = []
        (self.root / "exograph.toml").write_text(handoff.config(self.case))
        self.assertEqual(self.local(), MISSING)
        self.assertEqual(self.hosted(2), MISSING)

    def test_revoked_token_never_uses_local_access(self):
        self.assertEqual(self.hosted(0)["status"], "proceed")
        subprocess.run([BINARY, "credential", "revoke", "--root", self.root, self.token.split("_")[1]],
                       capture_output=True, check=True, timeout=10)
        self.assertEqual(self.local()["status"], "proceed")
        self.assertEqual(self.hosted(2), MISSING)
        self.assertEqual(self.hosted(2, extra=["--token", "invalid-secret"]), MISSING)

    def test_unresolved_code_anchor(self):
        original = self.case["sessions"][0]["writes"][0]["lines"][0]
        text = "See code://github.com/acme/payments/src/price.rs@" + "a" * 40
        self.append(dict(note="drift.md", title="Drift"), dict(original, text=text))
        body = self.read("drift.md")
        line, = body["lines"]
        self.assertEqual(body["drift"], line["anchors"])
        self.assertEqual(body["drift"][0]["drift"], "unresolved")
        self.packet["evidence"] = [line["loc"]]
        result = self.hosted(1)
        self.assertEqual(result, self.local())
        self.assertEqual(result["changes"][0]["reasons"], ["drift"])

    def test_expiry_and_unrelated_edit(self):
        unrelated = self.case["sessions"][0]["writes"][0]["lines"][2]
        self.append(dict(note="spruce.md", title="Spruce"), unrelated)
        self.assertEqual(self.hosted(0), self.local())
        self.packet["expires"] = date.today().isoformat()
        result = self.hosted(1)
        self.assertEqual(result, self.local())
        self.assertEqual(result["changes"], [{"reasons": ["handoff_expired"]}])

    def test_skipped_files_count_across_readable_vaults_only(self):
        for vault, code in (("person/alice", 0), ("org", 2), (VAULT, 2)):
            with self.subTest(vault=vault):
                skipped = self.root / "vaults" / vault / "skipped.md"
                skipped.parent.mkdir(parents=True, exist_ok=True)
                skipped.symlink_to("absent.md")
                try:
                    answer = self.hosted(code)
                    self.assertEqual(answer, MISSING if code else self.local())
                finally:
                    skipped.unlink()
        self.assertEqual(self.hosted(0), self.local())

    def test_rebuild_keeps_the_pinned_endpoint_and_answer(self):
        proxy = self.tls_proxy()
        os.environ["SSL_CERT_FILE"] = self.certificate
        self.correct_launch()
        before = self.hosted(1)
        self.assertEqual(before, self.local())
        self.writer.close()
        self.server.process.terminate()
        self.assertEqual(self.server.process.wait(timeout=45), 0)
        handoff.rebuild(BINARY, self.root)
        proxy.upstream = self.server.serve()
        self.assertEqual(self.hosted(1), before)
        self.assertEqual(self.local(), before)

    def test_tls_and_only_read_calls(self):
        proxy = self.tls_proxy()
        self.assertEqual(self.hosted(2), MISSING)  # Untrusted test certificate.
        self.assertFalse(proxy.seen)
        os.environ["SSL_CERT_FILE"] = self.certificate
        self.assertEqual(self.hosted(0)["status"], "proceed")
        self.assertTrue(all(s["token"] == self.token for s in proxy.seen))
        calls = [(s["tool"], s["arguments"]) for s in proxy.seen if s["method"] == "tools/call"]
        reads = [("read", action_check.arguments(ref)) for ref in self.packet["evidence"]]
        self.assertEqual(calls, [("status", {}), *reads, *reads, ("status", {})])
        proxy.cut = lambda seen: seen["tool"] == "read"
        self.assertEqual(self.hosted(2), MISSING)
        proxy.seen.clear()
        proxy.answer = lambda _: (307, {"Location": self.url}, self.token.encode())
        self.assertEqual(self.hosted(2), MISSING)
        self.assertEqual(len(proxy.seen), 1)


class Budget(unittest.TestCase):
    def test_posts_share_the_deadline(self):
        session = hosted_check.Session(None, None, 10)
        with patch.object(Client, "post") as post, patch("time.monotonic", side_effect=[0, 9, 10]):
            session.post({"method": "initialize"})
            session.post({"method": "notifications/initialized"})
            with self.assertRaises(ValueError):
                session.post({"method": "tools/call"})
        self.assertEqual([call.args[1] for call in post.call_args_list], [10, 1])


class Boundaries(unittest.TestCase):
    def setUp(self):
        self.server = "https://memory.example/mcp"
        self.token = "exg_" + "b" * 12 + "_" + "a" * 64
        self.ref = dict(vault=VAULT, note="plan.md", lines=[4, 4], line_id="a" * 12,
                        checksum="sha256:" + "a" * 64)
        self.line = dict(loc=self.ref, anchors=[], pointers=[], sources=[], valid={"from": "2000"})
        self.body = dict(vaults=[VAULT], text="decision", truncated=False, lines=[self.line],
                         loc={k: v for k, v in self.ref.items() if k != "line_id"}, drift=[])
        self.packet = dict(scope=SCOPE, evidence=[self.ref], server=self.server, organisation="juniper")
        self.access = dict(identity_trust="credential", chain=READER.split(" > "), principal="juniper",
                           vaults=[VAULT], write_vaults=[])
        self.status = dict(server=self.access, vault=dict(skipped=dict(unreadable=0, oversize=0)),
                           totals=dict(behind=0), repos=[])
        client = patch.object(hosted_check, "Session")
        self.client = client.start()
        self.addCleanup(client.stop)

    def check(self, *answers, **options):
        self.client.return_value.tool.side_effect = list(answers) + [AssertionError("unexpected call")]
        args = dict(server=self.server, scope=SCOPE, vault=VAULT, expect=READER, token=self.token)
        return hosted_check.check(self.packet, **{**args, **options})

    def test_no_connection_on_mismatch(self):
        with patch("subprocess.run") as run:
            result = action_check.check(self.packet, root="root", actor="person:bob", scope=SCOPE, vault=VAULT)
            self.assertEqual(result, MISSING)
            run.assert_not_called()
        for key in ("server", "organisation"):
            value = self.packet.pop(key)
            self.assertEqual(self.check(), MISSING)
            self.packet[key] = value
        for key in ("token", "root", "expect"):
            self.packet[key] = "untrusted"
            self.assertEqual(self.check(), MISSING)
            del self.packet[key]
        for options in (dict(server="https://elsewhere.example/mcp"), dict(vault="org"),
                        dict(scope="other"), dict(token=""), dict(token=self.token + "\r\n")):
            self.assertEqual(self.check(**options), MISSING)
        loopback = f"http://[{ipaddress.IPv6Address(1)}]"
        self.assertIsNone(hosted_check.destination(loopback + ":8080/mcp").tls)
        for server in ("http://localhost:8080/mcp", loopback + "/mcp",
                       "http://memory.example/mcp", "https://user@memory.example/mcp",
                       "https://memory.example/mcp?token=secret", "https://memory.example/other"):
            self.packet["server"] = server
            self.assertEqual(self.check(server=server), MISSING)
        self.packet["server"] = self.server
        self.packet["evidence"].append(dict(self.ref, lines=[5, 5], checksum="sha256:" + "b" * 64))
        self.assertEqual(self.check(), MISSING)
        self.client.assert_not_called()

    def test_drift_summary_if_present_must_match(self):
        anchors = [{"drift": "gone"}]
        line = dict(self.line, anchors=anchors, sources=[{"resolved": False}])
        body = dict(self.body, lines=[line])
        self.assertEqual(self.check(self.status, body, body, self.status), MISSING)
        del body["drift"]
        for reply in (body, dict(body, drift=anchors)):
            result = self.check(self.status, reply, reply, self.status)
            self.assertEqual(result["changes"][0]["reasons"], ["unresolved", "drift"])

    def test_access_and_incomplete_reads(self):
        for changed in (dict(identity_trust="local"), dict(chain=WRITER.split(" > ")),
                        dict(principal="other"), dict(vaults=["org"])):
            self.assertEqual(self.check(dict(self.status, server=dict(self.access, **changed))), MISSING)
        skipped = dict(self.status, vault=dict(skipped=dict(unreadable=1, oversize=0)))
        self.assertEqual(self.check(skipped), MISSING)
        for change in (dict(truncated=True), dict(partial=[{}]), dict(vaults=["org"]),
                       dict(lines=[dict(self.line, cut=True)]), dict(lines=[]),
                       dict(lines=[dict(self.line, sources={})]), dict(next=[5, 5])):
            bad = dict(self.body, **change)
            self.assertEqual(self.check(self.status, bad, bad, self.status), MISSING)
        changed = dict(self.status, server=dict(self.access, vaults=[VAULT, "org"]))
        self.assertEqual(self.check(self.status, self.body, self.body, changed), MISSING)

    def test_stale_code_index_cannot_confirm_an_anchor(self):
        anchor = dict(anchor="code://github.com/acme/app/a.rs@" + "a" * 40, drift="none",
                      basis="blob", line=4)
        anchored = dict(self.body, lines=[dict(self.line, anchors=[anchor])])
        self.assertEqual(self.check(self.status, anchored, anchored, self.status)["status"], "proceed")
        for stale in (dict(self.status, totals=dict(behind=1)),
                      dict(self.status, repos=[dict(repo="github.com/acme/app", sync_error={})])):
            self.assertEqual(self.check(stale, anchored, anchored, self.status), MISSING)
            self.assertEqual(self.check(self.status, anchored, anchored, stale), MISSING)
            self.assertEqual(self.check(stale, self.body, self.body, stale)["status"], "proceed")

    def test_revisions_and_replacements(self):
        def replaced(by):
            return dict(self.body, lines=[dict(self.line, superseded_by=[by])],
                        superseded=[dict(line=4, by=[by])])

        later = dict(self.ref, note="later.md")
        self.assertEqual(self.check(self.status, self.body, replaced(later), self.status), MISSING)
        for by in (dict(self.ref, checksum="sha256:" + "b" * 64),
                   dict(later, vault="org"), dict(later, note=self.token + ".md")):
            bad = replaced(by)
            self.assertEqual(self.check(self.status, bad, bad, self.status), MISSING)
        new = "sha256:" + "c" * 64
        revised = dict(self.body, loc=dict(self.body["loc"], checksum=new),
                       lines=[dict(self.line, loc=dict(self.ref, checksum=new))])
        self.assertEqual(self.check(self.status, self.body, revised, self.status), MISSING)
        result = self.check(self.status, revised, revised, self.status)
        self.assertEqual(result["changes"], [dict(ref=self.ref, checksum=new, reasons=["revision"])])


if __name__ == "__main__":
    unittest.main()
