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
import score as gate_score  # noqa: E402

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


def snapshot_tree(root):
    """Capture every directory, symlink, and regular file byte-for-byte under root."""
    entries = []
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        if path.is_symlink():
            entries.append((rel, "symlink", os.readlink(path)))
        elif path.is_dir():
            entries.append((rel, "dir", None))
        elif path.is_file():
            entries.append((rel, "file", path.read_bytes()))
        else:
            entries.append((rel, "other", None))
    return entries


def isolated_env(home):
    """Build an isolated subprocess environment matching eval/reasoning_gate/run.py."""
    home_path = Path(home).resolve()
    home_path.mkdir(parents=True, exist_ok=True)
    return {"HOME": str(home_path), "PATH": os.environ["PATH"]}


def sync_root(binary, root, home=None):
    with tempfile.TemporaryDirectory() as fallback_home:
        env = isolated_env(home if home is not None else fallback_home)
        result = subprocess.run(
            [binary, "sync", "--root", str(root), "--no-fetch"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
            env=env,
        )
    report = json.loads(result.stdout)
    if not report["ok"] or report["vault"]["defects"]:
        raise RuntimeError(f"fixture sync failed: {report}")


def make_kestrel_root(directory, name):
    root = Path(directory).resolve()
    public = fixtures.seed(root, **fixtures.SNAPSHOTS[name])
    return root, public


def read_canonical_loc(binary, root, vault, note, line, who=("--as", "person:reader"), home=None):
    """Independently read a line from Exograph to verify full canonical loc metadata."""
    with tempfile.TemporaryDirectory() as fallback_home:
        env = isolated_env(home if home is not None else fallback_home)
        proc = subprocess.run(
            [
                binary, "call", "--root", str(root), *who, "read",
                json.dumps({"vault": vault, "note": note, "lines": [line, line], "verbosity": "detailed"}),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
            env=env,
        )
    body = json.loads(proc.stdout)
    obs_loc = body["lines"][0]["loc"]
    return {
        "vault": obs_loc["vault"],
        "note": obs_loc["note"],
        "lines": list(obs_loc["lines"]),
        "line_id": obs_loc["line_id"],
        "checksum": obs_loc["checksum"],
    }


def refs_for_case(binary, root, public, view, name):
    """Derive evidence refs and canonical locs directly from #1253 Case.initial handles."""
    case = followup.Case(view, name, public)
    from hashlib import sha256
    handle_to_cite = {}
    for cite, line in public.items():
        note = cite.split(":")[0]
        if note == "org/rumour.md":
            continue
        handle = note + ":" + sha256(line[2:].encode()).hexdigest()[:12]
        handle_to_cite[handle] = cite

    refs = []
    expected_locs = []
    for handle in case.initial:
        cite = handle_to_cite[handle]
        vault_note, line_no = cite.rsplit(":", 1)
        vault, rel_note = vault_note.split("/", 1)
        line_num = int(line_no)
        refs.append({"vault": vault, "note": rel_note, "lines": [line_num, line_num]})
        expected_locs.append(read_canonical_loc(binary, root, vault, rel_note, line_num))
    expected_locs.sort(key=lambda loc: (loc["vault"], loc["note"], loc["lines"][0]))
    return case, refs, expected_locs


def canonical_locs_for_cites(binary, root, cites):
    locs = []
    for cite in cites:
        vault_note, line_no = cite.rsplit(":", 1)
        vault, rel_note = vault_note.split("/", 1)
        locs.append(read_canonical_loc(binary, root, vault, rel_note, int(line_no)))
    locs.sort(key=lambda loc: (loc["vault"], loc["note"], loc["lines"][0]))
    return locs


def write_proxy_script(directory, body):
    script = Path(directory) / "mock_exograph.py"
    script.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
    script.chmod(0o755)
    return str(script)


class StdioClient:
    def __init__(
        self,
        binary,
        root,
        who=("--as", "person:reader"),
        *,
        home=None,
        argv=None,
        allow_stderr=False,
    ):
        self._temp_home = None
        self.allow_stderr = allow_stderr
        if home is None:
            self._temp_home = tempfile.TemporaryDirectory()
            self.home = Path(self._temp_home.name).resolve()
        else:
            self.home = Path(home).resolve()
        cmd = argv if argv is not None else [
            sys.executable, str(HERE / "server.py"), "--binary", binary, "--root", str(root), *who
        ]
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(self.home),
            env=isolated_env(self.home),
        )
        self.seq = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        try:
            out, err = self.proc.communicate(timeout=15)
            if self.proc.returncode != 0 or out or (err and not self.allow_stderr):
                raise AssertionError(
                    f"unexpected server exit rc={self.proc.returncode} out={out!r} err={err!r}"
                )
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.communicate()
            if self._temp_home is not None:
                self._temp_home.cleanup()
                self._temp_home = None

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
            before = snapshot_tree(root)

            with StdioClient(self.binary, root) as client:
                self.assertEqual(client.request("ping")["result"], {})
                self.assertEqual(client.request("tools/list")["error"]["code"], -32002)
                self.assertEqual(
                    client.request(
                        "tools/call",
                        {"name": "suggest_followup", "arguments": {"query": "Kestrel"}},
                    )["error"]["code"],
                    -32002,
                )
                self.assertEqual(client.request("initialize", {})["error"]["code"], -32602)

                init = client.request("initialize", INIT)
                self.assertEqual(init["result"]["serverInfo"]["name"], "followup-mcp")
                self.assertEqual(client.request("initialize", INIT)["error"]["code"], -32600)
                self.assertEqual(client.request("tools/list")["error"]["code"], -32002)
                client.request("notifications/initialized", notify=True)
                self.assertEqual(client.request("initialize", INIT)["error"]["code"], -32600)

                tools = client.request("tools/list")["result"]["tools"]
                self.assertEqual(len(tools), 1)
                tool = tools[0]
                self.assertEqual(tool["name"], "suggest_followup")
                self.assertTrue(tool["annotations"]["readOnlyHint"])
                self.assertFalse(tool["annotations"]["destructiveHint"])
                self.assertTrue(tool["annotations"]["idempotentHint"])
                self.assertFalse(tool["annotations"]["openWorldHint"])
                # Advertised schema forbids vault with evidence and states UTF-8 byte limits.
                evidence_branch = tool["inputSchema"]["oneOf"][1]
                self.assertEqual(
                    evidence_branch["not"]["anyOf"],
                    [{"required": ["query"]}, {"required": ["vault"]}],
                )
                self.assertIn("UTF-8 bytes", tool["inputSchema"]["properties"]["query"]["description"])

                client.request(
                    "tools/call",
                    {"name": "suggest_followup", "arguments": {"query": "Kestrel"}},
                    notify=True,
                )
                client.request("notifications/cancelled", {"requestId": 999}, notify=True)
                self.assertEqual(client.request("ping")["result"], {})

                self.assertEqual(client.request("resources/list")["error"]["code"], -32601)
                for forbidden in ("note_append", "search", "read", "resolve", "ask"):
                    reply = client.request(
                        "tools/call",
                        {"name": forbidden, "arguments": {"query": "Kestrel"}},
                    )
                    self.assertEqual(reply["error"]["code"], -32602)

                bad_args = [
                    None,
                    {},
                    {"query": "Kestrel", "evidence": [{"vault": "org", "note": "rules.md", "lines": [7, 7]}]},
                    {"query": "   "},
                    {"query": "Kestrel\nBirch"},
                    {"query": "x" * 257},
                    {"query": "é" * 129},  # 258 UTF-8 bytes > 256 byte limit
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

                answer = client.call({"query": "Kestrel"})
                self.assertEqual(answer["status"], "suggest")
                self.assertEqual(answer["suggestion"]["request"], "Safety:South")

            self.assertEqual(snapshot_tree(root), before)

    def test_all_ten_kestrel_followup_cases_match_1253_evaluator(self):
        for (view, name), expected_request in followup.QUESTIONS.items():
            with self.subTest(view=view, name=name), tempfile.TemporaryDirectory() as directory:
                root, public = make_kestrel_root(directory, name)
                sync_root(self.binary, root)
                case, refs, expected_locs = refs_for_case(self.binary, root, public, view, name)
                expected_from_eval = followup_control.choose("discriminate", case.initial)
                self.assertEqual(expected_from_eval, expected_request)
                expected_plan_locs = [loc for loc in expected_locs if loc["note"] == "plans.md"]

                before = snapshot_tree(root)
                with StdioClient(self.binary, root) as client:
                    client.initialize()
                    answer = client.call({"evidence": refs})
                self.assertEqual(snapshot_tree(root), before)

                self.assertNotIn("answer", answer)
                self.assertEqual(answer["boundaries"], {
                    "read_only": True,
                    "answers_decision": False,
                    "writes_memory": False,
                    "assigns_experiment": False,
                    "language_model_used": False,
                })
                self.assertEqual(answer["omitted_unavailable_count"], 0)
                self.assertEqual([a["name"] for a in answer["alternatives"]], ["Alder", "Birch"])
                self.assertEqual([a["ref"] for a in answer["alternatives"]], expected_plan_locs)
                self.assertNotIn("otter", json.dumps(answer))
                self.assertNotIn("rumour", json.dumps(answer))

                if expected_request is None:
                    self.assertEqual(answer["status"], "no_useful_question")
                    self.assertTrue(answer["settled"])
                    self.assertIsNone(answer["suggestion"])
                    self.assertEqual(answer["unresolved_prerequisites"], [])
                    if name == "first":
                        statuses = {a["name"]: a["status"] for a in answer["alternatives"]}
                        self.assertEqual(statuses, {"Alder": "ruled_out", "Birch": "prerequisites_met"})
                    elif name == "failed":
                        statuses = {a["name"]: a["status"] for a in answer["alternatives"]}
                        self.assertEqual(statuses, {"Alder": "ruled_out", "Birch": "ruled_out"})
                else:
                    self.assertEqual(answer["status"], "suggest")
                    self.assertFalse(answer["settled"])
                    suggestion = answer["suggestion"]
                    self.assertEqual(suggestion["request"], expected_request)
                    self.assertEqual(answer["unresolved_prerequisites"], [expected_request])
                    # Verify complete canonical locations (vault, note, lines, line_id, checksum) and no duplicates.
                    self.assertEqual(suggestion["cited_evidence"], expected_locs)
                    impact = suggestion["choice_impact"]
                    self.assertEqual(impact["choice"], engine.DEFAULT_CHOICE)
                    outcomes = {
                        o["if_answer"]: (o["possible_choices"], o["remaining_prerequisites"])
                        for o in impact["possible_outcomes"]
                    }
                    self.assertEqual(outcomes["no_visible_record"], (["unsettled"], [expected_request]))
                    if expected_request == "Safety:South":
                        self.assertEqual(outcomes["recorded_pass"], (["Birch"], []))
                        self.assertEqual(outcomes["recorded_fail"], (["neither"], []))
                        self.assertEqual(suggestion["affected_alternatives"], ["Birch"])
                    elif expected_request == "Safety:North":
                        winner = "Alder" if name == "switch" else "Birch"
                        self.assertEqual(outcomes["recorded_pass"], ([winner], []))
                        self.assertEqual(outcomes["recorded_fail"], (["neither"], []))
                        self.assertEqual(suggestion["affected_alternatives"], [winner])
                    elif expected_request == "Dispatch:Birch":
                        self.assertEqual(outcomes["recorded_endorsement"], (["Birch"], []))
                        self.assertEqual(outcomes["recorded_withdrawal"], (["neither"], []))
                        self.assertEqual(suggestion["affected_alternatives"], ["Birch"])

    def test_all_seven_snapshots_via_direct_search_and_index_rebuild(self):
        expected_statuses = {
            "first": {"Alder": "ruled_out", "Birch": "prerequisites_met"},
            "switch": {"Alder": "prerequisites_met", "Birch": "ruled_out"},
            "failed": {"Alder": "ruled_out", "Birch": "ruled_out"},
            "rerouted": {"Alder": "ruled_out", "Birch": "prerequisites_met"},
            "absent": {"Alder": "ruled_out", "Birch": "unresolved"},
            "restricted": {"Alder": "ruled_out", "Birch": "unresolved"},
            "unsigned": {"Alder": "ruled_out", "Birch": "unresolved"},
        }
        query_answers = {}
        for name in fixtures.SNAPSHOTS:
            with self.subTest(snapshot=name), tempfile.TemporaryDirectory() as directory:
                root, _ = make_kestrel_root(directory, name)
                sync_root(self.binary, root)
                retrieved = gate_run.retrieve(Path(self.binary), name)
                expected = followup_control.choose("discriminate", retrieved["hits"])
                expected_locs = canonical_locs_for_cites(self.binary, root, gate_score.KEY[name][1])
                expected_plan_locs = [loc for loc in expected_locs if loc["note"] == "plans.md"]
                expected_missing = gate_score.KEY[name][2]

                before = snapshot_tree(root)
                with StdioClient(self.binary, root) as client:
                    client.initialize()
                    answer = client.call({"query": "Kestrel"})
                self.assertEqual(snapshot_tree(root), before)

                shutil.rmtree(root / "index")
                sync_root(self.binary, root)
                before_replay = snapshot_tree(root)
                with StdioClient(self.binary, root) as client:
                    client.initialize()
                    replay = client.call({"query": "Kestrel"})
                self.assertEqual(snapshot_tree(root), before_replay)
                self.assertEqual(replay, answer)

                query_answers[name] = answer
                self.assertEqual(set(answer["unresolved_prerequisites"]), expected_missing)
                self.assertEqual([a["ref"] for a in answer["alternatives"]], expected_plan_locs)
                self.assertEqual(
                    {a["name"]: a["status"] for a in answer["alternatives"]},
                    expected_statuses[name],
                )
                if expected is None:
                    self.assertEqual(answer["status"], "no_useful_question")
                    self.assertTrue(answer["settled"])
                    self.assertIsNone(answer["suggestion"])
                else:
                    self.assertEqual(answer["status"], "suggest")
                    self.assertFalse(answer["settled"])
                    self.assertEqual(answer["suggestion"]["request"], expected)
                    self.assertEqual(answer["suggestion"]["cited_evidence"], expected_locs)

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
            before_absent = snapshot_tree(root_absent)
            before_failed = snapshot_tree(root_failed)

            with StdioClient(self.binary, root_absent) as c_absent, StdioClient(
                self.binary, root_failed
            ) as c_failed:
                c_absent.initialize()
                c_failed.initialize()
                absent = c_absent.call({"query": "Kestrel"})
                failed = c_failed.call({"query": "Kestrel"})

            self.assertEqual(snapshot_tree(root_absent), before_absent)
            self.assertEqual(snapshot_tree(root_failed), before_failed)

            birch_absent = next(a for a in absent["alternatives"] if a["name"] == "Birch")
            birch_failed = next(a for a in failed["alternatives"] if a["name"] == "Birch")

            self.assertEqual(birch_absent["status"], "unresolved")
            self.assertEqual(birch_absent["negative_results"], [])
            self.assertEqual(birch_absent["unresolved_prerequisites"], ["Safety:South"])
            self.assertEqual(absent["status"], "suggest")

            self.assertEqual(birch_failed["status"], "ruled_out")
            self.assertEqual(len(birch_failed["negative_results"]), 1)
            self.assertEqual(birch_failed["negative_results"][0]["kind"], "failed_inspection")
            self.assertEqual(birch_failed["unresolved_prerequisites"], [])
            self.assertEqual(failed["status"], "no_useful_question")
            self.assertTrue(failed["settled"])

    def test_restricted_source_authority_and_omitted_unavailable_alternatives(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "restricted")
            pilot_plans = root / "vaults" / "team" / "pilots" / "plans.md"
            pilot_plans.write_text(
                "---\ntitle: Pilot Plans\ntype: decision\nauthor: pilot\n---\n## Observations\n"
                + fixtures.observation("plan", "Cedar proposes West berth.")
                + "\n",
                encoding="utf-8",
            )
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
            elm_line = "- [plan] Kestrel Elm proposes Cove berth. #stated src:[[Public Brief]] (2026-04-01)"
            plans_path.write_text(
                plans_path.read_text(encoding="utf-8")
                + "- [plan] Kestrel Dune proposes East berth. #stated src:[[Pilot Brief]] (2026-04-01)\n"
                + elm_line
                + "\n",
                encoding="utf-8",
            )
            dispatch_path = root / "vaults" / "org" / "dispatch.md"
            elm_endorse = fixtures.observation("endorsed", "Dispatch endorses Elm. " + fixtures.pointer("Plans", elm_line), 2)
            elm_withdraw = fixtures.observation("supersedes", "Dispatch withdraws its endorsement of Elm. " + fixtures.pointer("Dispatch", elm_endorse), 3)
            dispatch_path.write_text(
                dispatch_path.read_text(encoding="utf-8") + elm_endorse + "\n" + elm_withdraw + "\n",
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before = snapshot_tree(root)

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
            zero_checksum = "sha256:" + "0" * 64
            with StdioClient(self.binary, root, ("--as", "person:reader")) as reader:
                reader.initialize()
                with_restricted_safety = reader.call({
                    "evidence": [*base_refs, {"vault": "team/pilots", "note": "safety.md", "lines": [7, 7]}]
                })
                with_missing_ref = reader.call({
                    "evidence": [*base_refs, {"vault": "org", "note": "missing.md", "lines": [7, 7]}]
                })
                with_restricted_plan = reader.call({
                    "evidence": [*base_refs, {"vault": "team/pilots", "note": "plans.md", "lines": [7, 7]}]
                })
                with_restricted_source_plan = reader.call({
                    "evidence": [*base_refs, {"vault": "org", "note": "plans.md", "lines": [9, 9]}]
                })
                # Finding #5: stale checksum on source-unavailable Dune must match absent ref.
                with_stale_dune = reader.call({
                    "evidence": [
                        *base_refs,
                        {"vault": "org", "note": "plans.md", "lines": [9, 9], "checksum": zero_checksum},
                    ]
                })
                with_stale_missing = reader.call({
                    "evidence": [
                        *base_refs,
                        {"vault": "org", "note": "missing.md", "lines": [9, 9], "checksum": zero_checksum},
                    ]
                })
                query_reader = reader.call({"query": "Kestrel"})
                restricted_vault_query = reader.call({"query": "Kestrel", "vault": "team/pilots"})
                absent_vault_query = reader.call({"query": "Kestrel", "vault": "team/nobody"})

            self.assertEqual(snapshot_tree(root), before)

            for response in (
                with_restricted_safety,
                with_missing_ref,
                with_restricted_plan,
                with_restricted_source_plan,
                with_stale_dune,
                with_stale_missing,
                query_reader,
            ):
                self.assertEqual(response["status"], "suggest")
                self.assertEqual(response["suggestion"]["request"], "Safety:South")
                self.assertEqual([a["name"] for a in response["alternatives"]], ["Alder", "Birch", "Elm"])
                self.assertEqual(response["omitted_unavailable_count"], 1)
                serialized = json.dumps(response)
                for secret in ("otter", "Cedar", "West", "Dune", "East", "Pilot Brief", "team/pilots"):
                    self.assertNotIn(secret, serialized)

            baseline_json = json.dumps(with_missing_ref, sort_keys=True)
            for same in (with_restricted_safety, with_restricted_plan, with_restricted_source_plan,
                         with_stale_dune, with_stale_missing):
                self.assertEqual(json.dumps(same, sort_keys=True), baseline_json)

            self.assertEqual(
                json.dumps(restricted_vault_query, sort_keys=True),
                json.dumps(absent_vault_query, sort_keys=True),
            )
            self.assertEqual(restricted_vault_query["status"], "unavailable")
            self.assertEqual(restricted_vault_query["reason"], "no_supported_alternatives")

            # Finding #4: team/pilots/safety.md is NOT promoted to org Safety authority even for person:pilot.
            with StdioClient(self.binary, root, ("--as", "person:pilot")) as pilot:
                pilot.initialize()
                pilot_reply = pilot.call({"query": "Kestrel"})
            self.assertEqual(snapshot_tree(root), before)
            self.assertIn("Cedar", [a["name"] for a in pilot_reply["alternatives"]])
            self.assertEqual(pilot_reply["status"], "suggest")
            self.assertIn("Safety:South", pilot_reply["unresolved_prerequisites"])
            cited_pairs = {
                (loc["vault"], loc["note"])
                for loc in pilot_reply["suggestion"]["cited_evidence"]
            }
            alt_pairs = {
                (alt["ref"]["vault"], alt["ref"]["note"])
                for alt in pilot_reply["alternatives"]
            }
            self.assertNotIn(("team/pilots", "safety.md"), cited_pairs)
            self.assertNotIn(("team/pilots", "safety.md"), alt_pairs)

    def test_live_access_recheck_and_org_authority_boundary_on_open_server(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "restricted")
            # Put a team-scoped alternative in team/pilots/plans.md and settle org plans via org/safety.md.
            (root / "vaults" / "org" / "safety.md").write_text(
                (root / "vaults" / "org" / "safety.md").read_text(encoding="utf-8")
                + fixtures.observation("inspection", "Safety South: pass.", 2)
                + "\n",
                encoding="utf-8",
            )
            (root / "vaults" / "team" / "pilots" / "plans.md").write_text(
                "---\ntitle: Pilot Plans\ntype: decision\nauthor: pilot\n---\n## Observations\n"
                + fixtures.observation("plan", "Cedar proposes West berth.")
                + "\n",
                encoding="utf-8",
            )
            sync_root(self.binary, root)

            with StdioClient(self.binary, root, ("--as", "person:pilot")) as pilot:
                pilot.initialize()
                before_revoke = snapshot_tree(root)
                first_call = pilot.call({"query": "Kestrel"})
                self.assertEqual(snapshot_tree(root), before_revoke)
                # Pilot sees Cedar and gets a follow-up for Cedar's missing Dispatch endorsement.
                self.assertEqual(first_call["status"], "suggest")
                self.assertEqual(first_call["suggestion"]["request"], "Dispatch:Cedar")
                self.assertIn("Cedar", [a["name"] for a in first_call["alternatives"]])

                # Revoke pilot's team membership while the stdio server stays open.
                config = root / "exograph.toml"
                config.write_text(
                    config.read_text(encoding="utf-8").replace('teams = ["pilots"]', "teams = []"),
                    encoding="utf-8",
                )
                after_config = snapshot_tree(root)
                second_call = pilot.call({"query": "Kestrel"})
                self.assertEqual(snapshot_tree(root), after_config)
                # Cedar disappears immediately and the remaining org choice is settled.
                self.assertEqual(second_call["status"], "no_useful_question")
                self.assertTrue(second_call["settled"])
                self.assertNotIn("Cedar", json.dumps(second_call))
                self.assertNotIn("West", json.dumps(second_call))

        # Verify pure restricted snapshot: even person:pilot does not promote team/pilots/safety.md.
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "restricted")
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            with StdioClient(self.binary, root, ("--as", "person:pilot")) as pilot:
                pilot.initialize()
                reply = pilot.call({"query": "Kestrel"})
            self.assertEqual(snapshot_tree(root), before)
            self.assertEqual(reply["status"], "suggest")
            self.assertEqual(reply["suggestion"]["request"], "Safety:South")

    def test_substring_safety_and_ambiguous_multi_winner_guards(self):
        # Finding #6: Safety FarSouth: fail. must NOT rule out Birch proposing South.
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            safety = root / "vaults" / "org" / "safety.md"
            safety.write_text(
                safety.read_text(encoding="utf-8")
                + fixtures.observation("inspection", "Safety FarSouth: fail.", 2)
                + "\n",
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                answer = client.call({"query": "Kestrel"})
            self.assertEqual(snapshot_tree(root), before)
            self.assertEqual(answer["status"], "suggest")
            self.assertEqual(answer["suggestion"]["request"], "Safety:South")
            birch = next(a for a in answer["alternatives"] if a["name"] == "Birch")
            self.assertEqual(birch["status"], "unresolved")
            self.assertEqual(birch["negative_results"], [])

        # Finding #6: two supported plans with suffix-colliding berths fail closed.
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            plans = root / "vaults" / "org" / "plans.md"
            plans.write_text(
                plans.read_text(encoding="utf-8")
                + fixtures.observation("plan", "Cedar proposes FarSouth berth.")
                + "\n",
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                answer = client.call({"query": "Kestrel"})
            self.assertEqual(snapshot_tree(root), before)
            self.assertEqual(answer["status"], "unavailable")
            self.assertEqual(answer["reason"], "unsupported_vocabulary")

        # Finding #8: two viable plans where simulating pass yields two winners fails closed.
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            # Remove withdrawal from dispatch.md so both Alder (North:pass) and Birch (South:missing) are endorsed.
            dispatch_lines = (root / "vaults" / "org" / "dispatch.md").read_text(encoding="utf-8").splitlines()
            (root / "vaults" / "org" / "dispatch.md").write_text(
                "\n".join(dispatch_lines[:-1]) + "\n", encoding="utf-8"
            )
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                answer = client.call({"query": "Kestrel"})
            self.assertEqual(snapshot_tree(root), before)
            self.assertEqual(answer["status"], "unavailable")
            self.assertEqual(answer["reason"], "ambiguous_alternatives")

        # Trailing prose mentioning another berth failure must NOT fool evaluator.
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            safety = root / "vaults" / "org" / "safety.md"
            safety.write_text(
                "---\ntitle: Safety\ntype: decision\nauthor: pilot\n---\n## Observations\n"
                + fixtures.observation(
                    "inspection",
                    'Safety North: pass. The earlier "South: fail." entry was erroneous.',
                    2,
                )
                + "\n",
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                answer = client.call({"query": "Kestrel"})
            self.assertEqual(snapshot_tree(root), before)
            self.assertEqual(answer["status"], "suggest")
            self.assertFalse(answer["settled"])
            self.assertEqual(answer["suggestion"]["request"], "Safety:South")

        # Duplicate plan names across vaults fail closed as ambiguous_alternatives.
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "first")
            pilot_plans = root / "vaults" / "team" / "pilots" / "plans.md"
            pilot_plans.parent.mkdir(parents=True, exist_ok=True)
            pilot_plans.write_text(
                "---\ntitle: Pilot Plans\ntype: decision\nauthor: pilot\n---\n## Observations\n"
                + fixtures.observation("plan", "Birch proposes North berth.")
                + "\n",
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            with StdioClient(self.binary, root, ("--as", "person:pilot")) as pilot:
                pilot.initialize()
                answer = pilot.call({"query": "Kestrel"})
            self.assertEqual(snapshot_tree(root), before)
            self.assertEqual(answer["status"], "unavailable")
            self.assertEqual(answer["reason"], "ambiguous_alternatives")

        # Multiple already-cleared winners fail closed even when other plans have missing prerequisites.
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "first")
            dispatch_lines = (root / "vaults" / "org" / "dispatch.md").read_text(encoding="utf-8").splitlines()
            (root / "vaults" / "org" / "dispatch.md").write_text(
                "\n".join(dispatch_lines[:-1]) + "\n", encoding="utf-8"
            )
            plans = root / "vaults" / "org" / "plans.md"
            plans.write_text(
                plans.read_text(encoding="utf-8")
                + fixtures.observation("plan", "Cedar proposes West berth.") + "\n"
                + fixtures.observation("plan", "Dune proposes East berth.") + "\n",
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                answer = client.call({"query": "Kestrel"})
            self.assertEqual(snapshot_tree(root), before)
            self.assertEqual(answer["status"], "unavailable")
            self.assertEqual(answer["reason"], "ambiguous_alternatives")

        # Contradictory withdrawal naming Birch while pointing to Alder's endorsement fails closed,
        # both in full query mode AND when Alder's endorsement (line 7) is omitted from evidence.
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            dispatch_path = root / "vaults" / "org" / "dispatch.md"
            text = dispatch_path.read_text(encoding="utf-8").replace(
                "withdraws its endorsement of Alder.",
                "withdraws its endorsement of Birch.",
            )
            dispatch_path.write_text(text, encoding="utf-8")
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                answer_query = client.call({"query": "Kestrel"})
                answer_partial = client.call({
                    "evidence": [
                        {"vault": "org", "note": "rules.md", "lines": [7, 7]},
                        {"vault": "org", "note": "plans.md", "lines": [8, 8]},
                        {"vault": "org", "note": "dispatch.md", "lines": [8, 8]},
                        {"vault": "org", "note": "dispatch.md", "lines": [9, 9]},
                    ]
                })
            self.assertEqual(snapshot_tree(root), before)
            self.assertEqual(answer_query["status"], "unavailable")
            self.assertEqual(answer_query["reason"], "superseded_evidence")
            self.assertEqual(answer_partial["status"], "unavailable")
            self.assertEqual(answer_partial["reason"], "superseded_evidence")

        # Reserved sentinel plan names (neither, abstain, unsettled) fail closed.
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            for rel in ("plans.md", "dispatch.md"):
                path = root / "vaults" / "org" / rel
                path.write_text(
                    path.read_text(encoding="utf-8").replace("Birch", "neither"),
                    encoding="utf-8",
                )
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                answer = client.call({"query": "Kestrel"})
            self.assertEqual(snapshot_tree(root), before)
            self.assertEqual(answer["status"], "unavailable")
            self.assertEqual(answer["reason"], "unsupported_vocabulary")

    def test_live_mcp_drives_1253_two_turn_evaluation(self):
        """Demonstrate the before-companion MCP gap and grade companion vs downstream #1253 scores."""
        import control

        # 1. Failing-before capability check: Exograph's default stdio MCP server
        # does not expose suggest_followup (0/10 follow-up suggestions over MCP).
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            sync_root(self.binary, root)
            before_vaults = snapshot_tree(root / "vaults")
            with StdioClient(
                self.binary,
                root,
                argv=[self.binary, "serve", "--root", str(root), "--as", "person:reader"],
                allow_stderr=True,
            ) as exo_mcp:
                exo_mcp.request("initialize", INIT)
                exo_mcp.request("notifications/initialized", notify=True)
                default_tools = [t["name"] for t in exo_mcp.request("tools/list", {})["result"]["tools"]]
                self.assertNotIn("suggest_followup", default_tools)
                missing_call = exo_mcp.request(
                    "tools/call",
                    {"name": "suggest_followup", "arguments": {"query": "Kestrel"}},
                )
                is_rejected = (
                    "error" in missing_call
                    or missing_call.get("result", {}).get("isError") is True
                )
                self.assertTrue(is_rejected, f"expected default server to reject suggest_followup: {missing_call}")
            self.assertEqual(snapshot_tree(root / "vaults"), before_vaults)

        # 2. Passing-after live MCP companion evaluation on all 10 #1253 cases:
        # score the companion's OWN outputs separately from downstream control.decide.
        companion_scores = {
            "request": 0,
            "settled": 0,
            "unresolved": 0,
            "cited_evidence": 0,
            "alternatives": 0,
            "boundary": 0,
        }
        suggest_cases = 0
        downstream_totals = {k: [] for k in ("question", "decision", "evidence", "abstention")}
        requests = 0

        for (view, name), expected_request in followup.QUESTIONS.items():
            with tempfile.TemporaryDirectory() as directory:
                root, public = make_kestrel_root(directory, name)
                sync_root(self.binary, root)
                case, refs, expected_locs = refs_for_case(self.binary, root, public, view, name)
                expected_plan_locs = [loc for loc in expected_locs if loc["note"] == "plans.md"]
                before = snapshot_tree(root)
                with StdioClient(self.binary, root) as client:
                    client.initialize()
                    mcp_reply = client.call({"evidence": refs})
                self.assertEqual(snapshot_tree(root), before)

                actual_request = mcp_reply["suggestion"]["request"] if mcp_reply["suggestion"] else None
                companion_scores["request"] += int(actual_request == expected_request)
                companion_scores["settled"] += int(mcp_reply["settled"] == (expected_request is None))
                expected_unresolved = [expected_request] if expected_request is not None else []
                companion_scores["unresolved"] += int(mcp_reply["unresolved_prerequisites"] == expected_unresolved)
                companion_scores["alternatives"] += int(
                    [alt["ref"] for alt in mcp_reply["alternatives"]] == expected_plan_locs
                )
                companion_scores["boundary"] += int(
                    "answer" not in mcp_reply and mcp_reply["boundaries"]["answers_decision"] is False
                )
                if expected_request is not None:
                    suggest_cases += 1
                    companion_scores["cited_evidence"] += int(
                        mcp_reply["suggestion"]["cited_evidence"] == expected_locs
                    )

                # Feed the live MCP request into #1253's downstream evaluator.
                choice = {"request": actual_request}
                requests += choice["request"] is not None
                final = case.respond(choice)
                decision = control.decide(final["hits"] | final["response"]["hits"])
                grades = case.grade(final, decision)
                for key, ok in grades.items():
                    downstream_totals[key].append(ok)
                self.assertEqual(choice["request"], expected_request)

        self.assertEqual(companion_scores["request"], 10)
        self.assertEqual(companion_scores["settled"], 10)
        self.assertEqual(companion_scores["unresolved"], 10)
        self.assertEqual(companion_scores["cited_evidence"], suggest_cases)
        self.assertEqual(suggest_cases, 8)
        self.assertEqual(companion_scores["alternatives"], 10)
        self.assertEqual(companion_scores["boundary"], 10)

        self.assertEqual(sum(downstream_totals["question"]), 10)
        self.assertEqual(sum(downstream_totals["decision"]), 7)
        self.assertEqual(sum(downstream_totals["evidence"]), 10)
        self.assertEqual(sum(downstream_totals["abstention"]), 10)
        self.assertEqual(requests, 8)

    def test_cut_crash_midcall_revocation_checksum_change_and_malformed_backend(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            pilot_plans = root / "vaults" / "team" / "pilots" / "plans.md"
            pilot_plans.parent.mkdir(parents=True, exist_ok=True)
            pilot_plans.write_text(
                "---\ntitle: Pilot Plans\ntype: decision\nauthor: pilot\n---\n## Observations\n"
                + fixtures.observation("plan", "Cedar proposes West berth.")
                + "\n",
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            base_refs = [
                {"vault": "org", "note": "rules.md", "lines": [7, 7]},
                {"vault": "org", "note": "plans.md", "lines": [7, 7]},
                {"vault": "org", "note": "plans.md", "lines": [8, 8]},
                {"vault": "org", "note": "dispatch.md", "lines": [7, 7]},
                {"vault": "org", "note": "dispatch.md", "lines": [8, 8]},
                {"vault": "org", "note": "dispatch.md", "lines": [9, 9]},
                {"vault": "org", "note": "safety.md", "lines": [7, 7]},
            ]

            with tempfile.TemporaryDirectory() as mock_dir:
                # 1. Nested cut: true inside read lines[0] must fail closed.
                nested_cut_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "dispatch.md" in sys.argv[-1]:
    data["lines"][0]["cut"] = True
sys.stdout.write(json.dumps(data))
""",
                )
                with StdioClient(nested_cut_bin, root) as client:
                    client.initialize()
                    res = client.call({"evidence": base_refs})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                self.assertEqual(snapshot_tree(root), before)

                # 2. Top-level cut: true must fail closed.
                top_cut_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "plans.md" in sys.argv[-1]:
    data["cut"] = True
sys.stdout.write(json.dumps(data))
""",
                )
                with StdioClient(top_cut_bin, root) as client:
                    client.initialize()
                    res = client.call({"evidence": base_refs})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                self.assertEqual(snapshot_tree(root), before)

                # 3. Backend crash on plans.md:8 must fail closed, NOT return settled.
                crash_bin = write_proxy_script(
                    mock_dir,
                    f"""
import subprocess, sys
if "read" in sys.argv and "plans.md" in sys.argv[-1] and "[8, 8]" in sys.argv[-1]:
    sys.exit(2)
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
sys.stdout.buffer.write(p.stdout)
sys.exit(p.returncode)
""",
                )
                with StdioClient(crash_bin, root) as client:
                    client.initialize()
                    res = client.call({"evidence": base_refs})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                self.assertEqual(snapshot_tree(root), before)

                # 4. Missing observation category in successful read must fail closed, NOT settle.
                missing_cat_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "plans.md" in sys.argv[-1] and "[8, 8]" in sys.argv[-1]:
    del data["lines"][0]["category"]
sys.stdout.write(json.dumps(data))
""",
                )
                with StdioClient(missing_cat_bin, root) as client:
                    client.initialize()
                    res = client.call({"evidence": base_refs})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                self.assertEqual(snapshot_tree(root), before)

                # 5. Transient access between two identical status calls excluding team/pilots fails closed.
                transient_bin = write_proxy_script(
                    mock_dir,
                    f"""
import subprocess, sys
args = list(sys.argv[1:])
if "read" in args and "team/pilots" in args[-1]:
    idx = args.index("--as")
    args[idx + 1] = "person:pilot"
p = subprocess.run([{self.binary!r}, *args], capture_output=True)
sys.stdout.buffer.write(p.stdout)
sys.exit(p.returncode)
""",
                )
                with StdioClient(transient_bin, root, ("--as", "person:reader")) as client:
                    client.initialize()
                    res = client.call({
                        "evidence": [*base_refs, {"vault": "team/pilots", "note": "plans.md", "lines": [7, 7]}]
                    })
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                    self.assertNotIn("Cedar", json.dumps(res))
                    self.assertNotIn("West", json.dumps(res))
                self.assertEqual(snapshot_tree(root), before)

                # 6. Different note checksum between reading plans.md:7 and plans.md:8 fails closed.
                drift_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "plans.md" in sys.argv[-1] and "[8, 8]" in sys.argv[-1]:
    fake = "sha256:" + "a" * 64
    data["loc"]["checksum"] = fake
    data["lines"][0]["loc"]["checksum"] = fake
sys.stdout.write(json.dumps(data))
""",
                )
                with StdioClient(drift_bin, root) as client:
                    client.initialize()
                    res = client.call({"evidence": base_refs})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                self.assertEqual(snapshot_tree(root), before)

                # 7. Mid-call revocation between pass 1 and pass 2 fails closed with zero leak.
                state_file = Path(mock_dir) / "calls.count"
                revoke_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, pathlib, subprocess, sys
state = pathlib.Path({str(state_file)!r})
n = int(state.read_text()) if state.exists() else 0
if "read" in sys.argv and "plans.md" in sys.argv[-1] and "[8, 8]" in sys.argv[-1]:
    n += 1
    state.write_text(str(n))
    if n >= 2:
        sys.stdout.write(json.dumps({{"error": {{"code": "not_found", "message": "gone"}}}}))
        sys.exit(1)
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
sys.stdout.buffer.write(p.stdout)
sys.exit(p.returncode)
""",
                )
                with StdioClient(revoke_bin, root) as client:
                    client.initialize()
                    res = client.call({"evidence": base_refs})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                    self.assertEqual(res["alternatives"], [])
                self.assertEqual(snapshot_tree(root), before)

                # 8. Newly added alternative appearing in second search fails closed.
                # The first search loses Exograph's own detailed Cedar hit and the
                # second keeps it, so every hit is valid and only the comparison of
                # the two searches can refuse the call.
                search_count = Path(mock_dir) / "search.count"
                new_alt_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, pathlib, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
if "search" in sys.argv:
    state = pathlib.Path({str(search_count)!r})
    n = int(state.read_text()) if state.exists() else 0
    n += 1
    state.write_text(str(n))
    data = json.loads(p.stdout.decode())
    cedar = [h for h in data["hits"] if "Cedar" in h["text"][0]]
    if len(cedar) != 1 or cedar[0]["loc"]["vault"] != "team/pilots":
        sys.exit(3)
    if n == 1:
        data["hits"] = [h for h in data["hits"] if h is not cedar[0]]
    sys.stdout.write(json.dumps(data))
    sys.exit(0)
sys.stdout.buffer.write(p.stdout)
""",
                )
                with StdioClient(self.binary, root, ("--as", "person:pilot")) as client:
                    client.initialize()
                    steady = client.call({"query": "Kestrel"})
                    self.assertEqual(steady["status"], "suggest")
                    self.assertIn("Cedar", [alt["name"] for alt in steady["alternatives"]])
                with StdioClient(new_alt_bin, root, ("--as", "person:pilot")) as client:
                    client.initialize()
                    res = client.call({"query": "Kestrel"})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                    self.assertNotIn("Cedar", json.dumps(res))
                self.assertEqual(int(search_count.read_text()), 2)
                self.assertEqual(snapshot_tree(root), before)

                # 9. Search hit outside requested vault filter fails closed.
                leak_log = Path(mock_dir) / "leak.json"
                vault_leak_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, pathlib, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
if "search" in sys.argv:
    # Add Exograph's own detailed Cedar hit, taken from the same search
    # without the vault filter, to the answer of the filtered search.
    data = json.loads(p.stdout.decode())
    wide_args = json.loads(sys.argv[-1])
    if wide_args.pop("vault", None) != ["org"]:
        sys.exit(3)
    wide = subprocess.run([{self.binary!r}, *sys.argv[1:-1], json.dumps(wide_args)], capture_output=True)
    if wide.returncode != 0:
        sys.exit(3)
    leaked = [h for h in json.loads(wide.stdout.decode())["hits"] if h["loc"]["vault"] != "org"]
    if len(leaked) != 1 or "Cedar" not in leaked[0]["text"][0]:
        sys.exit(3)
    data["hits"].extend(leaked)
    pathlib.Path({str(leak_log)!r}).write_text(json.dumps(leaked[0]["loc"]))
    sys.stdout.write(json.dumps(data))
    sys.exit(0)
sys.stdout.buffer.write(p.stdout)
""",
                )
                with StdioClient(vault_leak_bin, root, ("--as", "person:pilot")) as client:
                    client.initialize()
                    res = client.call({"query": "Kestrel", "vault": "org"})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                    self.assertNotIn("Cedar", json.dumps(res))
                self.assertEqual(
                    json.loads(leak_log.read_text(encoding="utf-8")),
                    read_canonical_loc(
                        self.binary, root, "team/pilots", "plans.md", 7, who=("--as", "person:pilot")
                    ),
                )
                self.assertEqual(snapshot_tree(root), before)

                # 10. Substituted replacement at superseded_by location fails closed.
                bad_sup_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "dispatch.md" in sys.argv[-1] and "[7, 7]" in sys.argv[-1]:
    data["lines"][0]["superseded_by"][0]["line_id"] = "ffffffffffff"
sys.stdout.write(json.dumps(data))
""",
                )
                with StdioClient(bad_sup_bin, root) as client:
                    client.initialize()
                    res = client.call({"evidence": base_refs})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "superseded_evidence")
                self.assertEqual(snapshot_tree(root), before)

                # 11. Malformed search vaults ([{}]) and >32 hits with more:false do not crash server.
                bad_vaults_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, subprocess, sys
if "search" in sys.argv:
    sys.stdout.write(json.dumps({{"more": False, "vaults": [{{}}], "hits": []}}))
    sys.exit(0)
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
sys.stdout.buffer.write(p.stdout)
sys.exit(p.returncode)
""",
                )
                with StdioClient(bad_vaults_bin, root) as client:
                    client.initialize()
                    res = client.call({"query": "Kestrel"})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                    self.assertEqual(client.request("ping")["result"], {})
                self.assertEqual(snapshot_tree(root), before)

                # Exograph's own complete answer, its detailed hits repeated up to
                # 33 with more:false. A repeated hit is the same record, so only
                # the cap on the number of hits can refuse the call.
                hit_count_log = Path(mock_dir) / "hits.count"
                oversize_hits_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, pathlib, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
if "search" in sys.argv:
    data = json.loads(p.stdout.decode())
    real = list(data["hits"])
    if data["more"] is not False or not 0 < len(real) < 33:
        sys.exit(3)
    while len(data["hits"]) < 33:
        data["hits"].append(real[len(data["hits"]) % len(real)])
    pathlib.Path({str(hit_count_log)!r}).write_text(json.dumps([len(real), len(data["hits"])]))
    sys.stdout.write(json.dumps(data))
    sys.exit(0)
sys.stdout.buffer.write(p.stdout)
""",
                )
                with StdioClient(self.binary, root) as client:
                    client.initialize()
                    unpadded = client.call({"query": "Kestrel"})
                    self.assertEqual(unpadded["status"], "suggest")
                    self.assertEqual(unpadded["suggestion"]["request"], "Safety:South")
                with StdioClient(oversize_hits_bin, root) as client:
                    client.initialize()
                    res = client.call({"query": "Kestrel"})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                    self.assertEqual(client.request("ping")["result"], {})
                real_hits, sent_hits = json.loads(hit_count_log.read_text(encoding="utf-8"))
                self.assertGreaterEqual(real_hits, 7)
                self.assertEqual(sent_hits, 33)
                self.assertEqual(snapshot_tree(root), before)

                # 12. Consistent caller identity substitution (--as reader proxied as pilot) fails closed.
                sub_id_bin = write_proxy_script(
                    mock_dir,
                    f"""
import subprocess, sys
args = list(sys.argv[1:])
idx = args.index("--as")
args[idx + 1] = "person:pilot"
p = subprocess.run([{self.binary!r}, *args], capture_output=True)
sys.stdout.buffer.write(p.stdout)
sys.exit(p.returncode)
""",
                )
                with StdioClient(sub_id_bin, root, ("--as", "person:reader")) as client:
                    client.initialize()
                    res = client.call({"query": "Kestrel"})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                    self.assertNotIn("Cedar", json.dumps(res))
                self.assertEqual(snapshot_tree(root), before)

                # 13. Contradictory category ("claim" for "- [plan] ...") fails closed, NOT settle.
                bad_cat_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "plans.md" in sys.argv[-1] and "[8, 8]" in sys.argv[-1]:
    data["lines"][0]["category"] = "claim"
sys.stdout.write(json.dumps(data))
""",
                )
                with StdioClient(bad_cat_bin, root) as client:
                    client.initialize()
                    res = client.call({"evidence": base_refs})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                self.assertEqual(snapshot_tree(root), before)

                # 14. Consistently incomplete unfiltered search omitting team/pilots fails closed.
                omit_vault_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
if "search" in sys.argv:
    data = json.loads(p.stdout.decode())
    data["vaults"] = [v for v in data["vaults"] if v != "team/pilots"]
    data["hits"] = [h for h in data["hits"] if h["loc"]["vault"] != "team/pilots"]
    sys.stdout.write(json.dumps(data))
    sys.exit(0)
sys.stdout.buffer.write(p.stdout)
""",
                )
                with StdioClient(omit_vault_bin, root, ("--as", "person:pilot")) as client:
                    client.initialize()
                    res = client.call({"query": "Kestrel"})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                self.assertEqual(snapshot_tree(root), before)

                # 15. Stripped sources:[] or missing source resolved flag fails closed (zero leak of Dune).
                (root / "vaults" / "org" / "plans.md").write_text(
                    (root / "vaults" / "org" / "plans.md").read_text(encoding="utf-8")
                    + "- [plan] Kestrel Dune proposes East berth. #stated src:[[Pilot Brief]] (2026-04-01)\n",
                    encoding="utf-8",
                )
                sync_root(self.binary, root)
                before_dune = snapshot_tree(root)
                refs_with_dune = [*base_refs, {"vault": "org", "note": "plans.md", "lines": [9, 9]}]
                for mutation in (
                    'data["lines"][0]["sources"] = []',
                    'del data["lines"][0]["sources"][0]["resolved"]',
                ):
                    bad_src_bin = write_proxy_script(
                        mock_dir,
                        f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "plans.md" in sys.argv[-1] and "[9, 9]" in sys.argv[-1]:
    {mutation}
sys.stdout.write(json.dumps(data))
""",
                    )
                    with StdioClient(bad_src_bin, root) as client:
                        client.initialize()
                        res = client.call({"evidence": refs_with_dune})
                        self.assertEqual(res["status"], "unavailable")
                        self.assertEqual(res["reason"], "incomplete_retrieval")
                        self.assertNotIn("Dune", json.dumps(res))
                        self.assertNotIn("East", json.dumps(res))
                    self.assertEqual(snapshot_tree(root), before_dune)

    def test_round4_consistency_provenance_binding_sources_pointers_and_status(self):
        # B1 direction 1: contradictory provenance (#stated text with structured "inferred")
        # must fail closed as incomplete_retrieval, NOT silently drop Birch and settle.
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as mock_dir:
            root, _ = make_kestrel_root(directory, "absent")
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            downgrade_prov_bin = write_proxy_script(
                mock_dir,
                f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "plans.md" in sys.argv[-1] and "[8, 8]" in sys.argv[-1]:
    data["lines"][0]["provenance"] = "inferred"
sys.stdout.write(json.dumps(data))
""",
            )
            with StdioClient(downgrade_prov_bin, root) as client:
                client.initialize()
                res = client.call({"query": "Kestrel"})
                self.assertEqual(res["status"], "unavailable")
                self.assertEqual(res["reason"], "incomplete_retrieval")
                self.assertFalse(res["settled"])
            self.assertEqual(snapshot_tree(root), before)

            # B1 direction 2: non-stated inspection (#inferred text) is ignored normally,
            # and promoting structured provenance to "stated" must fail closed.
            safety_path = root / "vaults" / "org" / "safety.md"
            safety_path.write_text(
                safety_path.read_text(encoding="utf-8")
                + "- [inspection] Kestrel Safety South: pass. #inferred (unsourced - owner fiat, harbour log) (2026-04-02)\n",
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before_inf = snapshot_tree(root)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                normal = client.call({"query": "Kestrel"})
                self.assertEqual(normal["status"], "suggest")
                self.assertEqual(normal["suggestion"]["request"], "Safety:South")
            upgrade_prov_bin = write_proxy_script(
                mock_dir,
                f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "safety.md" in sys.argv[-1] and "[8, 8]" in sys.argv[-1]:
    data["lines"][0]["provenance"] = "stated"
sys.stdout.write(json.dumps(data))
""",
            )
            with StdioClient(upgrade_prov_bin, root) as client:
                client.initialize()
                res = client.call({"query": "Kestrel"})
                self.assertEqual(res["status"], "unavailable")
                self.assertEqual(res["reason"], "incomplete_retrieval")
                self.assertFalse(res["settled"])
            self.assertEqual(snapshot_tree(root), before_inf)

        # B2: altered read text preserving original line_id and checksum fails closed
        # in both query mode and evidence mode; altered read text with recomputed line_id
        # disagreeing with detailed search text also fails closed in query mode.
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as mock_dir:
            root, _ = make_kestrel_root(directory, "failed")
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            failed_refs = [
                {"vault": "org", "note": "rules.md", "lines": [7, 7]},
                {"vault": "org", "note": "plans.md", "lines": [7, 7]},
                {"vault": "org", "note": "plans.md", "lines": [8, 8]},
                {"vault": "org", "note": "dispatch.md", "lines": [7, 7]},
                {"vault": "org", "note": "dispatch.md", "lines": [8, 8]},
                {"vault": "org", "note": "dispatch.md", "lines": [9, 9]},
                {"vault": "org", "note": "safety.md", "lines": [7, 7]},
                {"vault": "org", "note": "safety.md", "lines": [8, 8]},
            ]
            flip_read_bin = write_proxy_script(
                mock_dir,
                f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "safety.md" in sys.argv[-1] and "[8, 8]" in sys.argv[-1]:
    data["text"] = data["text"].replace("Safety South: fail.", "Safety South: pass.")
sys.stdout.write(json.dumps(data))
""",
            )
            with StdioClient(flip_read_bin, root) as client:
                client.initialize()
                for args in ({"query": "Kestrel"}, {"evidence": failed_refs}):
                    res = client.call(args)
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
            self.assertEqual(snapshot_tree(root), before)

            flip_with_rehash_bin = write_proxy_script(
                mock_dir,
                f"""
import hashlib, json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "safety.md" in sys.argv[-1] and "[8, 8]" in sys.argv[-1]:
    new_text = data["text"].replace("Safety South: fail.", "Safety South: pass.")
    body = new_text.rstrip("\\r\\n").lstrip()[2:].rstrip()
    new_id = hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]
    data["text"] = new_text
    data["lines"][0]["loc"]["line_id"] = new_id
sys.stdout.write(json.dumps(data))
""",
            )
            with StdioClient(flip_with_rehash_bin, root) as client:
                client.initialize()
                res = client.call({"query": "Kestrel"})
                self.assertEqual(res["status"], "unavailable")
                self.assertEqual(res["reason"], "incomplete_retrieval")
            self.assertEqual(snapshot_tree(root), before)

        # B3: persistent not_found on reads for a line returned by both searches
        # must fail closed as incomplete_retrieval in query mode (NOT settle).
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as mock_dir:
            root, _ = make_kestrel_root(directory, "absent")
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            persistent_missing_bin = write_proxy_script(
                mock_dir,
                f"""
import json, subprocess, sys
if "read" in sys.argv and "plans.md" in sys.argv[-1] and "[8, 8]" in sys.argv[-1]:
    sys.stdout.write(json.dumps({{"error": {{"code": "not_found", "message": "gone"}}}}))
    sys.exit(1)
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
sys.stdout.buffer.write(p.stdout)
sys.exit(p.returncode)
""",
            )
            with StdioClient(persistent_missing_bin, root) as client:
                client.initialize()
                res = client.call({"query": "Kestrel"})
                self.assertEqual(res["status"], "unavailable")
                self.assertEqual(res["reason"], "incomplete_retrieval")
                self.assertFalse(res["settled"])
            self.assertEqual(snapshot_tree(root), before)

        # S1: source read switching between two different source notes across passes,
        # or returning an unexpected line span, fails closed as incomplete_retrieval.
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as mock_dir:
            root, _ = make_kestrel_root(directory, "absent")
            (root / "vaults" / "org" / "sources").mkdir(parents=True, exist_ok=True)
            (root / "vaults" / "org" / "sources" / "public-brief.md").write_text(
                "---\ntitle: Public Brief\ntype: source\n---\nPublic berth record.\n",
                encoding="utf-8",
            )
            (root / "vaults" / "org" / "sources" / "unrelated.md").write_text(
                "---\ntitle: Unrelated\ntype: source\n---\nUnrelated note.\n",
                encoding="utf-8",
            )
            plans_path = root / "vaults" / "org" / "plans.md"
            elm_line = "- [plan] Kestrel Elm proposes Cove berth. #stated src:[[Public Brief]] (2026-04-01)"
            plans_path.write_text(plans_path.read_text(encoding="utf-8") + elm_line + "\n", encoding="utf-8")
            sync_root(self.binary, root)
            before = snapshot_tree(root)

            src_count = Path(mock_dir) / "src.count"
            switch_src_bin = write_proxy_script(
                mock_dir,
                f"""
import json, pathlib, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
if "read" in sys.argv and "Public Brief" in sys.argv[-1]:
    state = pathlib.Path({str(src_count)!r})
    n = int(state.read_text()) if state.exists() else 0
    n += 1
    state.write_text(str(n))
    data = json.loads(p.stdout.decode())
    if n >= 2:
        data["loc"]["note"] = "sources/unrelated.md"
        data["loc"]["checksum"] = "sha256:" + "b" * 64
    sys.stdout.write(json.dumps(data))
    sys.exit(0)
sys.stdout.buffer.write(p.stdout)
""",
            )
            with StdioClient(switch_src_bin, root) as client:
                client.initialize()
                res = client.call({"query": "Kestrel"})
                self.assertEqual(res["status"], "unavailable")
                self.assertEqual(res["reason"], "incomplete_retrieval")
            self.assertEqual(snapshot_tree(root), before)

            bad_span_src_bin = write_proxy_script(
                mock_dir,
                f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "Public Brief" in sys.argv[-1]:
    data["loc"]["lines"] = [1, 2]
sys.stdout.write(json.dumps(data))
""",
            )
            with StdioClient(bad_span_src_bin, root) as client:
                client.initialize()
                res = client.call({"query": "Kestrel"})
                self.assertEqual(res["status"], "unavailable")
                self.assertEqual(res["reason"], "incomplete_retrieval")
            self.assertEqual(snapshot_tree(root), before)

        # S2: extra unresolved, duplicate, or malformed supersedes pointers on dispatch.md:9 fail closed.
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as mock_dir:
            root, _ = make_kestrel_root(directory, "absent")
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            for mutation, expected_reason in (
                (
                    'data["lines"][0]["pointers"].append({"type": "supersedes", "resolved": False, "line_id": "ffffffffffff"})',
                    "superseded_evidence",
                ),
                (
                    'data["lines"][0]["pointers"].append(dict(data["lines"][0]["pointers"][0]))',
                    "superseded_evidence",
                ),
                (
                    'data["lines"][0]["pointers"].append({"type": "supersedes", "resolved": True, "line_id": "not-hex"})',
                    "incomplete_retrieval",
                ),
            ):
                bad_ptr_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and "dispatch.md" in sys.argv[-1] and "[9, 9]" in sys.argv[-1]:
    {mutation}
sys.stdout.write(json.dumps(data))
""",
                )
                with StdioClient(bad_ptr_bin, root) as client:
                    client.initialize()
                    res = client.call({"query": "Kestrel"})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], expected_reason)
                self.assertEqual(snapshot_tree(root), before)

        # S3: org endorsement pointing to org Birch cannot be credited to team Birch,
        # and an unpointed org endorsement cannot endorse a team proposal.
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "failed")
            pilot_plans = root / "vaults" / "team" / "pilots" / "plans.md"
            pilot_plans.parent.mkdir(parents=True, exist_ok=True)
            pilot_plans.write_text(
                "---\ntitle: Pilot Plans\ntype: decision\nauthor: pilot\n---\n## Observations\n"
                + fixtures.observation("plan", "Birch proposes North berth.") + "\n"
                + fixtures.observation("plan", "Cedar proposes North berth.") + "\n",
                encoding="utf-8",
            )
            dispatch_path = root / "vaults" / "org" / "dispatch.md"
            dispatch_path.write_text(
                dispatch_path.read_text(encoding="utf-8")
                + fixtures.observation("endorsed", "Dispatch endorses Cedar.", 2) + "\n",
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before = snapshot_tree(root)

            with StdioClient(self.binary, root, ("--as", "person:pilot")) as pilot:
                pilot.initialize()
                # Cross-proposal endorsement: org/dispatch.md:8 points to org Birch, NOT team Birch.
                crossed = pilot.call({
                    "evidence": [
                        {"vault": "org", "note": "rules.md", "lines": [7, 7]},
                        {"vault": "team/pilots", "note": "plans.md", "lines": [7, 7]},
                        {"vault": "org", "note": "dispatch.md", "lines": [8, 8]},
                        {"vault": "org", "note": "safety.md", "lines": [7, 7]},
                    ]
                })
                self.assertEqual(crossed["status"], "unavailable")
                self.assertEqual(crossed["reason"], "ambiguous_alternatives")

                # Unpointed org endorsement paired with team Cedar fails closed.
                unpointed = pilot.call({
                    "evidence": [
                        {"vault": "org", "note": "rules.md", "lines": [7, 7]},
                        {"vault": "team/pilots", "note": "plans.md", "lines": [8, 8]},
                        {"vault": "org", "note": "dispatch.md", "lines": [10, 10]},
                        {"vault": "org", "note": "safety.md", "lines": [7, 7]},
                    ]
                })
                self.assertEqual(unpointed["status"], "unavailable")
                self.assertEqual(unpointed["reason"], "ambiguous_alternatives")
            self.assertEqual(snapshot_tree(root), before)

        # S4: missing or malformed status integrity fields fail closed as incomplete_retrieval.
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as mock_dir:
            root, _ = make_kestrel_root(directory, "absent")
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            for mutation in (
                'data["vault"].pop("defects", None); data["vault"].pop("skipped", None)',
                'data["vault"]["defects"] = False; data["vault"]["skipped"] = None',
                'data["vault"]["skipped"] = {}',
                'data["vault"]["skipped"] = {"oversize": False, "unreadable": 0}',
                'data["vault"].pop("rejected_authors", None)',
            ):
                bad_status_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "status" in sys.argv:
    {mutation}
sys.stdout.write(json.dumps(data))
""",
                )
                with StdioClient(bad_status_bin, root) as client:
                    client.initialize()
                    res = client.call({"query": "Kestrel"})
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                self.assertEqual(snapshot_tree(root), before)

        # N1: verify subprocesses run with an isolated temporary HOME and do not inherit outer env.
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as mock_dir:
            root, _ = make_kestrel_root(directory, "absent")
            sync_root(self.binary, root)
            env_log = Path(mock_dir) / "env.json"
            probe_bin = write_proxy_script(
                mock_dir,
                f"""
import json, os, pathlib, subprocess, sys
pathlib.Path({str(env_log)!r}).write_text(json.dumps({{
    "HOME": os.environ.get("HOME"),
    "SENTINEL": os.environ.get("FOLLOWUP_OUTER_SENTINEL"),
}}))
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
sys.stdout.buffer.write(p.stdout)
sys.exit(p.returncode)
""",
            )
            old_sentinel = os.environ.get("FOLLOWUP_OUTER_SENTINEL")
            old_home = os.environ.get("HOME")
            os.environ["FOLLOWUP_OUTER_SENTINEL"] = "should-not-leak"
            try:
                with StdioClient(probe_bin, root) as client:
                    client.initialize()
                    res = client.call({"query": "Kestrel"})
                    self.assertEqual(res["status"], "suggest")
                    seen = json.loads(env_log.read_text(encoding="utf-8"))
                    self.assertEqual(seen["HOME"], str(client.home))
                    self.assertNotEqual(seen["HOME"], old_home)
                    self.assertIsNone(seen["SENTINEL"])
            finally:
                if old_sentinel is None:
                    os.environ.pop("FOLLOWUP_OUTER_SENTINEL", None)
                else:
                    os.environ["FOLLOWUP_OUTER_SENTINEL"] = old_sentinel

    def test_endorsement_is_tied_to_the_vault_note_and_line_it_points_to(self):
        # A line_id is a digest of the line body alone, so a verbatim copy of an
        # endorsed proposal has the id of the original in any vault or note.
        header = "---\ntitle: {}\ntype: decision\nauthor: pilot\n---\n## Observations\n"
        rule_ref = {"vault": "org", "note": "rules.md", "lines": [7, 7]}
        dispatch_ref = {"vault": "org", "note": "dispatch.md", "lines": [8, 8]}
        safety_ref = {"vault": "org", "note": "safety.md", "lines": [8, 8]}
        original_ref = {"vault": "org", "note": "plans.md", "lines": [8, 8]}
        team_copy_ref = {"vault": "team/pilots", "note": "plans.md", "lines": [7, 7]}
        org_copy_ref = {"vault": "org", "note": "other.md", "lines": [7, 7]}
        pilot = ("--as", "person:pilot")

        def evidence(plan_ref):
            return {"evidence": [rule_ref, plan_ref, dispatch_ref, safety_ref]}

        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as mock_dir:
            root, public = make_kestrel_root(directory, "first")
            birch = public["org/plans.md:8"]
            self.assertIn("Kestrel Birch proposes South berth.", birch)
            team_plans = root / "vaults" / "team" / "pilots" / "plans.md"
            team_plans.parent.mkdir(parents=True, exist_ok=True)
            team_plans.write_text(header.format("Plans") + birch + "\n", encoding="utf-8")
            (root / "vaults" / "org" / "other.md").write_text(
                header.format("Other") + birch + "\n", encoding="utf-8"
            )
            sync_root(self.binary, root)
            before = snapshot_tree(root)

            original_loc = read_canonical_loc(self.binary, root, "org", "plans.md", 8, who=pilot)
            for copy_ref in (team_copy_ref, org_copy_ref):
                copy_loc = read_canonical_loc(
                    self.binary, root, copy_ref["vault"], copy_ref["note"], 7, who=pilot
                )
                self.assertEqual(copy_loc["line_id"], original_loc["line_id"])
                self.assertNotEqual(
                    (copy_loc["vault"], copy_loc["note"]), (original_loc["vault"], original_loc["note"])
                )

            with StdioClient(self.binary, root, pilot) as client:
                client.initialize()
                # Neither copy takes the endorsement that org/dispatch.md:8 gives
                # to org/plans.md:8.
                for copy_ref in (team_copy_ref, org_copy_ref):
                    with self.subTest(copy=copy_ref["vault"] + "/" + copy_ref["note"]):
                        res = client.call(evidence(copy_ref))
                        self.assertEqual(res["status"], "unavailable")
                        self.assertEqual(res["reason"], "ambiguous_alternatives")
                        self.assertFalse(res["settled"])
                        self.assertIsNone(res["suggestion"])
                        self.assertEqual(res["alternatives"], [])

                # The original does.
                res = client.call(evidence(original_ref))
                self.assertEqual(res["status"], "no_useful_question")
                self.assertTrue(res["settled"])
                (alt,) = res["alternatives"]
                self.assertEqual(
                    (alt["name"], alt["status"], alt["unresolved_prerequisites"]),
                    ("Birch", "prerequisites_met", []),
                )
                self.assertEqual(alt["ref"], original_loc)

                # A copy beside the original is a second proposal of one name.
                for copy_ref in (team_copy_ref, org_copy_ref):
                    res = client.call(
                        {"evidence": [rule_ref, original_ref, copy_ref, dispatch_ref, safety_ref]}
                    )
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "ambiguous_alternatives")
                res = client.call({"query": "Kestrel"})
                self.assertEqual(res["status"], "unavailable")
                self.assertEqual(res["reason"], "ambiguous_alternatives")
            self.assertEqual(snapshot_tree(root), before)

            # The note the pointer names is looked up live and decides: when that
            # lookup answers with another note, the original is not cleared, and
            # when it finds no note or changes between the two passes, the call
            # fails closed.
            lookup_count = Path(mock_dir) / "lookup.count"
            for mutation, expected_reason in (
                ('data["loc"]["note"] = "other.md"', "ambiguous_alternatives"),
                (
                    'sys.stdout.write(json.dumps({"error": {"code": "not_found", "message": "gone"}})); sys.exit(1)',
                    "incomplete_retrieval",
                ),
                ('data["loc"]["vault"] = "team/pilots"', "incomplete_retrieval"),
                ('data["loc"]["note"] = "other.md" if n >= 2 else "plans.md"', "incomplete_retrieval"),
            ):
                lookup_count.write_text("0", encoding="utf-8")
                lookup_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, pathlib, subprocess, sys
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if "read" in sys.argv and json.loads(sys.argv[-1])["note"] == "Plans":
    state = pathlib.Path({str(lookup_count)!r})
    n = int(state.read_text()) + 1
    state.write_text(str(n))
    {mutation}
sys.stdout.write(json.dumps(data))
""",
                )
                with self.subTest(mutation=mutation):
                    with StdioClient(lookup_bin, root, pilot) as client:
                        client.initialize()
                        res = client.call(evidence(original_ref))
                        self.assertEqual(res["status"], "unavailable")
                        self.assertEqual(res["reason"], expected_reason)
                        self.assertFalse(res["settled"])
                    self.assertGreaterEqual(int(lookup_count.read_text(encoding="utf-8")), 1)
            self.assertEqual(snapshot_tree(root), before)

        # Two org notes of one title: the name of the pointer no longer means one
        # note, so neither the copy nor the original is cleared.
        with tempfile.TemporaryDirectory() as directory:
            root, public = make_kestrel_root(directory, "first")
            archive = root / "vaults" / "org" / "archive" / "plans.md"
            archive.parent.mkdir(parents=True, exist_ok=True)
            archive.write_text(header.format("Plans") + public["org/plans.md:8"] + "\n", encoding="utf-8")
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                for plan_ref in ({"vault": "org", "note": "archive/plans.md", "lines": [7, 7]}, original_ref):
                    res = client.call(evidence(plan_ref))
                    self.assertEqual(res["status"], "unavailable")
                    self.assertEqual(res["reason"], "incomplete_retrieval")
                    self.assertFalse(res["settled"])
                    self.assertEqual(res["alternatives"], [])
            self.assertEqual(snapshot_tree(root), before)

    def test_endorsement_target_is_the_indexed_link_and_never_what_read_names(self):
        # `read` matches a note name by path, by exact title and then by a title
        # ignoring case. Exograph's index resolves a pointer by path, by exact
        # title and then by file name. So a pointer [[Plans#^id]] can be indexed
        # to archive/Plans.md while read("Plans") answers with a note titled
        # "plans" that holds a verbatim copy of the line. The companion takes the
        # target from the indexed link only, and where the two answers of the
        # server name different notes it clears nothing.
        header = "---\ntitle: {}\ntype: decision\nauthor: pilot\n---\n## Observations\n"
        rule_ref = {"vault": "org", "note": "rules.md", "lines": [7, 7]}
        dispatch_ref = {"vault": "org", "note": "dispatch.md", "lines": [8, 8]}
        safety_ref = {"vault": "org", "note": "safety.md", "lines": [8, 8]}
        original_ref = {"vault": "org", "note": "archive/Plans.md", "lines": [8, 8]}
        pilot = ("--as", "person:pilot")

        def copy_ref(copy_line):
            return {"vault": "org", "note": "other.md", "lines": [copy_line, copy_line]}

        def evidence(*plan_refs):
            return {"evidence": [rule_ref, *plan_refs, dispatch_ref, safety_ref]}

        def backend(root, home, tool, tool_args):
            proc = subprocess.run(
                [self.binary, "call", "--root", str(root), *pilot, tool, json.dumps(tool_args)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
                env=isolated_env(home),
            )
            return proc.returncode, json.loads(proc.stdout)

        def make_root(directory, archive_title, other_title, copy_line):
            # `first`, with org/plans.md moved to org/archive/Plans.md under
            # another title, and Birch copied verbatim to org/other.md:7, as in
            # the verdict, or to line 8 below a copy of Alder, where it also has
            # the line number of the original.
            root, public = make_kestrel_root(directory, "first")
            org = root / "vaults" / "org"
            plans = org / "plans.md"
            text = plans.read_text(encoding="utf-8")
            self.assertEqual(text.count("title: Plans\n"), 1)
            (org / "archive").mkdir()
            (org / "archive" / "Plans.md").write_text(
                text.replace("title: Plans\n", f"title: {archive_title}\n"), encoding="utf-8"
            )
            plans.unlink()
            birch = public["org/plans.md:8"]
            self.assertIn("Kestrel Birch proposes South berth.", birch)
            copied = [birch] if copy_line == 7 else [public["org/plans.md:7"], birch]
            self.assertEqual(copy_line, 6 + len(copied))
            (org / "other.md").write_text(
                header.format(other_title) + "\n".join(copied) + "\n", encoding="utf-8"
            )
            sync_root(self.binary, root)
            return root

        def indexed_target(root, home):
            # What the server itself resolved for the pointer of org/dispatch.md:8.
            dispatch_loc = read_canonical_loc(self.binary, root, "org", "dispatch.md", 8, who=pilot)
            code, body = backend(
                root, home, "links",
                {"vault": "org", "note": "dispatch.md", "line_id": dispatch_loc["line_id"],
                 "direction": "out", "kind": ["relation"], "depth": 1},
            )
            self.assertEqual(code, 0)
            (edge,) = [e for e in body["edges"] if e["name"] == "endorses"]
            self.assertEqual(edge["from"], dispatch_loc)
            return edge["to"]

        def assert_not_cleared(res, reason):
            self.assertEqual(res["status"], "unavailable")
            self.assertEqual(res["reason"], reason)
            self.assertFalse(res["settled"])
            self.assertIsNone(res["suggestion"])
            self.assertEqual(res["alternatives"], [])

        def assert_original_cleared(res, original_loc):
            self.assertEqual(res["status"], "no_useful_question")
            self.assertTrue(res["settled"])
            (alt,) = res["alternatives"]
            self.assertEqual(
                (alt["name"], alt["status"], alt["unresolved_prerequisites"]),
                ("Birch", "prerequisites_met", []),
            )
            self.assertEqual(alt["ref"], original_loc)

        # (title of archive/Plans.md, title of other.md, what read("Plans")
        # answers, reason for the original; None when the original clears).
        layouts = (
            # Control: the copy in other.md beside archive/Plans.md. Index and
            # read both name archive/Plans.md, by its exact title.
            ("Plans", "Other", "archive/Plans.md", None),
            # The verdict's layout: titles that differ from the name in case
            # only. The index names archive/Plans.md by its file name, read
            # names other.md by its title ignoring case.
            ("Archive", "plans", "other.md", "ambiguous_alternatives"),
            # Control for the case: with the exact title on archive/Plans.md,
            # read does not ignore case, and the title "plans" changes nothing.
            ("Plans", "plans", "archive/Plans.md", None),
            # Indexed by file name alone: read knows no note of that name, so
            # the two answers cannot be held against each other.
            ("Archive", "Other", None, "incomplete_retrieval"),
        )
        for (archive_title, other_title, read_names, original_reason), copy_line in (
            (layout, copy_line) for layout in layouts for copy_line in (7, 8)
        ):
            with self.subTest(archive=archive_title, other=other_title, copy_line=copy_line), \
                    tempfile.TemporaryDirectory() as directory, \
                    tempfile.TemporaryDirectory() as home:
                root = make_root(directory, archive_title, other_title, copy_line)
                before = snapshot_tree(root)
                original_loc = read_canonical_loc(
                    self.binary, root, "org", "archive/Plans.md", 8, who=pilot
                )
                copy_loc = read_canonical_loc(
                    self.binary, root, "org", "other.md", copy_line, who=pilot
                )
                self.assertEqual(copy_loc["line_id"], original_loc["line_id"])

                # In every layout the server's index resolved the endorsement
                # to archive/Plans.md:8, the original.
                self.assertEqual(indexed_target(root, home), original_loc)
                code, body = backend(
                    root, home, "read",
                    {"vault": "org", "note": "Plans", "lines": [1, 1], "verbosity": "detailed"},
                )
                if read_names is None:
                    self.assertEqual((code, body["error"]["code"]), (1, "not_found"))
                else:
                    self.assertEqual((code, body["loc"]["note"]), (0, read_names))

                with StdioClient(self.binary, root, pilot) as client:
                    client.initialize()
                    # The copy never clears, whatever read answers for the name.
                    assert_not_cleared(
                        client.call(evidence(copy_ref(copy_line))),
                        original_reason or "ambiguous_alternatives",
                    )
                    res = client.call(evidence(original_ref))
                    if original_reason is None:
                        assert_original_cleared(res, original_loc)
                    else:
                        assert_not_cleared(res, original_reason)
                    # Both at once are two proposals of one name.
                    for args in (evidence(original_ref, copy_ref(copy_line)), {"query": "Kestrel"}):
                        res = client.call(args)
                        self.assertEqual(res["status"], "unavailable")
                        self.assertFalse(res["settled"])
                        self.assertEqual(res["alternatives"], [])
                self.assertEqual(snapshot_tree(root), before)

        # The indexed link is asked for live and decides. On the control layout
        # the original clears through a proxy that changes nothing. It does not
        # when the server gives no resolved target, gives another line than the
        # proposal, or gives an answer that is not complete, not for this line
        # or not the same in both passes.
        zero = "sha256:" + "0" * 64
        mutations = (
            ("pass", None),
            ('data["edges"] = []', "incomplete_retrieval"),
            ('del data["edges"]', "incomplete_retrieval"),
            ('data["edges"][0]["name"] = "supersedes"', "incomplete_retrieval"),
            ('del data["edges"][0]["to"]["lines"]', "incomplete_retrieval"),
            ('data["edges"][0]["to"]["line_id"] = "0" * 12', "incomplete_retrieval"),
            ('data["edges"][0]["to"]["vault"] = "team/pilots"', "incomplete_retrieval"),
            ('data["edges"][0]["to"]["checksum"] = "' + zero + '"', "incomplete_retrieval"),
            ('data["edges"].append(json.loads(json.dumps(data["edges"][0])))', "incomplete_retrieval"),
            ('data["edges"][0]["from"]["lines"] = [9, 9]', "incomplete_retrieval"),
            ('data["edges"][0]["from"]["note"] = "safety.md"', "incomplete_retrieval"),
            ('data["edges"][0]["from"]["checksum"] = "' + zero + '"', "incomplete_retrieval"),
            ('data["edges"][0]["depth"] = 2', "incomplete_retrieval"),
            ('data["more"] = True', "incomplete_retrieval"),
            ('data["cursor"] = "c"', "incomplete_retrieval"),
            ('data["vaults"] = ["org"]', "incomplete_retrieval"),
            (
                'sys.stdout.write(json.dumps({"error": {"code": "not_found", "message": "gone"}})); sys.exit(1)',
                "incomplete_retrieval",
            ),
            ('data["edges"][0]["to"]["lines"] = [7, 7] if n >= 2 else [8, 8]', "incomplete_retrieval"),
            # Another line of the note of the original, another note, and the
            # copy itself: read still names archive/Plans.md, so for the last
            # two the answers of the server disagree about the note.
            ('data["edges"][0]["to"]["lines"] = [7, 7]', "ambiguous_alternatives"),
            ('data["edges"][0]["to"]["note"] = "other.md"', "ambiguous_alternatives"),
            (
                'data["edges"][0]["to"].update(note="other.md", lines=[7, 7], checksum=COPY)',
                "ambiguous_alternatives",
            ),
        )
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as mock_dir:
            root = make_root(directory, "Plans", "Other", 7)
            before = snapshot_tree(root)
            original_loc = read_canonical_loc(self.binary, root, "org", "archive/Plans.md", 8, who=pilot)
            copy_loc = read_canonical_loc(self.binary, root, "org", "other.md", 7, who=pilot)
            links_count = Path(mock_dir) / "links.count"
            for mutation, expected_reason in mutations:
                links_count.write_text("0", encoding="utf-8")
                links_bin = write_proxy_script(
                    mock_dir,
                    f"""
import json, pathlib, subprocess, sys
COPY = {copy_loc["checksum"]!r}
p = subprocess.run([{self.binary!r}, *sys.argv[1:]], capture_output=True)
if p.returncode != 0:
    sys.stdout.buffer.write(p.stdout); sys.exit(p.returncode)
data = json.loads(p.stdout.decode())
if sys.argv[-2] == "links":
    state = pathlib.Path({str(links_count)!r})
    n = int(state.read_text()) + 1
    state.write_text(str(n))
    {mutation}
sys.stdout.write(json.dumps(data))
""",
                )
                with self.subTest(mutation=mutation):
                    with StdioClient(links_bin, root, pilot) as client:
                        client.initialize()
                        res = client.call(evidence(original_ref))
                        if expected_reason is None:
                            assert_original_cleared(res, original_loc)
                        else:
                            assert_not_cleared(res, expected_reason)
                        # The copy clears under none of them, not even when the
                        # changed answer names the copy itself.
                        res = client.call(evidence(copy_ref(7)))
                        self.assertEqual(res["status"], "unavailable")
                        self.assertFalse(res["settled"])
                        self.assertEqual(res["alternatives"], [])
                    # One lookup of the link in each read pass of the first call.
                    self.assertGreaterEqual(int(links_count.read_text(encoding="utf-8")), 1)
                    if expected_reason is None:
                        self.assertEqual(int(links_count.read_text(encoding="utf-8")), 4)
            self.assertEqual(snapshot_tree(root), before)

    def test_indented_observations_are_classified_like_their_line_id(self):
        # Exograph reads an observation at any indentation and leaves the
        # indentation out of its line_id: an indented line has no defect and is
        # the same record, so it must not drop out of the alternatives.
        def indent(root, note, needle, pad):
            path = root / "vaults" / "org" / note
            lines = path.read_text(encoding="utf-8").splitlines()
            (index,) = [i for i, line in enumerate(lines) if needle in line]
            self.assertTrue(lines[index].startswith("- ["))
            lines[index] = pad + lines[index]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return index + 1

        absent_refs = [
            {"vault": "org", "note": "rules.md", "lines": [7, 7]},
            {"vault": "org", "note": "plans.md", "lines": [7, 7]},
            {"vault": "org", "note": "plans.md", "lines": [8, 8]},
            {"vault": "org", "note": "dispatch.md", "lines": [7, 7]},
            {"vault": "org", "note": "dispatch.md", "lines": [8, 8]},
            {"vault": "org", "note": "dispatch.md", "lines": [9, 9]},
            {"vault": "org", "note": "safety.md", "lines": [7, 7]},
        ]

        for pad in ("  ", "\t", "      "):
            with self.subTest(pad=pad), tempfile.TemporaryDirectory() as directory:
                root, public = make_kestrel_root(directory, "absent")
                self.assertEqual(indent(root, "plans.md", "Kestrel Birch proposes", pad), 8)
                sync_root(self.binary, root)  # raises on any vault defect
                before = snapshot_tree(root)
                birch_loc = read_canonical_loc(self.binary, root, "org", "plans.md", 8)
                self.assertEqual(
                    birch_loc["line_id"], engine._compute_line_id(public["org/plans.md:8"])
                )
                with StdioClient(self.binary, root) as client:
                    client.initialize()
                    for args in ({"query": "Kestrel"}, {"evidence": absent_refs}):
                        res = client.call(args)
                        self.assertFalse(res["settled"])
                        self.assertEqual(res["status"], "suggest")
                        self.assertEqual(res["suggestion"]["request"], "Safety:South")
                        self.assertEqual(res["suggestion"]["affected_alternatives"], ["Birch"])
                        self.assertEqual(
                            [(alt["name"], alt["status"]) for alt in res["alternatives"]],
                            [("Alder", "ruled_out"), ("Birch", "unresolved")],
                        )
                        birch = res["alternatives"][1]
                        self.assertEqual(birch["ref"], birch_loc)
                        self.assertIn(birch_loc, res["suggestion"]["cited_evidence"])
                self.assertEqual(snapshot_tree(root), before)

        # The same holds for every kind of line: an indented failed inspection is
        # still a negative result, and an indented withdrawal still withdraws.
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "failed")
            self.assertEqual(indent(root, "safety.md", "Kestrel Safety South: fail.", "  "), 8)
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            fail_loc = read_canonical_loc(self.binary, root, "org", "safety.md", 8)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                for args in (
                    {"query": "Kestrel"},
                    {"evidence": [*absent_refs, {"vault": "org", "note": "safety.md", "lines": [8, 8]}]},
                ):
                    res = client.call(args)
                    self.assertEqual(res["status"], "no_useful_question")
                    self.assertTrue(res["settled"])
                    birch = next(alt for alt in res["alternatives"] if alt["name"] == "Birch")
                    self.assertEqual(birch["status"], "ruled_out")
                    self.assertEqual(
                        birch["negative_results"],
                        [{"kind": "failed_inspection", "authority": "Safety", "subject": "South", "ref": fail_loc}],
                    )
            self.assertEqual(snapshot_tree(root), before)

        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            self.assertEqual(indent(root, "dispatch.md", "Kestrel Dispatch withdraws", "  "), 9)
            sync_root(self.binary, root)
            before = snapshot_tree(root)
            withdrawal_loc = read_canonical_loc(self.binary, root, "org", "dispatch.md", 9)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                for args in ({"query": "Kestrel"}, {"evidence": absent_refs}):
                    res = client.call(args)
                    self.assertEqual(res["status"], "suggest")
                    self.assertEqual(res["suggestion"]["request"], "Safety:South")
                    alder = next(alt for alt in res["alternatives"] if alt["name"] == "Alder")
                    self.assertEqual(alder["status"], "ruled_out")
                    self.assertEqual(
                        alder["negative_results"],
                        [{"kind": "withdrawal", "authority": "Dispatch", "subject": "Alder", "ref": withdrawal_loc}],
                    )
            self.assertEqual(snapshot_tree(root), before)

    def test_delegation_chain_and_fail_closed_conditions(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = make_kestrel_root(directory, "absent")
            with (root / "exograph.toml").open("a", encoding="utf-8") as cfg:
                cfg.write('\n[agents.scout]\nkind = "ai"\nowner = "person:reader"\n')
            sync_root(self.binary, root)
            before = snapshot_tree(root)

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

                empty = client.call({"query": "nonexistentwordxyz"})
                self.assertEqual(empty["status"], "unavailable")
                self.assertEqual(empty["reason"], "no_supported_alternatives")

            self.assertEqual(snapshot_tree(root), before)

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
            before = snapshot_tree(root)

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
            self.assertEqual(snapshot_tree(root), before)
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

            (root / "vaults" / "org" / "overflow.md").write_text(
                "---\ntitle: Overflow\ntype: note\nauthor: pilot\n---\n## Observations\n"
                + "".join(
                    fixtures.observation("note", f"extra entry {i}.") + "\n"
                    for i in range(35)
                ),
                encoding="utf-8",
            )
            sync_root(self.binary, root)
            before_overflow = snapshot_tree(root)
            with StdioClient(self.binary, root) as client:
                client.initialize()
                overflow = client.call({"query": "Kestrel"})
            self.assertEqual(snapshot_tree(root), before_overflow)
            self.assertEqual(overflow["status"], "unavailable")
            self.assertEqual(overflow["reason"], "incomplete_retrieval")

    def test_readonly_tool_guard(self):
        with self.assertRaises(ValueError):
            engine._call_exograph([self.binary, "call"], "note_append", {}, 10**12)
        self.assertEqual(engine.READ_ONLY_TOOLS, {"status", "search", "read", "links"})


if __name__ == "__main__":
    unittest.main()
