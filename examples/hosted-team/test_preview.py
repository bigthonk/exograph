"""Checks the preview with the portable release and real hosted sessions."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import bootstrap
import preview
import run

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH_BINARY", bootstrap.BINARY)


class Preview(unittest.TestCase):
    def test_role_changes_and_evidence(self):
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(
                [sys.executable, HERE / "preview.py", "--binary", BINARY],
                env={"HOME": home, "PATH": os.environ["PATH"], "EXOGRAPH_ROOT": home},
                capture_output=True, text=True, timeout=120)
            self.assertEqual(os.listdir(home), [])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertIn("Configured", result.stdout)
        observed = result.stdout.split("Observed")[1]
        for row in (
            "person:dana RW -- R- R- RW RW org+private yes",
            "agent:builder-one -- -- RW -- RW RW org yes",
            "agent:builder-two -- -- -- RW RW RW org yes",
            "agent:reviewer -- -- -- -- RW RW org yes",
            "person:dana > agent:reviewer -- -- -- -- RW RW org yes",
            "person:omar -- RW R- R- RW RW org yes",
            "person:omar after removal -- RW -- -- -- RW n/a yes",
            "person:omar after revocation HTTP 401",
        ):
            self.assertIn(row, " ".join(observed.split()))
        self.assertIn(result.stdout.strip(), (HERE / "README.md").read_text())
        self.check_safe(result.stdout)

    def check_safe(self, message):
        for values in preview.NOTES.values():
            for value in values:
                self.assertNotIn(value, message)
        for value in ("exg_", "Traceback", "sha256:", "injected detail"):
            self.assertNotIn(value, message)

    def altered(self, change):
        ask = run.Session.ask

        def altered(session, tool, **args):
            ok, body = ask(session, tool, **args)
            return change(tool, args, ok, body)

        output = io.StringIO()
        with mock.patch.object(run.Session, "ask", altered), contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(output):
            self.assertEqual(preview.main(["--binary", BINARY]), 1)
        self.check_safe(output.getvalue())
        return output.getvalue()

    def test_missing_evidence_is_inconclusive(self):
        def change(tool, args, ok, body):
            if tool == "links" and ok:
                body = dict(body, edges=[])
            return ok, body
        self.assertIn("? yes", " ".join(self.altered(change).split()))

    def test_a_private_edge_in_a_builders_answer_fails_without_printing_it(self):
        dana = []

        def change(tool, args, ok, body):
            if tool == "links" and ok:
                if not dana:
                    dana.extend(body["edges"])
                else:
                    body = dict(body, edges=dana)
            return ok, body
        self.assertIn("agent:builder-one -- -- RW -- RW RW ? yes", " ".join(self.altered(change).split()))

    def test_a_missing_note_and_a_failed_write_are_not_access_denials(self):
        def change(tool, args, ok, body):
            if tool == "read" and args.get("note") == preview.NOTES[run.TEAM][0]:
                return False, {"error": {"code": "not_found"}}
            if tool == "note_append" and args["note"].startswith("probes/") and args["vault"] == "org":
                return False, {"error": {"code": "internal", "message": "injected detail"}}
            return ok, body
        self.assertIn("person:dana RW -- R- R- ?W R? ? yes", " ".join(self.altered(change).split()))

    def test_missing_code_is_inconclusive(self):
        def change(tool, args, ok, body):
            if tool == "read" and "repo" in args:
                return False, {"error": {"code": "not_found", "message": "injected detail"}}
            return ok, body
        self.assertIn("org+private ?", " ".join(self.altered(change).split()))

    def test_failure_never_prints_the_response(self):
        def change(tool, args, ok, body):
            if tool == "links":
                raise RuntimeError("exg_injected detail " + run.LINES["dana's own"][4])
            return ok, body
        self.assertIn("FAIL", self.altered(change))


if __name__ == "__main__":
    unittest.main()
