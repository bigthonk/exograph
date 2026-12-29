"""Offline end-to-end tests. Set EXOGRAPH to the portable Rust executable."""

import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "current-answer"))
from fixture_root import FIXTURE, fixture_root
from tool_client import Session

BINARY = os.environ.get("EXOGRAPH", "exograph")
# Python strips U+001C as whitespace. Exograph preserves it. Windows forbids it in paths.
COURIER = "courier.md" if os.name == "nt" else "\x1cdesk.md"
ALICE = ("--as", "person:alice")
BOB = ("--as", "person:bob")
INIT = {"protocolVersion": "2025-06-18", "clientInfo": {"name": "test", "version": "1"},
        "capabilities": {}}


def seed(source):
    shutil.copytree(FIXTURE, source)
    private = source / "vaults/person/alice"
    private.mkdir(parents=True)
    (private / "ledger.md").write_text(
        "# Ledger\n\n- [decision] Reserve cobalt for winter #stated (by:alice 2026-01-01) (2026-01-01)\n",
        encoding="utf-8")

    (source / "vaults/org" / COURIER).write_text(
        "# Courier\n\n- [decision] Parcels go via rail #stated (by:alice 2026-01-01) (2026-01-01)\n",
        encoding="utf-8")

    # A real pinned line whose bytes differ at the indexed head.
    repo = source.parent / "desk"
    repo.mkdir(parents=True)

    # Hooks may set GIT_DIR, GIT_INDEX_FILE and other paths to the caller's checkout.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    hooks = source.parent / "empty-hooks"
    hooks.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=Test", "-c",
                                        "user.email=test@example.test", "-c",
                                        f"core.hooksPath={hooks}", "-c", "core.fsmonitor=false", *args],
                                       cwd=repo, env=env, text=True).strip()

    git("init", "-q", "-b", "main")
    (repo / "schedule").write_text("Monday\n", encoding="utf-8")
    (repo / "route").write_text("North\n", encoding="utf-8")
    git("add", "schedule", "route")
    git("commit", "--no-gpg-sign", "-qm", "Monday")
    pin = git("rev-parse", "HEAD")
    (repo / "schedule").write_text("Friday\n", encoding="utf-8")
    git("rm", "-q", "route")
    git("commit", "--no-gpg-sign", "-qam", "Friday")
    git("clone", "-q", "--bare", ".", source / "mirrors/example.test/team/desk.git")
    with (source / "exograph.toml").open("a", encoding="utf-8") as config:
        config.write('\n[agents.helper]\nkind = "ai"\nowner = "person:alice"\n'
                     '\n[agents.limited]\nkind = "ai"\nowner = "person:alice"\nceiling = ["org"]\n'
                     '\n[[repo]]\nid = "example.test/team/desk"\n'
                     f'url = {json.dumps(str(repo), ensure_ascii=False)}\nrefs = ["main"]\n')
    (source / "vaults/org/desk.md").write_text(
        f"# Desk\n\n- [decision] Dispatch on Monday code://example.test/team/desk/schedule#L1@{pin} "
        "#stated (by:alice 2026-01-01) (2026-01-01)\n"
        f"- [decision] Deliver north code://example.test/team/desk/route#L1@{pin} "
        "#stated (by:alice 2026-01-01) (2026-01-01)\n", encoding="utf-8")
    (source / "vaults/org/overflow.md").write_text(
        "# Queue\n\n" + "".join(f"- [rule] Queue item {i} #stated (2026-01-01)\n"
                                for i in range(201)), encoding="utf-8")


