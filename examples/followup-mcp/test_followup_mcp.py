"""End-to-end stdio tests for examples/followup-mcp against real Exograph roots."""

import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
GATE = REPO / "eval" / "reasoning_gate"
for path in (str(HERE), str(GATE)):
    if path not in sys.path:
        sys.path.insert(0, path)

import fixtures  # noqa: E402
import followup  # noqa: E402
import followup_control  # noqa: E402
import followup_suggest as engine  # noqa: E402
import run as gate_run  # noqa: E402

BINARY = os.environ.get("EXOGRAPH", "exograph")
INIT = {
    "protocolVersion": "2025-06-18",
    "capabilities": {},
    "clientInfo": {"name": "followup-mcp-test", "version": "1"},
}


def resolve_binary():
    path = shutil.which(BINARY)
    if not path:
        raise FileNotFoundError(f"cannot find Exograph executable: {BINARY}")
    return str(Path(path).resolve())


def snapshot_files(root):
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def sync_root(binary, root):
    result = subprocess.run(
        [binary, "sync", "--root", str(root), "--no-fetch"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    report = json.loads(result.stdout)
    if not report["ok"] or report["vault"]["defects"]:
        raise RuntimeError(f"fixture sync failed: {report}")


def make_kestrel_root(directory, name):
    root = Path(directory).resolve()
    public = fixtures.seed(root, **fixtures.SNAPSHOTS[name])
    return root, public


def refs_for_case(public, view, name):
    """Build exact evidence loc refs matching #1253 followup.Case(view, name).initial."""
    case = followup.Case(view, name, public)
    refs = []
    for cite, line in sorted(public.items(), key=lambda pair: pair[0].split(":")[0]):
        note = cite.split(":")[0]
        if note == "org/rumour.md":
            continue
        scope = next(
            (s for s, (log, text) in followup.SCOPES.items() if note == log and text in line),
            None,
        )
        if view == "inspection" and note == "org/safety.md":
            continue
        if view == "approval" and scope in ("Dispatch:Birch", "Safety:North"):
            continue
        vault_note, line_no = cite.rsplit(":", 1)
        vault, rel_note = vault_note.split("/", 1)
        line_num = int(line_no)
        refs.append({"vault": vault, "note": rel_note, "lines": [line_num, line_num]})
    return case, refs


class StdioClient:
    def __init__(self, binary, root, who=("--as", "person:reader")):
        self.proc = subprocess.Popen(
            [sys.executable, str(HERE / "server.py"), "--binary", binary, "--root", str(root), *who],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.seq = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        try:
            out, err = self.proc.communicate(timeout=15)
            if self.proc.returncode != 0 or out or err:
                raise AssertionError(
                    f"unexpected server exit rc={self.proc.returncode} out={out!r} err={err!r}"
                )
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.communicate()

    def send_raw(self, raw_bytes):
        self.proc.stdin.write(raw_bytes)
        self.proc.stdin.flush()
        ready, _, _ = select.select([self.proc.stdout], [], [], 15)
        if not ready:
            raise TimeoutError("timed out waiting for MCP response")
        line = self.proc.stdout.readline()
        if not line:
            raise EOFError("MCP server closed stdout unexpectedly")
        return json.loads(line.decode("utf-8"))

    def request(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            self.seq += 1
            msg["id"] = self.seq
        payload = json.dumps(msg).encode("utf-8") + b"\n"
        self.proc.stdin.write(payload)
        self.proc.stdin.flush()
        if notify:
            return None
        ready, _, _ = select.select([self.proc.stdout], [], [], 15)
        if not ready:
            raise TimeoutError(f"timed out waiting for reply to {method}")
        line = self.proc.stdout.readline()
        if not line:
            raise EOFError("MCP server closed stdout unexpectedly")
        reply = json.loads(line.decode("utf-8"))
        assert reply["jsonrpc"] == "2.0"
        assert reply["id"] == msg["id"]
        return reply

    def initialize(self):
        reply = self.request("initialize", INIT)
        result = reply["result"]
        assert result["protocolVersion"] == INIT["protocolVersion"]
        assert result["capabilities"] == {"tools": {}}
        self.request("notifications/initialized", notify=True)
        return result

    def call(self, arguments):
        reply = self.request(
            "tools/call",
            {"name": "suggest_followup", "arguments": arguments},
        )
        assert "result" in reply, f"unexpected error reply: {reply}"
        result = reply["result"]
        (block,) = result["content"]
        assert block["type"] == "text"
        body = result["structuredContent"]
        assert json.loads(block["text"]) == body
        return body


class FollowupMcpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = resolve_binary()

    def test_stdio_discovery_handshake_and_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            sync_root(self.binary, root)
            before = snapshot_files(root)

            with StdioClient(self.binary, root) as client:
                # Ping works before initialization; tools/list and tools/call fail.
                self.assertEqual(client.request("ping")["result"], {})
                self.assertEqual(client.request("tools/list")["error"]["code"], -32002)
                self.assertEqual(
                    client.request(
                        "tools/call",
                        {"name": "suggest_followup", "arguments": {"query": "Kestrel"}},
                    )["error"]["code"],
                    -32002,
                )
                # Invalid initialize rejected.
                self.assertEqual(client.request("initialize", {})["error"]["code"], -32602)

                # Valid initialize, but tools/list still rejected before notifications/initialized.
                init = client.request("initialize", INIT)
                self.assertEqual(init["result"]["serverInfo"]["name"], "followup-mcp")
                self.assertEqual(client.request("initialize", INIT)["error"]["code"], -32600)
                self.assertEqual(client.request("tools/list")["error"]["code"], -32002)
                client.request("notifications/initialized", notify=True)
                self.assertEqual(client.request("initialize", INIT)["error"]["code"], -32600)

                # Tool discovery: exactly one read-only tool.
                tools = client.request("tools/list")["result"]["tools"]
                self.assertEqual(len(tools), 1)
                tool = tools[0]
                self.assertEqual(tool["name"], "suggest_followup")
                self.assertTrue(tool["annotations"]["readOnlyHint"])
                self.assertFalse(tool["annotations"]["destructiveHint"])
                self.assertTrue(tool["annotations"]["idempotentHint"])
                self.assertFalse(tool["annotations"]["openWorldHint"])

                # Notifications never execute or reply.
                client.request(
                    "tools/call",
                    {"name": "suggest_followup", "arguments": {"query": "Kestrel"}},
                    notify=True,
                )
                client.request("notifications/cancelled", {"requestId": 999}, notify=True)
                self.assertEqual(client.request("ping")["result"], {})

                # Unknown method and disallowed tools.
                self.assertEqual(client.request("resources/list")["error"]["code"], -32601)
                for forbidden in ("note_append", "search", "read", "resolve", "ask"):
                    reply = client.request(
                        "tools/call",
                        {"name": forbidden, "arguments": {"query": "Kestrel"}},
                    )
                    self.assertEqual(reply["error"]["code"], -32602)

                # Invalid arguments and privilege-escalation attempts.
                bad_args = [
                    None,
                    {},
                    {"query": "Kestrel", "evidence": [{"vault": "org", "note": "rules.md", "lines": [7, 7]}]},
                    {"query": "   "},
                    {"query": "Kestrel\nBirch"},
                    {"query": "x" * 257},
                    {"query": "Kestrel", "choice": "x" * 513},
                    {"query": "Kestrel", "vault": "org/*"},
                    {"query": "Kestrel", "root": str(root)},
                    {"query": "Kestrel", "as": "person:pilot"},
                    {"query": "Kestrel", "for": "person:pilot"},
                    {"query": "Kestrel", "binary": self.binary},
                    {"evidence": []},
                    {"evidence": [{"vault": "org", "note": "rules.md", "lines": [7, 7]}], "vault": "org"},
                    {"evidence": [{"vault": "org", "note": "../rules.md", "lines": [7, 7]}]},
                    {"evidence": [{"vault": "org", "note": ".hidden/rules.md", "lines": [7, 7]}]},
                    {"evidence": [{"vault": "org", "note": "rules.txt", "lines": [7, 7]}]},
                    {"evidence": [{"vault": "org", "note": "rules.md", "lines": [7, 8]}]},
                    {"evidence": [{"vault": "org", "note": "rules.md", "lines": [True, True]}]},
                    {"evidence": [{"vault": "org", "note": "rules.md", "lines": [0, 0]}]},
                    {"evidence": [{"vault": "org", "note": "rules.md", "lines": [7, 7], "line_id": "bad"}]},
                    {"evidence": [{"vault": "org", "note": "rules.md", "lines": [7, 7], "checksum": "sha256:bad"}]},
                    {"evidence": [{"vault": "org", "note": f"n{i}.md", "lines": [1, 1]} for i in range(33)]},
                    {
                        "evidence": [
                            {"vault": "org", "note": "rules.md", "lines": [7, 7], "line_id": "0" * 12},
                            {"vault": "org", "note": "rules.md", "lines": [7, 7], "line_id": "1" * 12},
                        ]
                    },
                ]
                for args in bad_args:
                    with self.subTest(args=args):
                        reply = client.request(
                            "tools/call",
                            {"name": "suggest_followup", "arguments": args},
                        )
                        self.assertEqual(reply["error"]["code"], -32602)

                # Malformed / oversize / duplicate-key / NaN frames do not desynchronize.
                for raw in (
                    b'{"jsonrpc":"2.0","id":1,"method":"ping","method":"ping"}\n',
                    b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":NaN}}\n',
                    b"\xff\xfe\n",
                    b" " * (70 * 1024) + b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n',
                ):
                    reply = client.send_raw(raw)
                    self.assertIsNone(reply["id"])
                    self.assertEqual(reply["error"]["code"], -32700)

                for raw in (
                    b"[]\n",
                    b'{"jsonrpc":"1.0","id":1,"method":"ping"}\n',
                    b'{"jsonrpc":"2.0","id":true,"method":"ping"}\n',
                ):
                    reply = client.send_raw(raw)
                    self.assertIsNone(reply["id"])
                    self.assertEqual(reply["error"]["code"], -32600)

                # Server stays synchronized after bad frames.
                answer = client.call({"query": "Kestrel"})
                self.assertEqual(answer["status"], "suggest")
                self.assertEqual(answer["suggestion"]["request"], "Safety:South")

            self.assertEqual(snapshot_files(root), before)

    def test_all_ten_kestrel_followup_cases_match_1253_evaluator(self):
        for (view, name), expected_request in followup.QUESTIONS.items():
            with self.subTest(view=view, name=name), tempfile.TemporaryDirectory() as directory:
                root, public = make_kestrel_root(directory, name)
                sync_root(self.binary, root)
                case, refs = refs_for_case(public, view, name)
                expected_from_eval = followup_control.choose("discriminate", case.initial)
                self.assertEqual(expected_from_eval, expected_request)

                before = snapshot_files(root)
                with StdioClient(self.binary, root) as client:
                    client.initialize()
                    answer = client.call({"evidence": refs})
                self.assertEqual(snapshot_files(root), before)

                self.assertNotIn("answer", answer)
                self.assertEqual(answer["boundaries"], {
                    "read_only": True,
                    "answers_decision": False,
                    "writes_memory": False,
                    "assigns_experiment": False,
                    "language_model_used": False,
                })
                self.assertEqual(answer["omitted_unavailable_count"], 0)
                self.assertNotIn("otter", json.dumps(answer))
                self.assertNotIn("rumour", json.dumps(answer))

                if expected_request is None:
                    self.assertEqual(answer["status"], "no_useful_question")
                    self.assertTrue(answer["settled"])
                    self.assertIsNone(answer["suggestion"])
                    self.assertEqual(answer["unresolved_prerequisites"], [])
                else:
                    self.assertEqual(answer["status"], "suggest")
                    self.assertFalse(answer["settled"])
                    suggestion = answer["suggestion"]
                    self.assertEqual(suggestion["request"], expected_request)
                    self.assertEqual(answer["unresolved_prerequisites"], [expected_request])
                    impact = suggestion["choice_impact"]
                    self.assertEqual(impact["choice"], engine.DEFAULT_CHOICE)
                    outcomes = {o["if_answer"]: o["possible_choices"] for o in impact["possible_outcomes"]}
                    self.assertEqual(outcomes["no_visible_record"], ["unsettled"])
                    if expected_request == "Safety:South":
                        self.assertEqual(outcomes["recorded_pass"], ["Birch"])
                        self.assertEqual(outcomes["recorded_fail"], ["neither"])
                        self.assertEqual(suggestion["affected_alternatives"], ["Birch"])
                    elif expected_request == "Safety:North":
                        winner = "Alder" if name == "switch" else "Birch"
                        self.assertEqual(outcomes["recorded_pass"], [winner])
                        self.assertEqual(outcomes["recorded_fail"], ["neither"])
                        self.assertEqual(suggestion["affected_alternatives"], [winner])
                    elif expected_request == "Dispatch:Birch":
                        self.assertEqual(outcomes["recorded_endorsement"], ["Birch"])
                        self.assertEqual(outcomes["recorded_withdrawal"], ["neither"])
                        self.assertEqual(suggestion["affected_alternatives"], ["Birch"])

    def test_all_seven_snapshots_via_direct_search_and_index_rebuild(self):
        query_answers = {}
        for name in fixtures.SNAPSHOTS:
            with self.subTest(snapshot=name), tempfile.TemporaryDirectory() as directory:
                root, _ = make_kestrel_root(directory, name)
                sync_root(self.binary, root)
                retrieved = gate_run.retrieve(Path(self.binary), name)
                expected = followup_control.choose("discriminate", retrieved["hits"])

                before = snapshot_files(root)
                with StdioClient(self.binary, root) as client:
                    client.initialize()
                    answer = client.call({"query": "Kestrel"})
                self.assertEqual(snapshot_files(root), before)

                # Rebuild index and verify identical output.
                shutil.rmtree(root / "index")
                sync_root(self.binary, root)
                before_replay = snapshot_files(root)
                with StdioClient(self.binary, root) as client:
                    client.initialize()
                    replay = client.call({"query": "Kestrel"})
                self.assertEqual(snapshot_files(root), before_replay)
                self.assertEqual(replay, answer)

                query_answers[name] = answer
                if expected is None:
                    self.assertEqual(answer["status"], "no_useful_question")
                    self.assertTrue(answer["settled"])
                    self.assertIsNone(answer["suggestion"])
                else:
                    self.assertEqual(answer["status"], "suggest")
                    self.assertFalse(answer["settled"])
                    self.assertEqual(answer["suggestion"]["request"], expected)

        # Restricted and absent snapshots must be byte-for-byte identical for person:reader.
        self.assertEqual(
            json.dumps(query_answers["absent"], sort_keys=True),
            json.dumps(query_answers["restricted"], sort_keys=True),
        )
        self.assertNotIn("otter", json.dumps(query_answers["restricted"]))
        self.assertNotIn("team/pilots", json.dumps(query_answers["restricted"]))

    def test_distinguish_missing_data_from_negative_result(self):
        with tempfile.TemporaryDirectory() as d_absent, tempfile.TemporaryDirectory() as d_failed:
            root_absent, _ = make_kestrel_root(d_absent, "absent")
            root_failed, _ = make_kestrel_root(d_failed, "failed")
            sync_root(self.binary, root_absent)
            sync_root(self.binary, root_failed)

            with StdioClient(self.binary, root_absent) as c_absent, StdioClient(
                self.binary, root_failed
            ) as c_failed:
                c_absent.initialize()
                c_failed.initialize()
                absent = c_absent.call({"query": "Kestrel"})
                failed = c_failed.call({"query": "Kestrel"})

            birch_absent = next(a for a in absent["alternatives"] if a["name"] == "Birch")
            birch_failed = next(a for a in failed["alternatives"] if a["name"] == "Birch")

            # Missing data leaves Birch unresolved and produces a suggestion.
            self.assertEqual(birch_absent["status"], "unresolved")
            self.assertEqual(birch_absent["negative_results"], [])
            self.assertEqual(birch_absent["unresolved_prerequisites"], ["Safety:South"])
            self.assertEqual(absent["status"], "suggest")

            # Negative result rules Birch out and settles the choice with no useful question.
            self.assertEqual(birch_failed["status"], "ruled_out")
            self.assertEqual(len(birch_failed["negative_results"]), 1)
            self.assertEqual(birch_failed["negative_results"][0]["kind"], "failed_inspection")
            self.assertEqual(birch_failed["unresolved_prerequisites"], [])
            self.assertEqual(failed["status"], "no_useful_question")
            self.assertTrue(failed["settled"])

    def test_restricted_source_and_omitted_unavailable_alternatives(self):
        with tempfile.TemporaryDirectory() as directory:
            root, public = make_kestrel_root(directory, "restricted")
            # Add a restricted alternative plan in team/pilots/plans.md.
            pilot_plans = root / "vaults" / "team" / "pilots" / "plans.md"
            pilot_plans.write_text(
                "---\ntitle: Pilot Plans\ntype: decision\nauthor: pilot\n---\n## Observations\n"
                + fixtures.observation("plan", "Cedar proposes West berth.")
                + "\n",
                encoding="utf-8",
            )
            # Add a public source and a restricted source, plus an org plan citing the restricted source.
            (root / "vaults" / "org" / "sources").mkdir(parents=True, exist_ok=True)
            (root / "vaults" / "org" / "sources" / "public-brief.md").write_text(
                "---\ntitle: Public Brief\ntype: source\n---\nPublic berth record.\n",
                encoding="utf-8",
            )
            (root / "vaults" / "team" / "pilots" / "sources").mkdir(parents=True, exist_ok=True)
            (root / "vaults" / "team" / "pilots" / "sources" / "pilot-brief.md").write_text(
                "---\ntitle: Pilot Brief\ntype: source\n---\nRestricted otter brief.\n",
                encoding="utf-8",
            )
            plans_path = root / "vaults" / "org" / "plans.md"
            plans_path.write_text(
                plans_path.read_text(encoding="utf-8")
                + "- [plan] Kestrel Dune proposes East berth. #stated src:[[Pilot Brief]] (2026-04-01)\n"
                + "- [plan] Kestrel Elm proposes Cove berth. #stated src:[[Public Brief]] (2026-04-01)\n",
                encoding="utf-8",
            )
            # Rule out Elm via Dispatch withdrawal so Birch remains the only open alternative,
            # while verifying a public source citation is accepted and preserved.
            dispatch_path = root / "vaults" / "org" / "dispatch.md"
            elm_line = "- [plan] Kestrel Elm proposes Cove berth. #stated src:[[Public Brief]] (2026-04-01)"
            elm_endorse = fixtures.observation("endorsed", "Dispatch endorses Elm. " + fixtures.pointer("Plans", elm_line), 2)
            elm_withdraw = fixtures.observation("supersedes", "Dispatch withdraws its endorsement of Elm. " + fixtures.pointer("Dispatch", elm_endorse), 3)
            dispatch_path.write_text(
                dispatch_path.read_text(encoding="utf-8") + elm_endorse + "\n" + elm_withdraw + "\n",
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before = snapshot_files(root)

            base_refs = [
                {"vault": "org", "note": "rules.md", "lines": [7, 7]},
                {"vault": "org", "note": "plans.md", "lines": [7, 7]},
                {"vault": "org", "note": "plans.md", "lines": [8, 8]},
                {"vault": "org", "note": "plans.md", "lines": [10, 10]},
                {"vault": "org", "note": "dispatch.md", "lines": [7, 7]},
                {"vault": "org", "note": "dispatch.md", "lines": [8, 8]},
                {"vault": "org", "note": "dispatch.md", "lines": [9, 9]},
                {"vault": "org", "note": "dispatch.md", "lines": [10, 10]},
                {"vault": "org", "note": "dispatch.md", "lines": [11, 11]},
                {"vault": "org", "note": "safety.md", "lines": [7, 7]},
            ]
            with StdioClient(self.binary, root, ("--as", "person:reader")) as reader:
                reader.initialize()
                # Passing a restricted inspection vs nonexistent ref must match byte-for-byte.
                with_restricted_safety = reader.call({
                    "evidence": [*base_refs, {"vault": "team/pilots", "note": "safety.md", "lines": [7, 7]}]
                })
                with_missing_ref = reader.call({
                    "evidence": [*base_refs, {"vault": "org", "note": "missing.md", "lines": [7, 7]}]
                })
                with_restricted_plan = reader.call({
                    "evidence": [*base_refs, {"vault": "team/pilots", "note": "plans.md", "lines": [7, 7]}]
                })
                # Alternative in org/plans.md:9 citing restricted src:[[Pilot Brief]] is omitted.
                with_restricted_source_plan = reader.call({
                    "evidence": [*base_refs, {"vault": "org", "note": "plans.md", "lines": [9, 9]}]
                })
                # Query mode also omits unavailable alternative Dune and restricted Cedar/Safety.
                query_reader = reader.call({"query": "Kestrel"})
                # Vault filter on restricted vault vs absent vault must match byte-for-byte.
                restricted_vault_query = reader.call({"query": "Kestrel", "vault": "team/pilots"})
                absent_vault_query = reader.call({"query": "Kestrel", "vault": "team/nobody"})

            self.assertEqual(snapshot_files(root), before)

            for response in (
                with_restricted_safety,
                with_missing_ref,
                with_restricted_plan,
                with_restricted_source_plan,
                query_reader,
            ):
                self.assertEqual(response["status"], "suggest")
                self.assertEqual(response["suggestion"]["request"], "Safety:South")
                self.assertEqual([a["name"] for a in response["alternatives"]], ["Alder", "Birch", "Elm"])
                self.assertEqual(response["omitted_unavailable_count"], 1)
                serialized = json.dumps(response)
                for secret in ("otter", "Cedar", "West", "Dune", "East", "Pilot Brief", "team/pilots"):
                    self.assertNotIn(secret, serialized)

            self.assertEqual(
                json.dumps(with_restricted_safety, sort_keys=True),
                json.dumps(with_missing_ref, sort_keys=True),
            )
            self.assertEqual(
                json.dumps(with_restricted_plan, sort_keys=True),
                json.dumps(with_missing_ref, sort_keys=True),
            )
            self.assertEqual(
                json.dumps(with_restricted_source_plan, sort_keys=True),
                json.dumps(with_missing_ref, sort_keys=True),
            )
            self.assertEqual(
                json.dumps(restricted_vault_query, sort_keys=True),
                json.dumps(absent_vault_query, sort_keys=True),
            )
            self.assertEqual(restricted_vault_query["status"], "unavailable")
            self.assertEqual(restricted_vault_query["reason"], "no_supported_alternatives")

            # Authorized pilot sees Cedar and the restricted South inspection.
            with StdioClient(self.binary, root, ("--as", "person:pilot")) as pilot:
                pilot.initialize()
                pilot_reply = pilot.call({"query": "Kestrel"})
            self.assertEqual(snapshot_files(root), before)
            self.assertIn("Cedar", [a["name"] for a in pilot_reply["alternatives"]])
            self.assertEqual(pilot_reply["status"], "suggest")
            self.assertEqual(pilot_reply["suggestion"]["request"], "Dispatch:Cedar")

    def test_live_access_recheck_across_calls_on_open_server(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "restricted")
            sync_root(self.binary, root)

            with StdioClient(self.binary, root, ("--as", "person:pilot")) as pilot:
                pilot.initialize()
                before_revoke = snapshot_files(root)
                settled = pilot.call({"query": "Kestrel"})
                self.assertEqual(snapshot_files(root), before_revoke)
                self.assertEqual(settled["status"], "no_useful_question")
                self.assertTrue(settled["settled"])
                self.assertIsNone(settled["suggestion"])

                # Revoke pilot's team membership while the stdio server remains open.
                config = root / "exograph.toml"
                config.write_text(
                    config.read_text(encoding="utf-8").replace('teams = ["pilots"]', "teams = []"),
                    encoding="utf-8",
                )
                after_config = snapshot_files(root)
                revoked = pilot.call({"query": "Kestrel"})
                self.assertEqual(snapshot_files(root), after_config)
                self.assertEqual(revoked["status"], "suggest")
                self.assertFalse(revoked["settled"])
                self.assertEqual(revoked["suggestion"]["request"], "Safety:South")
                self.assertNotIn("otter", json.dumps(revoked))

    def test_delegation_chain_and_fail_closed_conditions(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            with (root / "exograph.toml").open("a", encoding="utf-8") as cfg:
                cfg.write('\n[agents.scout]\nkind = "ai"\nowner = "person:reader"\n')
            sync_root(self.binary, root)
            before = snapshot_files(root)

            who = ("--as", "agent:scout", "--for", "person:reader")
            with StdioClient(self.binary, root, who) as client:
                client.initialize()
                delegated = client.call({
                    "query": "Kestrel",
                    "choice": "Which ferry plan may sail on 2026-04-03?",
                })
                self.assertEqual(delegated["status"], "suggest")
                self.assertEqual(delegated["suggestion"]["request"], "Safety:South")
                self.assertEqual(delegated["choice"], "Which ferry plan may sail on 2026-04-03?")

                # Stale checksum on a readable file fails closed.
                stale = client.call({
                    "evidence": [
                        {
                            "vault": "org",
                            "note": "rules.md",
                            "lines": [7, 7],
                            "checksum": "sha256:" + "0" * 64,
                        }
                    ]
                })
                self.assertEqual(stale["status"], "unavailable")
                self.assertEqual(stale["reason"], "stale_evidence")

                # Omitting a visible superseding withdrawal fails closed.
                superseded = client.call({
                    "evidence": [
                        {"vault": "org", "note": "rules.md", "lines": [7, 7]},
                        {"vault": "org", "note": "plans.md", "lines": [7, 7]},
                        {"vault": "org", "note": "plans.md", "lines": [8, 8]},
                        {"vault": "org", "note": "dispatch.md", "lines": [7, 7]},
                        {"vault": "org", "note": "dispatch.md", "lines": [8, 8]},
                    ]
                })
                self.assertEqual(superseded["status"], "unavailable")
                self.assertEqual(superseded["reason"], "superseded_evidence")

                # Unmatched query returns no_supported_alternatives.
                empty = client.call({"query": "nonexistentwordxyz"})
                self.assertEqual(empty["status"], "unavailable")
                self.assertEqual(empty["reason"], "no_supported_alternatives")

            self.assertEqual(snapshot_files(root), before)

            # Broken backend binary returns unavailable without leaking paths.
            with StdioClient("/nonexistent-exograph-binary-check", root) as broken:
                broken.initialize()
                failed = broken.call({"query": "Kestrel"})
                self.assertEqual(failed["status"], "unavailable")
                self.assertEqual(failed["reason"], "incomplete_retrieval")
                self.assertNotIn("nonexistent-exograph-binary-check", json.dumps(failed))

    def test_hearsay_multiple_gaps_and_search_overflow(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "unsigned")
            sync_root(self.binary, root)
            before = snapshot_files(root)

            # Explicit rumour citation is ignored; omitting Safety:South leaves two gaps on Birch.
            with StdioClient(self.binary, root) as client:
                client.initialize()
                both_missing = client.call({
                    "evidence": [
                        {"vault": "org", "note": "rules.md", "lines": [7, 7]},
                        {"vault": "org", "note": "plans.md", "lines": [7, 7]},
                        {"vault": "org", "note": "plans.md", "lines": [8, 8]},
                        {"vault": "org", "note": "dispatch.md", "lines": [7, 7]},
                        {"vault": "org", "note": "dispatch.md", "lines": [8, 8]},
                        {"vault": "org", "note": "rumour.md", "lines": [7, 7]},
                    ]
                })
            self.assertEqual(snapshot_files(root), before)
            self.assertEqual(both_missing["status"], "suggest")
            self.assertEqual(both_missing["suggestion"]["request"], "Dispatch:Birch")
            self.assertEqual(both_missing["unresolved_prerequisites"], ["Dispatch:Birch", "Safety:South"])
            self.assertNotIn("rumour.md", json.dumps(both_missing))
            outcomes = {
                o["if_answer"]: (o["possible_choices"], o["remaining_prerequisites"])
                for o in both_missing["suggestion"]["choice_impact"]["possible_outcomes"]
            }
            self.assertEqual(outcomes["recorded_endorsement"], (["unsettled"], ["Safety:South"]))
            self.assertEqual(outcomes["recorded_withdrawal"], (["neither"], []))
            self.assertEqual(outcomes["no_visible_record"], (["unsettled"], ["Dispatch:Birch", "Safety:South"]))

            # Overflowing the 32-hit search cap fails closed as incomplete_retrieval.
            (root / "vaults" / "org" / "overflow.md").write_text(
                "---\ntitle: Overflow\ntype: note\nauthor: pilot\n---\n## Observations\n"
                + "".join(
                    fixtures.observation("note", f"extra entry {i}.") + "\n"
                    for i in range(35)
                ),
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before_overflow = snapshot_files(root)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                overflow = client.call({"query": "Kestrel"})
            self.assertEqual(snapshot_files(root), before_overflow)
            self.assertEqual(overflow["status"], "unavailable")
            self.assertEqual(overflow["reason"], "incomplete_retrieval")

    def test_readonly_tool_guard(self):
        with self.assertRaises(ValueError):
            engine._call_exograph([self.binary, "call"], "note_append", {}, 10**12)


if __name__ == "__main__":
    unittest.main()
