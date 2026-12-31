"""Exercise the installed client commands with disposable homes and invented notes."""

import contextlib
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

import install

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO / "eval/resolution_cases"), str(REPO / "eval/resolution_cost")]
import oracle
import run
import routes

NAME = "exograph-resolve"
CLIENTS = ("claude-code", "codex")
BINARY = shutil.which(os.environ.get("EXOGRAPH", "exograph"))


class Measured(routes.Session):
    wire_bytes = 0

    def __exit__(self, *exc):
        try:
            super().__exit__(*exc)
        finally:
            self.wire.stream.close()

    def call(self, tool, args):
        result = super().call(tool, args)
        self.wire_bytes += len(self.wire.last)
        return result

    def report(self, label):
        print(f"{label}: {len(self.calls)} calls, "
              f"{sum(routes.size(c['text']) for c in self.calls)} text bytes, "
              f"{self.wire_bytes} wire bytes")


class Installed(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = Path(work.name).resolve() / "reader home"
        self.home.mkdir()
        self.env = dict(HOME=str(self.home), CODEX_HOME=str(self.home / "codex"),
                        CLAUDE_CONFIG_DIR=str(self.home / "claude"),
                        PATH=str(self.home) + os.pathsep + os.environ["PATH"])
        self.config = {"claude-code": self.home / "claude/.claude.json",
                       "codex": self.home / "codex/config.toml"}
        self.root = self.home / "memory"
        shutil.copytree(oracle.ROOT, self.root)
        self.assertIsNotNone(BINARY, "set EXOGRAPH to the portable executable")
        self.binary = self.home / "exograph"
        shutil.copy2(BINARY, self.binary)
        subprocess.run([self.binary, "sync", "--root", self.root, "--no-fetch"],
                       env=self.env, cwd=self.home, check=True, stdout=subprocess.DEVNULL)

    def setup_client(self, client, *args, actor="person:nora", fail=False):
        command = [sys.executable, "-I", HERE / "install.py", client]
        if "--remove" not in args:
            command += ["--root", self.root, "--as", actor, "--source", REPO / "examples"]
        result = subprocess.run(command + list(args), env=self.env, cwd=self.home,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode != 0, fail, result)
        return result.stdout

    def servers(self, client):
        data = self.config[client].read_text(encoding="utf-8")
        if client == "codex":
            return tomllib.loads(data).get("mcp_servers", {})
        return json.loads(data).get("mcpServers", {})

    def ask(self, client, query, day, **kwargs):
        entry = self.servers(client)[NAME]
        command = [entry["command"], *entry["args"]]
        self.assertNotIn(str(REPO), str(command))
        answer, cost = self.exchange(command, query=query, day=day, **kwargs)
        self.assertIn("grants no approval", answer["guidance"])
        self.assertTrue(answer["summary"])
        return answer, cost

    def exchange(self, command, **args):
        init = {"protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "fresh-reader", "version": "1"}}
        frames = [{"id": 1, "method": "initialize", "params": init},
                  {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"},
                  {"id": 3, "method": "tools/call", "params": {"name": "resolve", "arguments": args}}]
        data = b"".join(json.dumps(dict(frame, jsonrpc="2.0")).encode() + b"\n" for frame in frames)
        output = subprocess.check_output(command, env=self.env, cwd=self.home, input=data,
                                         stderr=subprocess.DEVNULL, timeout=60)
        hello, listed, reply = output.splitlines(keepends=True)
        self.assertIn("tools", json.loads(hello)["result"]["capabilities"])
        tools = json.loads(listed)["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["resolve"])
        self.assertTrue(tools[0]["annotations"]["readOnlyHint"])
        body = json.loads(reply)["result"]
        text = body["content"][0]["text"]
        self.assertEqual(json.loads(text), body["structuredContent"])
        return body["structuredContent"], (len(text.encode()), len(reply))

    def test_legacy_receipt_is_only_for_verified_removal(self):
        app = self.home / "old.pyz"
        entry = {"args": ["-I", "-S", str(app)]}
        # Exercise the original four-file layout offline with local stand-in contents.
        files = {name: name.encode() for name in install.LEGACY_FILES}
        self.assertEqual(set(files), set(install.FILES) - {"current-answer/endorsement.py"})
        digests = {name: hashlib.sha256(content).hexdigest() for name, content in files.items()}
        with patch.dict(install.LEGACY_FILES, digests):
            old = install.bundle(entry, files.__getitem__, digests)
            self.assertEqual(install.receipt(app, old, removing=True), entry)
            with self.assertRaisesRegex(ValueError, "older resolver"):
                install.receipt(app, old, removing=False)
            with self.assertRaisesRegex(ValueError, "modified"):
                install.receipt(app, old + b"changed", removing=True)

    def test_lifecycle(self):
        other = {"command": "keep", "args": ["one", "two"]}
        originals = {
            "claude-code": json.dumps({"theme": "dark", "mcpServers": {"exograph": other}}),
            "codex": '# keep me\n[mcp_servers.exograph]\ncommand = "keep"\nargs = ["one","two"]',
        }
        for client, original in originals.items():
            with self.subTest(client=client):
                config = self.config[client]
                config.parent.mkdir()
                config.write_text(original, encoding="utf-8")
                preview = self.setup_client(client)
                self.assertIn(NAME, preview)
                self.assertIn("person:nora", preview)
                self.assertEqual(config.read_text(), original)
                self.assertEqual(list(config.parent.iterdir()), [config])
                self.setup_client(client, "--apply")
                self.assertEqual(self.servers(client)["exograph"], other)
                app = Path(self.servers(client)[NAME]["args"][2])
                saved = config.read_bytes(), app.read_bytes()
                self.setup_client(client, "--apply")
                self.setup_client(client, "--apply", actor="person:omar", fail=True)
                self.setup_client(client, "--remove")
                self.assertEqual(saved, (config.read_bytes(), app.read_bytes()))
                changed = saved[0].replace(b"person:nora", b"person:omar")
                config.write_bytes(changed)
                self.setup_client(client, "--remove", "--apply", fail=True)
                self.assertEqual(changed, config.read_bytes())
                config.write_bytes(saved[0])
                self.setup_client(client, "--remove", "--apply")
                self.setup_client(client, "--remove", "--apply")
                self.assertFalse(app.exists())
                self.assertEqual(self.servers(client), {"exograph": other})
                if client == "codex":
                    self.assertEqual(config.read_text(), original)
                else:
                    self.assertEqual(json.loads(config.read_bytes()), json.loads(original))

    def test_fresh_default_homes(self):
        del self.env["CLAUDE_CONFIG_DIR"], self.env["CODEX_HOME"]
        self.config = {"claude-code": self.home / ".claude.json",
                       "codex": self.home / ".codex/config.toml"}
        for client in CLIENTS:
            self.setup_client(client)
            self.assertFalse(self.config[client].exists())
            self.setup_client(client, "--apply")
            self.assertIn(NAME, self.servers(client))
        self.setup_client("claude-code", "--remove", "--apply")
        self.assertNotIn(NAME, self.servers("claude-code"))
        answer, _ = self.ask("codex", "home working", "2026-05-11")
        self.assertEqual(answer["state"], "current")

    def test_refusals(self):
        for client, configs in {
            "claude-code": ['{"mcpServers":{"exograph-resolve":{"command":"mine"}}}',
                            '{"mcpServers":null}', '{"mcpServers":{},"mcpServers":{}}', '{'],
            "codex": ['[mcp_servers."exograph-resolve"]\ncommand="mine"\nenabled=false',
                      'mcp_servers = "wrong"', '[broken'],
        }.items():
            path = self.config[client]
            path.parent.mkdir()
            for content in configs:
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    self.setup_client(client, "--apply", fail=True)
                    self.setup_client(client, "--remove", "--apply", fail=True)
                    self.assertEqual(path.read_text(), content)
                    self.assertEqual(list(path.parent.iterdir()), [path])
            path.unlink()
            path.symlink_to(self.root / "exograph.toml")
            self.setup_client(client, "--apply", fail=True)
            self.assertTrue(path.is_symlink())

    def test_removal_rejects_setup_options(self):
        self.setup_client("codex", "--apply")
        for option in ("--source", "--binary", "--as", "--for", "--root"):
            with self.subTest(option=option):
                self.setup_client("codex", "--remove", "--apply", option, "unused", fail=True)
                self.assertIn(NAME, self.servers("codex"))

    def test_empty_paths_do_not_select_the_working_directory(self):
        shutil.copy2(self.root / "exograph.toml", self.home / "exograph.toml")
        for option in ("--root", "--source"):
            with self.subTest(option=option):
                self.setup_client("codex", option, "", fail=True)

    def test_download_error(self):
        command = ["install.py", "codex", "--root", str(self.root), "--as", "person:nora", "--apply"]
        with (patch.dict(os.environ, self.env), patch.object(sys, "argv", command),
              patch.object(install, "download", side_effect=http.client.IncompleteRead(b"")),
              contextlib.redirect_stderr(io.StringIO()) as error,
              contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stop):
            install.main()
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("IncompleteRead", error.getvalue())
        self.assertFalse(self.config["codex"].parent.exists())

    def test_integrity_and_recovery(self):
        source = self.home / "examples"
        source.mkdir()
        (source / "resolve-mcp").mkdir()
        (source / "resolve-mcp/server.py").write_text("oops")
        self.setup_client("codex", "--apply", "--source", source, fail=True)
        config = self.config["codex"]
        self.assertFalse(config.parent.exists())
        self.setup_client("codex", "--apply")
        entry = self.servers("codex")[NAME]
        app = Path(entry["args"][2])
        config.unlink()  # Interrupted between publishing the runtime and the config.
        self.setup_client("codex", "--apply")
        self.assertEqual(self.servers("codex")[NAME], entry)
        app.write_bytes(app.read_bytes() + b"modified")
        self.setup_client("codex", "--remove", "--apply", fail=True)
        self.setup_client("codex", "--apply", fail=True)
        self.assertEqual(self.servers("codex")[NAME], entry)
        self.assertTrue(app.read_bytes().endswith(b"modified"))

    def test_delegation_and_correction_of_correction(self):
        self.root = self.home / "pager"
        shutil.copytree(REPO / "eval/current/root", self.root)
        self.setup_client("codex", "--apply", "--for", "person:alex", actor="agent:reader")
        entry = self.servers("codex")[NAME]
        self.assertEqual(entry["args"][-4:], ["--as", "agent:reader", "--for", "person:alex"])
        answer, _ = self.ask("codex", "pager", "2026-03-01")
        first, second = answer["previous"]
        current, = answer["current"]
        self.assertEqual(second["replaces"], [first["id"]])
        self.assertEqual(current["replaces"], [second["id"]])
        self.assertIn("control room", current["quote"])
        self.binary.unlink()
        failed, _ = self.ask("codex", "pager", "2026-03-01")
        self.assertEqual((failed["state"], failed["reason"]), ("unknown", "incomplete"))

    def test_a_dismissal_does_not_renew_an_expired_approval(self):
        with (self.root / "vaults/org/projects/machines.md").open("a") as note:
            note.write("- [endorsed] Dismissed [[Machines#^0b3ad41b7f05]] #stated (by:nora 2026-07-01) "
                       "(unsourced - owner fiat, review) (2026-07-01)\n")
        subprocess.run([self.binary, "sync", "--root", self.root, "--no-fetch"],
                       env=self.env, cwd=self.home, check=True, stdout=subprocess.DEVNULL)
        self.setup_client("codex", "--apply")
        answer, _ = self.ask("codex", "press hums", "2026-07-02")
        self.assertEqual(answer["state"], "unknown")
        self.assertEqual(answer["unconfirmed"][0]["endorsed_by"], [])

    def test_frozen_cases(self):
        judge = oracle.Oracle()
        self.assertTrue(oracle.is_frozen())
        self.assertEqual(run.check_wrong(judge), [])
        clients = {"person:nora": "claude-code", "person:omar": "codex"}
        for actor, client in clients.items():
            self.setup_client(client, "--apply", actor=actor)
        count = 0
        for case in judge.cases.values():
            if case.get("asks"):
                continue  # Write-time history is outside the tool's contract.
            with self.subTest(case=case["id"]):
                client = clients[case["as"]]
                args = {"query": case["query"], "day": case["on"]}
                if "vault" in case:
                    args["vault"] = case["vault"]
                if "paging" in case:
                    # Only the frozen server can inject the missing or shortened pages.
                    entry = self.servers(client)[NAME]
                    command = [entry["command"], *entry["args"]]
                    command[command.index("--binary") + 1] = run.SERVER
                    command[command.index("--root") + 1] = run.recorded(case)
                    answer, _ = self.exchange(command, **args)
                else:
                    answer, _ = self.ask(client, **args)
                self.assertFalse(judge.hidden(case) & oracle.words_of(answer))
                self.assertIn("grants no approval", answer.pop("guidance"))
                summary = answer.pop("summary")
                if case["id"] == "source-that-is-missing":
                    self.assertIn("No source", summary)
                self.assertEqual(judge.judge(case, answer), [])
                count += 1
        self.assertEqual(count, 33)

    def test_old_name(self):
        query, day = "home working", "2026-05-11"
        for client in CLIENTS:
            with self.subTest(client=client):
                self.setup_client(client, "--apply")
                answer, cost = self.ask(client, query, day)
                self.assertEqual(answer["state"], "current")
                old, = answer["previous"]
                new, = answer["current"]
                self.assertEqual(new["replaces"], [old["id"]])
                self.assertEqual(old["replaced_by"], [new["id"]])
                self.assertEqual((new["by"]["actor"], new["from"]), ("person:omar", "2026-05-04"))
                self.assertEqual((new["note"], new["line"]), ("policies/flexible-location.md", 12))
                self.assertIn("three days a week", new["quote"])
                print(client, "resolve: 1 call, %d text bytes, %d wire bytes" % cost)

                if client == "codex":
                    # Same fixture, caller and day for both existing raw lookup recipes.
                    with patch.multiple(routes, QUERY=query, DAY=day):
                        self.compare_costs(answer)

    def compare_costs(self, answer):
        for label, route in routes.RAW.items():
            with Measured(self.binary, self.root, caller=["--as", "person:nora"]) as session:
                route(session)
                texts = "".join(c["text"] for c in session.calls)
                for receipt in answer["previous"] + answer["current"]:
                    self.assertIn(receipt["id"].split("#^")[1], texts)
                session.report(label)
        with Measured(self.binary, self.root, caller=["--as", "person:nora"]) as session:
            expected = {k: v for k, v in answer.items() if k not in ("summary", "guidance")}
            self.assertEqual(routes.client(session), expected)
            session.report("resolver backend")


if __name__ == "__main__":
    unittest.main()
