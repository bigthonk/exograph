"""Linux controls for the installed reader drill. See stale_reader.md."""
from contextlib import redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import stale_reader as drill


class Controls(unittest.TestCase):
    def test_only_an_explicit_rejection_means_absent(self):
        for code, text, expected in (
            (2, 'exograph: unknown command "codex-workflow"', "absent"),
            (1, "", "unknown"),
            (0, "Usage: exograph", "unknown"),
            (1, "  exograph codex-workflow check ROOT PERSON PROJECT", "unknown"),
            (0, "  exograph codex-workflow check ROOT PERSON PROJECT", "present"),
        ):
            with self.subTest(text=text, code=code):
                self.assertEqual(drill.classify_help(code, text), expected)

    def test_full_read_may_include_a_line_range(self):
        session = Mock()
        checksum = "sha256:" + hashlib.sha256(b"source").hexdigest()
        session.call.return_value = dict(text="source", truncated=False, loc=dict(
            vault=drill.run.TEAM, note=drill.run.SOURCE, checksum=checksum, lines=[1, 1]))
        self.assertEqual(drill.read(session, drill.run.SOURCE)["text"], "source")

    @unittest.skipUnless(sys.platform == "linux", "Linux driver")
    def test_no_image_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing"
            self.assertEqual(drill.digest(missing), "unknown")
            done = subprocess.run([sys.executable, drill.__file__, "--before", missing,
                                   "--after", missing], capture_output=True, text=True)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("unknown", done.stderr)
            self.assertNotIn(tmp, done.stderr)
            self.assertNotIn("restart=no", done.stdout)

    def test_executable_identity_is_independent_of_help(self):
        old = drill.Observation("a", "0.2.0", "present")
        new = old._replace(image="b")
        self.assertTrue(drill.needs_restart(old, new, "a", "b"))
        self.assertFalse(drill.needs_restart(old, old, "a", "a"))
        for bad in (new._replace(capability="unknown"), new._replace(image="unknown"),
                    new._replace(version="0.2.1"), old):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                drill.needs_restart(old, bad, "a", "b")


@unittest.skipUnless(sys.platform == "linux" and os.getenv("BEFORE") and os.getenv("EXOGRAPH"),
                     "set BEFORE and EXOGRAPH on Linux")
class Installed(unittest.TestCase):
    before = Path(os.getenv("BEFORE", "")).resolve()
    after = Path(os.getenv("EXOGRAPH", "")).resolve()

    def launch(self, after):
        return subprocess.run([sys.executable, drill.__file__, "--before", self.before,
                               "--after", after], capture_output=True, text=True)

    def test_identical_inputs_do_not_exercise_a_swap(self):
        done = self.launch(self.before)
        self.assertEqual(done.returncode, 1, done)
        self.assertIn("FAIL swap: expected an unchanged control and distinct swap artifacts", done.stderr)
        self.assertNotIn("PASS", done.stdout)

    def test_same_version_swap_and_stable_alias(self):
        done = self.launch(self.after)
        self.assertEqual(done.returncode, 0, done)
        self.assertEqual(done.stdout.splitlines()[-1], "PASS")
        self.assertIn("stable alias: restart=no", done.stdout)
        self.assertIn("swap: restart=yes", done.stdout)
        self.assertIn("capability=same", done.stdout)
        self.assertIn("capability=different", done.stdout)
        self.assertEqual(done.stdout.count("registration=unchanged"), 2)
        self.assertEqual(done.stdout.count("private control visible to owner"), 2)
        self.assertEqual(done.stdout.count("Friday@m2 private=hidden"), 4)
        self.assertEqual(done.stdout.count("codex-workflow=absent"), 3)
        self.assertEqual(done.stdout.count("codex-workflow=present"), 1)
        self.assertNotIn(drill.run.CANARY, done.stdout)

    def test_incomplete_or_wrong_live_answers_do_not_pass(self):
        connect = drill.Reader.connect

        def damaged(reader, proc):
            session = connect(reader, proc)
            if not reader.calls:  # Only damage the fresh session.
                return session
            call = session.call

            def change(tool, **args):
                body = call(tool, **args)
                if tool == "read" and args["note"] == drill.run.SOURCE and fault in ("source", "checksum"):
                    body["text"] = body["text"].replace("Friday", "Tuesday")
                    if fault == "source":
                        body["loc"]["checksum"] = "sha256:" + hashlib.sha256(body["text"].encode()).hexdigest()
                if tool == "read" and args["note"] == drill.run.NOTE and fault == "truncated":
                    body["truncated"] = True
                if tool == "search" and args["query"] == drill.run.PRIVATE:
                    if fault == "partial":
                        body["more"] = True
                    if fault == "leak":
                        body["hits"].append({"text": [drill.run.CANARY]})
                if tool == "search" and args["query"] == drill.run.QUERY and fault == "missing":
                    for hit in body["hits"]:
                        hit.pop("superseded_by", None)
                return body

            session.call = change
            return session

        for fault, error in (("source", "wrong source passage"), ("checksum", "inconsistent read"),
                             ("truncated", "incomplete"),
                             ("partial", "incomplete search"), ("leak", "unexpected private hit"),
                             ("missing", "superseded_by")):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as tmp:
                with patch.object(drill.Reader, "connect", damaged), redirect_stdout(io.StringIO()):
                    with self.assertRaisesRegex((KeyError, ValueError), error):
                        drill.exercise(Path(tmp).resolve(), self.before, self.after)


if __name__ == "__main__":
    unittest.main()
