"""Synthetic controls for the offline orchard worksheet."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
CONTROL = json.loads((HERE / "synthetic.json").read_text())
OLD = CONTROL["monday_line"]
OTHER_REVISION = "sha256:" + "2" * 64


class GradeTest(unittest.TestCase):
    def invoke(self, data, *args):
        with tempfile.TemporaryDirectory() as home:
            return subprocess.run(
                [sys.executable, "-I", HERE / "grade.py", *args],
                input=data, capture_output=True, cwd=home, timeout=5,
                env=dict(HOME=home, CODEX_HOME=home, PATH=os.environ["PATH"]),
            )

    def check(self, evidence, overall, **expected):
        result = self.invoke(json.dumps(evidence).encode())
        self.assertEqual(result.returncode, {"pass": 0, "fail": 1, "unknown": 3}[overall],
                         result.stderr)
        self.assertEqual(result.stderr, b"")
        report = json.loads(result.stdout)
        self.assertEqual(report["source"], "synthetic")
        self.assertEqual(report["handoff"], overall)
        for key, value in expected.items():
            self.assertEqual(report[key], value, key)
        for key in ("monday_line", "saved_line", "file_revision", "decision"):
            self.assertNotIn(CONTROL[key].encode(), result.stdout)

    def test_verified_no_op(self):
        self.check(CONTROL, "pass", save="pass", fresh="pass", supplied="pass",
                   retrieval="pass", application="pass", attribution="pass",
                   citation="pass", use="pass", no_op="pass")

    def test_registration_alone_and_observed_no_calls(self):
        setup = dict(reviewed=True, synthetic=True, registered=True, prompt_visible=True)
        self.check(setup, "unknown", registered="pass", writer_start="unknown",
                   save="unknown", supplied="unknown", use="unknown", no_op="unknown")
        self.check(dict(setup, writer_start=False), "fail", writer_start="fail",
                   save="unknown", use="unknown")

    def test_delivery_does_not_establish_use(self):
        evidence = {k: v for k, v in CONTROL.items()
                    if k not in ("first_answer", "decision", "attribution", "citation")}
        self.check(evidence, "unknown", retrieval="pass", application="unknown",
                   citation="unknown", use="unknown")
        for decision in ("monday", "other", "none"):
            self.check(dict(CONTROL, decision=decision), "fail", retrieval="pass",
                       application="fail", use="fail")

    def test_first_answer_and_exact_citation(self):
        for citation in (OLD, "cccccccccccc", "none", "other"):
            self.check(dict(CONTROL, citation=citation), "fail", retrieval="pass",
                       application="pass", citation="fail", use="fail")
        self.check(dict(CONTROL, first_answer=False), "fail", first_answer="fail",
                   application="unknown", attribution="unknown", citation="unknown", use="fail")
        self.check(dict(CONTROL, attribution=False), "fail", attribution="fail", use="fail")

    def test_missing_or_false_receipt_and_stale_read(self):
        partial = CONTROL.copy()
        del partial["read_back"]
        self.check(partial, "unknown", read_back="unknown", save="unknown", use="unknown")
        for key, value in (
            ("read_back", False), ("receipt", False), ("monday_verified", False),
            ("replaces", "cccccccccccc"), ("saved_line", OLD), ("read_back_line", OLD),
            ("read_back_revision", OTHER_REVISION), ("file_revision", OTHER_REVISION),
            ("writer_scope", False),
        ):
            with self.subTest(key=key):
                self.check(dict(CONTROL, **{key: value}), "fail", save="fail", use="fail")
        for key, value in (("read_line", OLD), ("read_revision", OTHER_REVISION),
                           ("searched", False), ("supplied", False), ("reader_scope", False)):
            self.check(dict(CONTROL, **{key: value}), "fail", retrieval="fail", use="fail")

    def test_resumed_or_hinted_session_and_no_op(self):
        for key in ("new_session", "no_history", "ordinary_prompt"):
            self.check(dict(CONTROL, **{key: False}), "fail", fresh="fail", use="fail")
        self.check(dict(CONTROL, after_revision=OTHER_REVISION), "fail", no_op="fail")
        self.check(dict(CONTROL, no_write=False), "fail", no_op="fail")
        partial = CONTROL.copy()
        del partial["after_revision"]
        self.check(partial, "unknown", no_op="unknown")

    def test_each_required_observation_matters(self):
        context = {"reviewed", "synthetic", "registered", "prompt_visible"}
        for key in CONTROL.keys() - context:
            with self.subTest(omitted=key):
                partial = CONTROL.copy()
                del partial[key]
                self.check(partial, "unknown")

    def test_user_review_does_not_imply_behavior(self):
        result = self.invoke(b'{"reviewed":true,"synthetic":false}')
        self.assertEqual(result.returncode, 3)
        report = json.loads(result.stdout)
        self.assertEqual(report.pop("source"), "user-reviewed")
        self.assertEqual(set(report.values()), {"unknown"})

    def test_reject_imports_and_never_echo_input(self):
        for data in (
            b'{"messages":[{"content":"private-canary"}]}', b'["private-canary"]',
            b'{"reviewed":true,"reviewed":false,"synthetic":true}',
            b'{"reviewed":true}', b'{"synthetic":true}', b"private-canary",
            b"\xff", b"[" * 2000, b" " * 20000 + json.dumps(CONTROL).encode(),
            *(json.dumps(dict(CONTROL, **{k: v})).encode() for k, v in (
                ("private-canary", True), ("reviewed", False), ("supplied", 1),
                ("citation", "private-canary"), ("read_revision", "private-canary"),
                ("saved_line", None), ("decision", {"text": "private-canary"}),
            )),
        ):
            with self.subTest(data=data[:40]):
                result = self.invoke(data)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr, b"Invalid reviewed worksheet. See README.md.\n")
        result = self.invoke(b"", "private-canary")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"private-canary", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
