"""Negative controls for the evaluator, using only the standard library."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from decision import Decision, NOTE, SOURCE, SOURCE_PATH, append_args, checksum
from run import Client, Run, main, mcp, observe


def corrected():
    data, previous = b"", None
    for i in range(3):
        obs, = append_args(i, previous)["observations"]
        text = f"[{obs['category']}] {obs['text']} #stated (by:ana 2026-12-01)"
        data += f"- {text}\n".encode()
        line_id = sha256(text.encode()).hexdigest()[:12]
        ack = dict(NOTE, checksum=checksum(data), written=[dict(line=i+1, line_id=line_id)])
        previous = Decision(data, ack, previous)
    return previous


class Checks(unittest.TestCase):
    def test_old_correction_even_with_current_checksum(self):
        d = corrected()
        lines = [dict(loc=loc) for loc in d.locations]
        lines[0]["superseded_by"] = d.replacements
        read = dict(loc=d.note, text=d.text, lines=lines, superseded=[dict(line=1, by=d.replacements)])
        hits = [dict(line=line.copy(), text=[quote], **line) for line, quote in zip(lines, d.quotes)]
        source = dict(vault="org", note=SOURCE_PATH, checksum=checksum(SOURCE.encode()))
        edges = [{"kind": "relation", "name": "src", "from": loc, "to": source}
                 for loc in d.locations]
        edges.append({"kind": "relation", "name": "supersedes",
                      "from": d.locations[2], "to": d.locations[0]})
        self.assertTrue(d.correct("read", read))
        self.assertTrue(d.correct("search", dict(hits=hits)))
        self.assertTrue(d.correct("links", dict(edges=edges)))
        self.assertFalse(d.correct("search", dict(hits=[dict(loc=d.locations[0]), *hits[1:]])))
        self.assertFalse(d.correct("read", dict(read, lines=[])))
        self.assertFalse(d.correct("links", {}))
        self.assertFalse(d.correct("read", dict(read, loc=dict(d.note, checksum="old"))))
        old = dict(hits[0]["loc"], checksum="old")
        stale = dict(hits[0], loc=old, line=dict(lines[0], loc=old))
        self.assertFalse(d.correct("search", dict(hits=[stale, *hits[1:]])))
        self.assertFalse(d.correct("read", dict(read, truncated=True)))
        self.assertFalse(d.correct("search", dict(hits=hits, more=True)))
        self.assertFalse(d.correct("links", dict(edges=edges, cut=True)))
        edges[-1]["to"] = dict(d.locations[0], checksum="old")
        self.assertFalse(d.correct("links", dict(edges=edges)))
        read.pop("superseded")
        hits[0].pop("superseded_by")
        edges.pop()
        self.assertFalse(d.correct("read", read))
        self.assertFalse(d.correct("search", dict(hits=hits)))
        hits[0]["line"].pop("superseded_by")
        self.assertFalse(d.correct("search", dict(hits=hits)))
        self.assertFalse(d.correct("links", dict(edges=edges)))

    def test_mixed_sweeps_and_deadline(self):
        # Each tool succeeds once, but never in the same sweep.
        tick = 0

        def call(tool, args, deadline):
            nonlocal tick
            tick += 1
            return dict(ok=True, answered=tick, body=tick in (1, 2, 6))

        client = SimpleNamespace(name="reader", role="reader", call=call,
                                 run=SimpleNamespace(now=lambda: tick))
        decision = SimpleNamespace(correct=lambda tool, body: body)
        phase = dict(ack=0, deadline=6, step="mixed", clients={})
        with patch("run.time.sleep"):
            with self.assertRaises(TimeoutError):
                observe(client, decision, phase)
        row = phase["clients"]["reader"]
        self.assertIsNone(row["together_ms"])
        self.assertEqual(row["tools"]["read"], dict(first_ms=1000, stale=1))
        self.assertEqual(row["tools"]["links"], dict(first_ms=6000, stale=1))

    def test_hung_handshake_leaves_transcript_and_reaps_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            binary = root / "stalled"
            binary.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(60)\n")
            binary.chmod(0o700)
            run = Run(binary, root, 1)
            # Start the stub before timing the handshake, so a slow spawn cannot
            # substitute a pre-send deadline miss for the blocked read.
            with patch.object(mcp, "Server", return_value=mcp.Server(binary, root)):
                with self.assertRaises(TimeoutError):
                    Client(run, "lee", "lee", run.now() + run.limit)
            log = run.report["processes"]["lee"]
            self.assertNotEqual(log["code"], 0)
            self.assertTrue(log["calls"][0]["timeout"])
            self.assertNotIn("skipped", log["calls"][0])

    def test_roles_and_expired_control(self):
        run = Run("unused", Path("."), 1)
        for role in ("reader", "indexer"):
            run.clients = {name: SimpleNamespace(status=lambda deadline: role)
                           for name in ("a", "b")}
            with self.assertRaises(ValueError):
                run.roles()
        with self.assertRaises(TimeoutError):
            run.fresh.call("read", NOTE, 0)
        self.assertTrue(run.report["control_calls"][0]["timeout"])

    def test_transcript_survives_unwritable_output(self):
        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, patch.object(
                sys, "argv", ["run.py", "--out", directory]):
            with patch.object(Run, "exercise", side_effect=TimeoutError("first")):
                with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                    self.assertEqual(main(), 1)
        report = json.loads(stderr.getvalue())
        self.assertIn("first", report["error"])
        self.assertTrue(report["output_error"])

    def test_shutdown_failure_preserves_probe_error(self):
        client = Client.__new__(Client)
        client.log = {}
        with patch.object(client, "shutdown", side_effect=subprocess.TimeoutExpired("serve", 15)):
            with self.assertRaisesRegex(TimeoutError, "read"):
                try:
                    raise TimeoutError("read")
                finally:
                    client.close()
            self.assertIn("serve", client.log["shutdown_error"])
            with self.assertRaises(subprocess.TimeoutExpired):
                client.close()


if __name__ == "__main__":
    unittest.main()