class Resolve(unittest.TestCase):
    SERVER = HERE / "server.py"

    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        source = Path(work.name) / "fixture"
        external = Path(work.name) / "outside-index"
        with patch.dict(os.environ, GIT_INDEX_FILE=str(external)):
            seed(source)
        if external.exists():
            raise AssertionError("fixture wrote an external Git index")
        root = fixture_root(BINARY, source)
        cls.root = root.__enter__()
        cls.addClassCleanup(root.__exit__, None, None, None)

    def exchange(self, frames, who=ALICE, root=None, binary=BINARY):
        data = "".join(json.dumps(dict(frame, jsonrpc="2.0")) + "\n" for frame in frames)
        output = subprocess.check_output(
            [sys.executable, self.SERVER, "--root", root or self.root, "--binary", binary, *who],
            input=data, text=True, timeout=60)
        return [json.loads(line) for line in output.splitlines()]

    def test_interactive(self):
        # Keep stdin open while reading, as a client waiting for each reply would.
        # Run Python as the backend. It opens the script named "serve" and stalls.
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        release = Path(work.name, "release")
        Path(work.name, "serve").write_text(
            "import os, time\n"
            "with open('started', 'a') as f: f.write('x')\n"
            "for _ in range(500):\n"
            "    if os.path.exists('release'): break\n"
            "    time.sleep(0.01)\n", encoding="utf-8")
        with subprocess.Popen([sys.executable, self.SERVER, "--root", self.root,
                               "--binary", sys.executable, *ALICE], cwd=work.name, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as child:
            timeout = threading.Timer(30, child.kill)
            timeout.start()

            def send(**frame):
                print(json.dumps(dict(frame, jsonrpc="2.0")), file=child.stdin, flush=True)

            try:
                send(id=1, method="initialize", params=INIT)
                self.assertEqual(json.loads(child.stdout.readline())["id"], 1)
                send(method="notifications/initialized")
                send(id=2, method="tools/list")
                self.assertEqual(json.loads(child.stdout.readline())["result"]["tools"][0]["name"],
                                 "resolve")
                params = {"name": "resolve", "arguments": {"query": "rota"}}
                for ident in range(3, 12):
                    send(id=ident, method="tools/call", params=params)
                send(id=12, method="ping")
                busy = json.loads(child.stdout.readline())
                self.assertEqual((busy["id"], busy["error"]["code"]), (11, -32000))
                self.assertEqual(json.loads(child.stdout.readline()),
                                 {"jsonrpc": "2.0", "id": 12, "result": {}})
                send(method="notifications/cancelled", params={"requestId": 10})
                send(id=13, method="tools/call", params=params)
                send(id=14, method="ping")
                self.assertEqual(json.loads(child.stdout.readline())["id"], 14)
                release.touch()
                for ident in (*range(3, 10), 13):
                    failed = json.loads(child.stdout.readline())
                    self.assertEqual(failed["id"], ident)
                    self.assertEqual(failed["result"]["structuredContent"]["state"], "unknown")
                send(id=15, method="tools/call", params=params)
                self.assertEqual(json.loads(child.stdout.readline())["id"], 15)
                # Eight accepted initially, one cancelled, two added. No hidden reads.
                self.assertEqual(Path(work.name, "started").read_text(), "x" * 9)
            finally:
                release.touch()
                timeout.cancel()

    def test_handshake(self):
        frames = [{"id": 0, "method": "ping", "params": {"x": float("nan")}},
                  {"id": 1, "method": "initialize"},
                  {"method": "notifications/initialized"},
                  {"id": 2, "method": "tools/list"},
                  {"id": 3, "method": "initialize", "params": INIT},
                  {"id": 4, "method": "tools/list"},
                  {"method": "notifications/initialized"},
                  {"id": 5, "method": "tools/list"}]
        replies = self.exchange(frames)
        self.assertEqual([r.get("error", {}).get("code") for r in replies],
                         [-32700, -32602, -32002, None, -32002, None])

    def request(self, *calls, who=ALICE, root=None, binary=BINARY):
        frames = [{"id": 0, "method": "initialize", "params": INIT},
                  {"method": "notifications/initialized"}, {"id": "list", "method": "tools/list"}]
        frames.extend({"id": i, "method": "tools/call", "params": params}
                      for i, params in enumerate(calls, 1))
        replies = self.exchange(frames, who, root, binary)
        self.assertEqual([r["id"] for r in replies], [0, "list", *range(1, len(calls) + 1)])
        self.assertTrue(all(r["jsonrpc"] == "2.0" for r in replies))
        self.assertIn("tools", replies[0]["result"]["capabilities"])
        tool, = replies[1]["result"]["tools"]
        self.assertEqual(tool["name"], "resolve")
        self.assertTrue(tool["annotations"]["readOnlyHint"])
        self.assertEqual(set(tool["inputSchema"]["properties"]), {"query", "project", "vault", "day"})
        return replies[2:]

    def ask(self, query, *, who=ALICE, root=None, binary=BINARY, **args):
        reply, = self.request({"name": "resolve", "arguments": dict(args, query=query)},
                              who=who, root=root, binary=binary)
        result = reply["result"]
        answer = result["structuredContent"]
        self.assertEqual(json.loads(result["content"][0]["text"]), answer)
        self.assertTrue(answer["summary"])
        self.assertIn("grants no approval", answer["guidance"])
        return answer

    def test_eval_pager(self):
        with fixture_root(BINARY, HERE.parents[1] / "eval/current/root") as root:
            who = ("--as", "agent:reader", "--for", "person:alex")
            with Session(BINARY, root, who) as server:
                tools = server._request("tools/list", {})["tools"]
                self.assertEqual(len(tools), 8)
                self.assertNotIn("resolve", [t["name"] for t in tools])
            a = self.ask("pager", root=root, who=who, day="2026-03-01")
            self.assertEqual(a["state"], "current")
            first, second = a["previous"]
            last, = a["current"]
            self.assertEqual((last["note"], last["line"]), ("revisions.md", 10))
            self.assertIn("control room", last["quote"])
            self.assertEqual(last["replaces"], [second["id"]])
            self.assertEqual(second["replaces"], [first["id"]])

    def test_renamed_handover(self):
        args = dict(query="support rota", project="On-call", vault="org")
        earlier, later = self.request(*[{"name": "resolve", "arguments": dict(args, day=day)}
                                        for day in ("2026-11-30", "2026-12-01")])
        old = earlier["result"]["structuredContent"]["current"][0]
        a = later["result"]["structuredContent"]
        self.assertEqual(a["state"], "current")
        line, = a["current"]
        self.assertIn("Tuesday", old["quote"])
        self.assertIn("Thursday", line["quote"])
        self.assertEqual(line["by"]["actor"], "person:bob")
        self.assertEqual(line["from"], "2026-12-01")
        self.assertEqual(line["replaces"], [old["id"]])
        self.assertEqual(a["previous"][0]["replaced_by"], [line["id"]])
        self.assertEqual(line["sources"][0]["file"]["note"], "sources/weekly-2026-12-01.md")

    def test_evidence(self):
        a = self.ask("badge records", day="2026-12-10")
        self.assertIn("No source", a["summary"])
        self.assertFalse(a["current"][0]["has_source"])
        self.assertEqual(a["current"][0]["sources"][0]["target"], "Badge handbook")
        a = self.ask("dispatch", day="2026-12-10")
        self.assertEqual(a["state"], "current")
        self.assertEqual(a["current"][0]["anchors"][0]["drift"], "changed")
        self.assertIn("does not revoke", a["guidance"])
        a = self.ask("deliver north", day="2026-12-10")
        self.assertEqual(a["state"], "current")
        self.assertEqual(a["current"][0]["anchors"][0]["drift"], "gone")
        self.assertNotIn("readable", a["summary"])
        a = self.ask("September outage", day="2026-12-10")
        self.assertEqual(a["state"], "unknown")
        self.assertEqual(a["unconfirmed"][0]["provenance"], "inferred")

    def test_project_and_vault(self):
        exact = self.ask("parcels", project=COURIER, day="2026-12-10")
        self.assertEqual(exact["current"][0]["note"], COURIER)
        args = dict(project="Launch", day="2026-12-10")
        self.assertEqual(self.ask("launch date", **args)["state"], "unknown")
        a = self.ask("launch date", vault="team/harbor", **args)
        self.assertEqual(a["state"], "current")
        self.assertIn("2 March", a["current"][0]["quote"])
        self.assertNotIn("14 January", json.dumps(a))
        self.assertEqual(self.ask("support rota", project="Hosting", day="2026-12-10")["state"],
                         "unknown")

    def test_dispute_and_expiry(self):
        a = self.ask("Build artefacts", day="2026-10-08")
        self.assertEqual(a["state"], "disputed")
        first, second = a["current"]
        self.assertIn(first["id"], second["contradicts"])
        a = self.ask("north garage", day="2026-12-10")
        self.assertEqual(a["state"], "previous")
        self.assertEqual(a["previous"][0]["to"], "2026-11-15")

    def test_delegation(self):
        scout = ("--as", "agent:scout")
        limited = ("--as", "agent:limited", "--for", "person:alice")
        delegated = (*scout, "--for", "person:alice")
        for who in (delegated, (*delegated, "--for", "agent:helper")):
            private = self.ask("cobalt", who=who, day="2026-12-10")
            self.assertEqual(private["state"], "current")
            self.assertIn("winter", private["current"][0]["quote"])
        for who in (scout, limited, (*scout, "--for", "person:alice", "--for", "agent:limited")):
            self.assertEqual(self.ask("support rota", who=who, day="2026-12-10")["state"], "current")
            answer = self.ask("cobalt", who=who, day="2026-12-10")
            self.assertEqual(answer["state"], "unknown")
            self.assertNotIn("winter", json.dumps(answer))

    def test_visibility(self):
        shared = self.ask("support rota", who=BOB, day="2026-12-10")
        self.assertEqual(shared["state"], "current")
        self.assertIn("Thursday", shared["current"][0]["quote"])
        absent = self.ask("cobalt", who=BOB, day="2026-12-10", vault="person/nobody")
        a = self.ask("cobalt", day="2026-12-10")
        self.assertIn("winter", a["current"][0]["quote"])
        self.assertEqual(self.ask("cobalt", vault="person/alice", day="2026-12-10"), a)
        org = self.ask("cobalt", vault="org", day="2026-12-10")
        self.assertEqual(org["state"], "unknown")
        self.assertNotIn("winter", json.dumps(org))
        for scope in ({}, {"vault": "person/alice"}, {"project": "Ledger"}):
            b = self.ask("cobalt", who=BOB, day="2026-12-10", **scope)
            self.assertEqual(b["state"], "unknown")
            if "vault" in scope:
                self.assertEqual(b, absent)
            for hidden in ("winter", "ledger.md", "person/alice", a["current"][0]["checksum"]):
                self.assertNotIn(hidden, json.dumps(b))

    def test_incomplete(self):
        for a in (self.ask("queue", day="2026-12-10"), self.ask("support rota", binary="")):
            self.assertEqual((a["state"], a["reason"], a["current"]), ("unknown", "incomplete", []))

    def test_invalid_then_valid(self):
        invalid = [{}, {"query": 42}, {"query": " "}, {"query": "rota", "day": "2026-02-29"},
                   {"query": "rota", "vault": "*"}, {"query": "rota", "project": None}]
        invalid.extend({"query": "rota", name: "other"} for name in ("root", "as", "for", "binary"))
        calls = [{"name": "resolve", "arguments": args} for args in invalid]
        calls.append({"name": "note_append", "arguments": {}})
        before = datetime.date.today().isoformat()
        replies = self.request(*calls, {"name": "resolve", "arguments": {"query": "absent"}})
        for reply in replies[:-1]:
            self.assertEqual(reply["error"]["code"], -32602)
        self.assertIn(replies[-1]["result"]["structuredContent"]["on"],
                      (before, datetime.date.today().isoformat()))


if __name__ == "__main__":
    unittest.main()
