"""Negative controls against live installed servers. Set EXOGRAPH to the binary."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import run


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = Path(os.environ["EXOGRAPH"]).resolve()

    def test_broken_registration(self):
        for receiver in run.CLIENTS:
            # A non-BMP path must remain valid in both JSON and TOML after the edit.
            with self.subTest(receiver=receiver), tempfile.TemporaryDirectory(prefix="farm-\U0001f350-") as tmp:
                done = subprocess.run([sys.executable, run.__file__, "--binary", self.binary,
                                       "--break-client", receiver], encoding="utf-8", capture_output=True,
                                      env=dict(os.environ, TMPDIR=tmp))
                self.assertEqual(done.returncode, 1, done)
                self.assertIn("ok  retrieval", done.stdout)
                self.assertIn(f"-> {receiver}: resolver launch failed:", done.stderr)
                self.assertIn(f"/{receiver}/missing", done.stderr)
                self.assertNotIn("PASS", done.stdout)

    def test_first_failure(self):
        # Damage one actual reply at a time, after transport checks.
        real = run.Client.connect

        def connect(client, proc):
            call = real(client, proc)
            if client.chain[0] != "person:blair":
                return call

            def damaged(tool, **arguments):
                body = call(tool, **arguments)
                damage(body, tool, arguments)
                return body

            return damaged

        def damage(body, tool, arguments):
            if stage == "retrieval" and tool == "search":
                body["hits"].clear()
            if stage == "resolution" and tool == "resolve":
                body["current"], body["previous"] = body["previous"], body["current"]
            if stage == "citation" and tool == "read":
                body["text"] = body["text"].replace("Friday", "Tuesday")
            if stage == "private search" and tool == "search" and arguments.get("query") == run.PRIVATE:
                body["hits"].append({"text": ["locker key"]})
            if stage == "privacy" and tool == "resolve" and arguments.get("query") == run.PRIVATE:
                body["reason"] = "incomplete"
            if stage == "conflict" and body.get("state") == "disputed":
                body["current"].pop()

        for stage in ("retrieval", "resolution", "citation", "private search", "privacy", "conflict"):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmp:
                with patch.object(run.Client, "connect", connect), redirect_stdout(io.StringIO()):
                    with self.assertRaisesRegex(RuntimeError, f"^{stage} failed:"):
                        run.journey(Path(tmp).resolve(), self.binary, *run.CLIENTS, broken=False)


if __name__ == "__main__":
    unittest.main()
