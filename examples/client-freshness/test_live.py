"""Portable binary exercise using the public eval/freshness timetable."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from freshness import check_answer  # noqa: E402
sys.path.insert(0, str(HERE.parents[1] / "eval/freshness"))
from decision import Decision, NOTE, SOURCE, SOURCE_PATH, append_args, seed  # noqa: E402
from run import mcp  # noqa: E402


class Live(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"HOME": tmp.name, "XDG_CONFIG_HOME": tmp.name,
                                      "GIT_CONFIG_NOSYSTEM": "1"})
        env.start()
        self.addCleanup(env.stop)

    def reader(self, binary, *options):
        return subprocess.Popen(
            [sys.executable, HERE / "check.py", "--root", self.root, "--as", "person:ben",
             "--binary", binary, *options],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    @unittest.skipUnless(os.environ.get("EXOGRAPH_BIN"), "set EXOGRAPH_BIN for the live test")
    def test_running_reader(self):
        seed(self.root)
        source = self.root / "vaults/person/ana" / SOURCE_PATH
        source.parent.mkdir(parents=True)
        source.write_text(SOURCE)
        binary = os.environ["EXOGRAPH_BIN"]
        writer = mcp.Server(binary, self.root, ["--as", "person:ana"])
        with self.reader(binary, "--attempts", "5") as reader:
            def sample(ack):
                print(json.dumps(ack), file=reader.stdin, flush=True)
                report = json.loads(reader.stdout.readline())
                print(json.dumps(report))
                return report

            def append(args):
                ok, ack, _ = writer.call("note_append", args)
                self.assertTrue(ok, ack)
                return ack

            timer = threading.Timer(30, lambda: (reader.kill(), writer.proc.kill()))
            timer.start()
            try:
                writer.handshake()
                previous = None
                for i in range(3):
                    ack = append(append_args(i, previous))
                    data = (self.root / "vaults/org" / NOTE["note"]).read_bytes()
                    previous = Decision(data, ack, previous)
                    report = sample(ack)
                    self.assertEqual(report["status"], "fresh")
                    for tool in ("read", "search", "links"):
                        self.assertEqual(report["observed"][tool], [previous.digest])
                    if i == 0:
                        first = ack
                self.assertEqual(sample(first)["status"], "stale")
                self.assertEqual(sample(ack)["status"], "fresh")
                private = append(dict(append_args(0, None), vault="person/ana"))
                for ref in (private, dict(ack, note="missing.md")):
                    report = sample(ref)
                    self.assertEqual(report["status"], "unknown")
                    self.assertEqual(report["reason"], "not_found")
                    self.assertEqual(report["observed"], {})
                reader.stdin.close()
                self.assertEqual(reader.wait(timeout=5), 1)
            finally:
                writer.close()
                writer.proc.stdout.close()
                timer.cancel()

        with self.reader(binary) as reader:
            output, _ = reader.communicate(json.dumps(ack) + "\n", timeout=10)
            self.assertEqual(json.loads(output)["status"], "fresh")
            self.assertEqual(reader.returncode, 0)

    def test_stalled_handshake(self):
        binary = self.root / "stalled"
        binary.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(10)\n")
        binary.chmod(0o700)
        ack = dict(NOTE, checksum="sha256:" + "0" * 64,
                   written=[dict(line=1, line_id="0" * 12)])
        with self.reader(binary, "--timeout", "0.1") as reader:
            output, _ = reader.communicate(json.dumps(ack) + "\n", timeout=3)
            self.assertEqual(reader.returncode, 1)
            self.assertEqual(json.loads(output)["reason"], "deadline")

    def _obs_args(self, note, text, *, vault="org", title=None, category="decision",
                  expected_checksum=None, date="2026-12-01", source_at="m1"):
        args = dict(vault=vault, note=note)
        if expected_checksum is not None:
            args["expected_checksum"] = expected_checksum
        if title is not None:
            args.update(title=title, type="project")
        obs = dict(category=category, text=text, date=date, provenance="stated",
                   sources=[dict(title="Dispatch", at=source_at)])
        return dict(args, observations=[obs])

    @unittest.skipUnless(os.environ.get("EXOGRAPH_BIN"), "set EXOGRAPH_BIN for the live test")
    def test_one_pointer_marks_both_identical_observations(self):
        seed(self.root)
        server = mcp.Server(os.environ["EXOGRAPH_BIN"], self.root, ["--as", "person:ana"])
        timer = threading.Timer(15, server.proc.kill)
        timer.start()
        try:
            server.handshake()
            args = self._obs_args("schedule.md", "Alder departs at noon.", title="Schedule")
            args["observations"] *= 2
            ok, ack, _ = server.call("note_append", args)
            self.assertTrue(ok, ack)
            first, second = ack["written"]
            line_id = first["line_id"]
            self.assertEqual(line_id, second["line_id"])
            ok, correction, _ = server.call("note_append", self._obs_args(
                "override.md", f"Alder departs at dusk. [[Schedule#^{line_id}]]",
                title="Override", category="supersedes", date="2026-12-03", source_at="m3",
            ))
            self.assertTrue(ok, correction)
            target = dict(NOTE, line_id=line_id)
            ok, body, _ = server.call("links", dict(target, direction="in", kind=["relation"]))
            self.assertTrue(ok, body)
            edge, = body["edges"]
            self.assertEqual(edge["to"]["lines"], [first["line"], first["line"]])

            def answer(session):
                ok, body, _ = session("read", dict(NOTE, verbosity="detailed"))
                self.assertTrue(ok)
                return [line["superseded_by"] for line in body["lines"]]

            report = check_answer(server.call, [target], answer, attempts=1)
            self.assertEqual(report["status"], "stable")
            self.assertEqual(report["incoming"]["edges"], 1)
            self.assertEqual(report["answer"], [[edge["from"]], [edge["from"]]])
        finally:
            server.close()
            server.proc.stdout.close()
            timer.cancel()

    @unittest.skipUnless(os.environ.get("EXOGRAPH_BIN"), "set EXOGRAPH_BIN for the live test")
    def test_interleaved_cross_note_correction_and_long_chain_live(self):
        seed(self.root)
        binary = os.environ["EXOGRAPH_BIN"]
        writer = mcp.Server(binary, self.root, ["--as", "person:ana"])
        reader = mcp.Server(binary, self.root, ["--as", "person:ben"])
        timer = threading.Timer(45, lambda: (writer.proc.kill(), reader.proc.kill()))
        timer.start()
        try:
            writer.handshake("writer")
            reader.handshake("reader")

            def append(args):
                ok, ack, _ = writer.call("note_append", args)
                self.assertTrue(ok, ack)
                return ack

            # Create target schedule.md with two lines.
            ack1 = append(self._obs_args("schedule.md", "Alder departs at noon.", title="Schedule"))
            l1 = ack1["written"][0]["line_id"]
            ack2 = append(self._obs_args(
                "schedule.md", "Alder uses platform two.",
                expected_checksum=ack1["checksum"], date="2026-12-02", source_at="m2",
            ))
            l2 = ack2["written"][0]["line_id"]
            target = [dict(vault="org", note="schedule.md", line_id=l1)]

            # 1. Quiet stable snapshot (negative result: 0 incoming replacements),
            # exercising both read and scoped notes search (vault as list).
            def quiet_answer(session):
                ok_r, rbody, _ = session("read", dict(vault="org", note="schedule.md",
                                                      verbosity="detailed"))
                self.assertTrue(ok_r)
                ok_s, sbody, _ = session("search", dict(
                    vault=["org"], path="schedule.md", scope=["notes"],
                    mode="literal", query="Alder", verbosity="detailed",
                ))
                self.assertTrue(ok_s)
                return dict(checksum=rbody["loc"]["checksum"], hits=len(sbody["hits"]))

            quiet = check_answer(
                reader.call, target, quiet_answer,
                check_incoming=True, timeout=5, attempts=3,
            )
            self.assertEqual(quiet["status"], "stable")
            self.assertEqual(quiet["reason"], "observed_stability")
            self.assertEqual(quiet["guarantee"], "observed_stability")
            self.assertIs(quiet["atomic_snapshot"], False)
            self.assertEqual(quiet["attempts"], 1)
            self.assertEqual(quiet["incoming"],
                             dict(checked=True, edges=0, depth=0, changed=False))
            self.assertEqual(quiet["answer"], dict(checksum=ack2["checksum"], hits=2))

            # 2. Unrelated edits between two reads of unchanged target stay stable.
            wrote_unrelated = False

            def answer_with_unrelated(session):
                nonlocal wrote_unrelated
                ok1, r1, _ = session("read", dict(vault="org", note="schedule.md",
                                                  verbosity="detailed"))
                self.assertTrue(ok1)
                if not wrote_unrelated:
                    wrote_unrelated = True
                    append(self._obs_args("unrelated.md", "Alder boards at gate six.",
                                          title="Unrelated", date="2026-12-03", source_at="m4"))
                    append(self._obs_args(
                        "platform_fix.md",
                        f"Alder uses platform three. [[Schedule#^{l2}]]",
                        title="PlatformFix", category="supersedes",
                        date="2026-12-03", source_at="m2",
                    ))
                ok2, r2, _ = session("read", dict(vault="org", note="schedule.md",
                                                  verbosity="concise"))
                self.assertTrue(ok2)
                self.assertEqual(r1["loc"]["checksum"], r2["loc"]["checksum"])
                return "noon"

            unrelated = check_answer(
                reader.call, target, answer_with_unrelated,
                check_incoming=True, timeout=5, attempts=3,
            )
            self.assertEqual(unrelated["status"], "stable")
            self.assertEqual(unrelated["attempts"], 1)
            self.assertEqual(unrelated["incoming"],
                             dict(checked=True, edges=0, depth=0, changed=False))

            # 3. Interleaved cross-note correction: missed when check_incoming=False.
            ack_b = append(self._obs_args("schedule_b.md", "Alder departs at noon.",
                                          title="ScheduleB"))
            lb = ack_b["written"][0]["line_id"]
            wrote_b = False

            def answer_b(session):
                nonlocal wrote_b
                ok1, r1, _ = session("read", dict(vault="org", note="schedule_b.md",
                                                  verbosity="detailed"))
                self.assertTrue(ok1)
                if not wrote_b:
                    wrote_b = True
                    append(self._obs_args(
                        "override_b.md", f"Alder departs at dusk. [[ScheduleB#^{lb}]]",
                        title="OverrideB", category="supersedes",
                        date="2026-12-03", source_at="m3",
                    ))
                ok2, r2, _ = session("read", dict(vault="org", note="schedule_b.md",
                                                  verbosity="concise"))
                self.assertTrue(ok2)
                self.assertEqual(r1["loc"]["checksum"], r2["loc"]["checksum"])
                return "dusk" if r1["lines"][0].get("superseded_by") else "noon"

            missed = check_answer(
                reader.call, [dict(vault="org", note="schedule_b.md", line_id=lb)],
                answer_b, check_incoming=False, timeout=5, attempts=1,
            )
            self.assertEqual(missed["status"], "stable")
            self.assertEqual(missed["reason"], "target_revision_only")
            self.assertEqual(missed["answer"], "noon")

            # 4. Interleaved cross-note correction on unchanged schedule.md: caught & retried!
            wrote_override = False
            override_ack = None

            def answer_schedule(session):
                nonlocal wrote_override, override_ack
                ok1, r1, _ = session("read", dict(vault="org", note="schedule.md",
                                                  verbosity="detailed"))
                self.assertTrue(ok1)
                if not wrote_override:
                    wrote_override = True
                    override_ack = append(self._obs_args(
                        "override.md", f"Alder departs at dusk. [[Schedule#^{l1}]]",
                        title="Override", category="supersedes",
                        date="2026-12-03", source_at="m3",
                    ))
                ok2, r2, _ = session("read", dict(vault="org", note="schedule.md",
                                                  verbosity="concise"))
                self.assertTrue(ok2)
                self.assertEqual(r1["loc"]["checksum"], r2["loc"]["checksum"])
                return "dusk" if r1["lines"][0].get("superseded_by") else "noon"

            recovered = check_answer(
                reader.call, target, answer_schedule,
                check_incoming=True, timeout=5, attempts=5,
            )
            self.assertEqual(recovered["status"], "stable")
            self.assertEqual(recovered["reason"], "observed_stability")
            self.assertEqual(recovered["attempts"], 2)
            self.assertEqual(recovered["answer"], "dusk")
            self.assertEqual(recovered["incoming"],
                             dict(checked=True, edges=1, depth=1, changed=False))
            self.assertNotIn(override_ack["checksum"], json.dumps(recovered))

            # 5. CLI check.py --check-incoming accepts receipt with cross-note replacement.
            receipt = dict(vault="org", note="schedule.md", checksum=ack2["checksum"],
                           written=ack2["written"])
            with self.reader(binary, "--check-incoming") as cli:
                out, _ = cli.communicate(json.dumps(receipt) + "\n", timeout=10)
                cli_report = json.loads(out)
                self.assertEqual(cli.returncode, 0, cli_report)
                self.assertEqual(cli_report["status"], "fresh")
                self.assertEqual(cli_report["guarantee"], "observed_stability")
                self.assertIs(cli_report["atomic_snapshot"], False)
                self.assertEqual(cli_report["incoming"]["edges"], 2)

            # 6. Long chain (7 hops, deeper than links depth=5) + interleaved hop 8!
            prev_title = "Override"
            prev_lid = override_ack["written"][0]["line_id"]
            for i in range(2, 8):
                hop_ack = append(self._obs_args(
                    f"chain_{i}.md",
                    f"Alder departs at stage {i}. [[{prev_title}#^{prev_lid}]]",
                    title=f"Chain{i}", category="supersedes",
                    date=f"2026-12-{i + 3:02}", source_at="m3",
                ))
                prev_title = f"Chain{i}"
                prev_lid = hop_ack["written"][0]["line_id"]

            quiet_long = check_answer(
                reader.call, target, lambda s: "stage7",
                check_incoming=True, timeout=5, attempts=3,
            )
            self.assertEqual(quiet_long["status"], "stable")
            self.assertEqual(quiet_long["attempts"], 1)
            self.assertEqual(quiet_long["incoming"],
                             dict(checked=True, edges=7, depth=7, changed=False))

            wrote_hop8 = False

            def answer_long(session):
                nonlocal wrote_hop8
                cur_note, cur_lid = "schedule.md", l1
                while True:
                    ok_l, lbody, _ = session("links", dict(
                        vault="org", note=cur_note, line_id=cur_lid,
                        direction="in", kind=["relation"], depth=1, limit=200,
                    ))
                    self.assertTrue(ok_l, lbody)
                    sups = [e for e in lbody["edges"] if e.get("name") == "supersedes"]
                    if not sups:
                        break
                    cur_note = sups[0]["from"]["note"]
                    cur_lid = sups[0]["from"]["line_id"]
                if not wrote_hop8:
                    wrote_hop8 = True
                    append(self._obs_args(
                        "chain_8.md",
                        f"Alder departs at stage 8. [[{prev_title}#^{prev_lid}]]",
                        title="Chain8", category="supersedes",
                        date="2026-12-12", source_at="m3",
                    ))
                ok_r, rbody, _ = session("read", dict(
                    vault="org", note=cur_note, verbosity="detailed",
                ))
                self.assertTrue(ok_r, rbody)
                return "stage 8" if "stage 8" in rbody["text"] else "stage 7"

            long_recovered = check_answer(
                reader.call, target, answer_long,
                check_incoming=True, timeout=5, attempts=5,
            )
            self.assertEqual(long_recovered["status"], "stable")
            self.assertEqual(long_recovered["attempts"], 2)
            self.assertEqual(long_recovered["answer"], "stage 8")
            self.assertEqual(long_recovered["incoming"],
                             dict(checked=True, edges=8, depth=8, changed=False))

            capped = check_answer(
                reader.call, target, lambda s: "stage8",
                check_incoming=True, timeout=5, attempts=3, max_depth=5,
            )
            self.assertEqual(capped["status"], "unknown")
            self.assertEqual(capped["reason"], "chain_limit")
            self.assertEqual(capped["attempts"], 1)
            self.assertIsNone(capped["answer"])
        finally:
            writer.close()
            reader.close()
            writer.proc.stdout.close()
            reader.proc.stdout.close()
            timer.cancel()

    @unittest.skipUnless(os.environ.get("EXOGRAPH_BIN"), "set EXOGRAPH_BIN for the live test")
    def test_revoked_access_and_boundaries_live(self):
        config = (
            'schema = 2\norganisation = "rail"\n'
            '[people.ana]\nteams = ["ops"]\n'
            '[people.ben]\n'
        )
        (self.root / "exograph.toml").write_text(config)
        for vault in ("org", "team/ops", "person/ana"):
            src = self.root / "vaults" / vault / SOURCE_PATH
            src.parent.mkdir(parents=True)
            src.write_bytes(SOURCE.encode())

        binary = os.environ["EXOGRAPH_BIN"]
        ana = mcp.Server(binary, self.root, ["--as", "person:ana"])
        ben = mcp.Server(binary, self.root, ["--as", "person:ben"])
        timer = threading.Timer(30, lambda: (ana.proc.kill(), ben.proc.kill()))
        timer.start()
        try:
            ana.handshake("ana")
            ben.handshake("ben")
            ok1, ops_ack, _ = ana.call("note_append", self._obs_args(
                "ops.md", "Alder departs at noon.", vault="team/ops", title="Ops",
            ))
            self.assertTrue(ok1, ops_ack)
            ok2, priv_ack, _ = ana.call("note_append", self._obs_args(
                "secret.md", "Alder departs at noon.", vault="person/ana", title="Secret",
            ))
            self.assertTrue(ok2, priv_ack)

            # Inaccessible private vault and missing note give identical unknown/not_found.
            for tgt in ([dict(vault="person/ana", note="secret.md")],
                        [dict(vault="org", note="missing.md")]):
                rep = check_answer(ben.call, tgt, lambda s: "x",
                                   check_incoming=True, timeout=5, attempts=1)
                self.assertEqual(rep["status"], "unknown")
                self.assertEqual(rep["reason"], "not_found")
                self.assertIsNone(rep["answer"])
                self.assertEqual(rep["observed"], {})
                self.assertEqual(rep["incoming"],
                                 dict(checked=False, edges=None, depth=None, changed=None))

            # Simulated mid-answer access loss: exograph serve loads exograph.toml at
            # startup, so we switch the reader adapter from Ana (team/ops member) to Ben
            # (no team/ops access) before the closing check.
            revoked = False

            def switching_call(tool, args):
                return (ben if revoked else ana).call(tool, args)

            def answer_ops(session):
                nonlocal revoked
                ok, body, _ = session("read", dict(vault="team/ops", note="ops.md",
                                                   verbosity="detailed"))
                self.assertTrue(ok, body)
                revoked = True
                return "noon"

            revoked_report = check_answer(
                switching_call,
                [dict(vault="team/ops", note="ops.md", line_id=ops_ack["written"][0]["line_id"])],
                answer_ops, check_incoming=True, timeout=5, attempts=2,
            )
            self.assertEqual(revoked_report["status"], "unknown")
            self.assertEqual(revoked_report["reason"], "not_found")
            self.assertIsNone(revoked_report["answer"])
            self.assertEqual(revoked_report["incoming"],
                             dict(checked=False, edges=None, depth=None, changed=None))
        finally:
            ana.close()
            ben.close()
            ana.proc.stdout.close()
            ben.proc.stdout.close()
            timer.cancel()


if __name__ == "__main__":
    unittest.main()
