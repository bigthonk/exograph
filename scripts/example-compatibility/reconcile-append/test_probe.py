"""Run directly. Set EXOGRAPH to exercise the real fixture as well."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PROBE = Path(__file__).with_name("probe.py").resolve()


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()

    def binary(self, name, script):
        path = self.home / name
        path.write_text(f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
assert Path.home() == Path.cwd() != Path({str(self.home)!r})
assert "TOKEN" not in os.environ and "EXOGRAPH_ROOT" not in os.environ
assert os.environ["PATH"] == str(Path.home() / "bin")
if args == ["--version"]:
    sys.exit(print("exograph 0.2.0"))
{script}
""")
        path.chmod(0o700)
        return path

    def probe(self, *paths, code=1):
        before = set(self.home.iterdir())
        result = subprocess.run(
            [sys.executable, "-B", PROBE, *(a for p in paths for a in ("--binary", p))],
            capture_output=True, timeout=90, text=True,
            env=dict(os.environ, HOME=str(self.home), TMPDIR=str(self.home),
                     TOKEN="private canary", EXOGRAPH_ROOT=str(self.home)),
        )
        self.assertEqual(result.returncode, code, result)
        self.assertEqual(result.stderr, "")
        self.assertNotIn(str(self.home), result.stdout)
        self.assertNotIn("canary", result.stdout)
        self.assertEqual(set(self.home.iterdir()), before)
        return json.loads(result.stdout)

    def test_exact_command_even_when_versions_match(self):
        absent = self.binary("absent", """
if args == ["reconcile-append", "--help"]:
    sys.exit('exograph: unknown command "reconcile-append"')
""")
        broken = self.binary("broken", 'sys.exit("private canary")')
        advertised = self.binary("advertised", """
if args == ["reconcile-append", "--help"]:
    sys.exit(print("exograph reconcile-append capture|check FILE --root ROOT"))
sys.exit("private canary")
""")
        missing, old, bad, no_root = self.probe(self.home / "missing", absent, broken, advertised)
        self.assertIsNone(missing["binary_sha256"])
        self.assertEqual(missing["results"][0]["status"], "missing_prerequisite")
        self.assertEqual(old["version"], "0.2.0")
        self.assertEqual(no_root["version"], old["version"])
        self.assertEqual(old["binary_sha256"], hashlib.sha256(absent.read_bytes()).hexdigest())
        self.assertEqual(old["platform"], f"{os.uname().sysname} {os.uname().machine}")
        self.assertIn("checkout_head", old)
        self.assertEqual(old["results"][0]["status"], "unavailable_command")
        self.assertEqual(bad["results"][0]["status"], "incompatible_response")
        self.assertEqual(no_root["results"][0]["status"], "missing_prerequisite")
        self.assertEqual(no_root["results"][0]["step"], "init")

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for live checks")
    def test_live_and_broken_recovery(self):
        real = Path(os.environ["EXOGRAPH"]).resolve()
        good, = self.probe(real, code=0)
        self.assertEqual(good["results"], [dict(workflow="reconcile-append", status="pass")])
        for fault, status, step in (
            ('Path("memory/extra").touch()', "incompatible_response", "check changed files"),
            ('Path(args[2]).touch()', "incompatible_response", "check changed files"),
            ('sys.exit(print(json.dumps(dict(status="matched", line=12, '
             'line_id="a" * 12, write_id="b" * 12 + ".1"))))',
             "incompatible_response", "matched"),
            ('print(json.dumps(dict(status="unresolved"))); sys.exit(1)',
             "inconclusive", "matched"),
        ):
            with self.subTest(fault=fault):
                wrapper = self.binary("wrapper", f"""
if args[:2] == ["reconcile-append", "check"] and Path("sent").exists():
    {fault}
if args[0] == "call" and "note_append" in args and "expected_checksum" in args[-1]:
    Path("sent").touch(exist_ok=False)
os.execv({str(real)!r}, sys.argv)
""")
                report, = self.probe(wrapper)
                self.assertEqual(report["results"], [
                    dict(workflow="reconcile-append", status=status, step=step)
                ])

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for live checks")
    def test_missing_evidence_never_confirms_an_answer(self):
        real = Path(os.environ["EXOGRAPH"]).resolve()
        for condition, fault, status, step in (
            ('args[0] == "call" and "read" in args', 'sys.exit("private canary")',
             "missing_prerequisite", "read"),
            ('args[:3] == ["reconcile-append", "check", "missing"]',
             'sys.exit(print(json.dumps(dict(status="unchanged"))))',
             "incompatible_response", "missing baseline"),
            ('args[:2] == ["reconcile-append", "capture"]',
             'Path(args[2]).write_text("Use oak"); sys.exit(print(json.dumps(dict(status="captured"))))',
             "incompatible_response", "private baseline"),
        ):
            with self.subTest(step=step):
                wrapper = self.binary("wrapper", f"""
if {condition}:
    {fault}
os.execv({str(real)!r}, sys.argv)
""")
                report, = self.probe(wrapper)
                self.assertEqual(report["results"], [
                    dict(workflow="reconcile-append", status=status, step=step)
                ])


if __name__ == "__main__":
    unittest.main()
