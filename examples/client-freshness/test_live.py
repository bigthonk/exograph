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


if __name__ == "__main__":
    unittest.main()
