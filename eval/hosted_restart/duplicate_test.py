"""Regression checks for duplicate.py against the portable server."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import duplicate
import run

BINARY = Path(os.environ.get("EXOGRAPH_BINARY") or run.DEFAULT).resolve()


class Duplicate(unittest.TestCase):
    def test_matrix_in_disposable_homes(self):
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(
                [sys.executable, "-B", duplicate.__file__, "--binary", BINARY],
                env={"HOME": home, "TMPDIR": home, "PATH": os.environ["PATH"]},
                text=True, capture_output=True, timeout=300)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(result.stderr, "")
            self.assertEqual(list(Path(home).iterdir()), [])
        output = result.stdout
        for private in ("exg_", "amber", home):
            self.assertNotIn(private, output)
        self.assertEqual(output.count("PASS"), 7)
        self.assertEqual(output.count("writer acknowledged success"), 2)
        self.assertEqual(output.count("writer lost reply, outcome unknown"), 2)
        self.assertEqual(output.count("earlier outcome unknown"), 3)
        for stage in ("live", "rebuilt"):
            self.assertEqual(output.count(stage + " physical copies=1 log entries=1"), 6)
            self.assertEqual(output.count(stage + " physical copies=0 log entries=0"), 1)
        self.assertEqual(output.count("success / stale_checksum"), 3)
        self.assertEqual(output.count("success / invalid_argument(title)"), 3)
        self.assertEqual(output.count("stale_checksum / stale_checksum"), 1)
        self.assertEqual(output.count("reader verified earlier write"), 12)
        self.assertEqual(output.count("reader verified unchanged note"), 2)

    def test_one_client_call_and_two_ordered_deliveries(self):
        deliver, tool = duplicate.deliver, run.Client.tool
        order = {
            "before-ack": ["post", "post", "refusal"],
            "after-ack": ["post", "ack", "post"],
            "reconnect": ["post", "lost", "verified", "post"],
            "already-stale": ["post", "post", "refusal"],
        }
        scenarios = [(case, "existing") for case in order]
        scenarios.extend((case, "new") for case in order if case != "already-stale")
        for case, target in scenarios:
            events, requests = [], []

            def record(wire, request):
                events.append("post")
                requests.append(request)
                return deliver(wire, request)

            def observe(client, name, args, *extra):
                if name != "note_append":
                    answer = tool(client, name, args, *extra)
                    if events and name == "status" and client.label == "A":
                        events.append("verified")
                    return answer
                try:
                    answer = tool(client, name, args, *extra)
                except run.Failure as error:
                    events.append("refusal" if isinstance(error, run.ToolError) else "lost")
                    raise
                events.append("ack")
                return answer

            with self.subTest(case=case, target=target), patch.object(duplicate, "deliver", record), \
                    patch.object(run.Client, "tool", observe), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertTrue(run.check(BINARY, case + "/" + target, duplicate.exercise), output.getvalue())
                self.assertEqual(events, order[case])
                first, second = requests
                args = json.loads(first.partition(b"\r\n\r\n")[2])["params"]["arguments"]
                if target == "existing":
                    self.assertEqual(args["expected_checksum"], duplicate.checksum(duplicate.SEED))
                else:
                    self.assertEqual(args, run.APPEND)
                if case == "reconnect":
                    def session(request):
                        header, = [h for h in request.split(b"\r\n") if h.startswith(b"Mcp-Session-Id:")]
                        return header

                    self.assertTrue(session(first) != session(second))
                    second = second.replace(session(second), session(first))
                self.assertTrue(first == second, "relay changed request bytes")

    def reject(self, scenario, reason):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertFalse(run.check(BINARY, scenario, duplicate.exercise))
        self.assertIn(reason, output.getvalue())
        self.assertNotIn("PASS", output.getvalue())

    def test_refusal_does_not_replace_a_complete_read(self):
        tool = run.Client.tool
        for scenario in ("already-stale/existing", "before-ack/existing", "reconnect/new"):
            for fault in ("missing", "truncated"):
                def incomplete(client, name, args, *extra):
                    answer = tool(client, name, args, *extra)
                    if client.label == "B" and name == "read" and args["note"] == run.NOTE["note"]:
                        if fault == "missing":
                            raise run.ToolError("not_found")
                        answer["truncated"] = True
                    return answer

                with self.subTest(scenario=scenario, fault=fault), patch.object(run.Client, "tool", incomplete):
                    self.reject(scenario, "unknown outcome" if fault == "missing" else "incomplete read")

    def test_wrong_refusal_or_withheld_receipt(self):
        deliver = duplicate.deliver
        for part, reason in (("checksum", "wrong replay refusal"), ("write_id", "disagree")):
            def changed(wire, request):
                body, answer = deliver(wire, request)
                target = answer.get("error", {}) if part == "checksum" else answer
                if part in target:
                    target[part] = "wrong"
                return body, answer

            with self.subTest(part=part), patch.object(duplicate, "deliver", changed):
                self.reject("before-ack/existing", reason)

    def test_rebuilt_files_checked_independently(self):
        physical = duplicate.physical
        for fault in ("duplicate line", "missing log"):
            def changed(vault, stage):
                if stage == "rebuilt":
                    if fault == "missing log":
                        log, = (vault / ".exograph/writes").glob("*/*.jsonl")
                        log.unlink()
                    else:
                        with (vault / run.NOTE["note"]).open("a", encoding="utf-8") as note:
                            note.write(run.DECISION + "\n")
                return physical(vault, stage)

            with self.subTest(fault=fault), patch.object(duplicate, "physical", changed):
                self.reject("after-ack/new", "physical evidence changed")

    def test_unlisted_write_log_is_unknown_not_zero(self):
        physical = duplicate.physical
        with tempfile.TemporaryDirectory() as probe:
            os.chmod(probe, 0)
            try:
                os.listdir(probe)
            except PermissionError:
                pass
            else:
                self.skipTest("this user lists a folder whatever its mode")  # root
            finally:
                os.chmod(probe, 0o700)
        # The stale control has no log, so a synthetic record is hidden there.
        # A real write is hidden in the other.
        for scenario in ("already-stale/existing", "after-ack/new"):
            for when in ("live", "rebuilt"):
                for depth in range(5):
                    def denied(vault, stage):
                        if stage != when:
                            return physical(vault, stage)
                        writes = vault / ".exograph/writes"
                        if scenario.startswith("already-stale"):
                            month = writes / "2026-12"
                            month.mkdir(parents=True)
                            (month / "synthetic.jsonl").write_text('{"synthetic": true}\n', encoding="utf-8")
                        else:
                            month, = writes.iterdir()
                        log, = month.iterdir()
                        closed = (vault / run.NOTE["note"], writes.parent, writes, month, log)[depth]
                        mode = closed.stat().st_mode
                        closed.chmod(0)
                        try:
                            return physical(vault, stage)
                        finally:
                            closed.chmod(mode)  # the disposable root must still be removable

                    with self.subTest(scenario=scenario, when=when, depth=depth), \
                            patch.object(duplicate, "physical", denied), \
                            contextlib.redirect_stdout(io.StringIO()) as output:
                        self.assertFalse(run.check(BINARY, scenario, duplicate.exercise), output.getvalue())
                        text = output.getvalue()
                        self.assertNotIn("PASS", text)
                        self.assertIn(f"  {when} physical count unknown\n  FAIL unknown outcome PermissionError\n",
                                      text)
                        self.assertNotIn(when + " physical copies", text)
                        self.assertEqual(text.count("log entries="), when == "rebuilt")
                        if when == "rebuilt":
                            entries = int(scenario == "after-ack/new")
                            self.assertIn(f"live physical copies={entries} log entries={entries}", text)


if __name__ == "__main__":
    unittest.main()
