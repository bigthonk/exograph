"""Offline support check for eval/session.py's status and vault-reach question."""

import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("report.py").resolve()
FIXTURE = SCRIPT.parents[2] / "eval/current/root"
PRIVATE = "canary-975"
AGENT = "agent:reader"
PERSON = "person:alex"


class Report(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix=PRIVATE)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / PRIVATE
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.home)}
        self.binary = self.home / ("exograph-" + PRIVATE)
        self.save = self.home / ("report-" + PRIVATE)

    def command(self, *extra, person=PERSON):
        return [sys.executable, str(SCRIPT), "--binary", str(self.binary),
                "--root", str(self.root), "--as", AGENT, "--for", person, *extra]

    def check_output_privacy(self, *streams):
        for stream in streams:
            for marker in (PRIVATE, str(self.home), "Traceback", "alex", "reader",
                           "Operations", "person/", "Bearer", "verbosity"):
                self.assertNotIn(marker.encode(), stream)

    def run_report(self, *, confirm=b"save\n", person=PERSON, save=True):
        args = ["--save", str(self.save)] if save else []
        result = subprocess.run(self.command(*args, person=person), cwd=self.home,
                                env=self.env, input=confirm, capture_output=True, timeout=20)
        self.check_output_privacy(result.stdout, result.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)
        if save and confirm == b"save\n":
            saved = self.save.read_bytes()
            self.check_output_privacy(saved)
            self.assertEqual(saved, result.stdout)
            self.assertEqual(self.save.stat().st_mode & 0o777, 0o600)
            self.save.unlink()
        else:
            self.assertFalse(self.save.exists())
        return json.loads(result.stdout)

    def fake(self, body, code=0, version="0.2.0"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.binary.write_text(f"""#!/usr/bin/env python3
import sys
print("Bearer {PRIVATE}", file=sys.stderr)
if sys.argv[1:] == ["--version"]:
    print("exograph {version}")
    sys.exit(0)
assert sys.argv[1:] == {["call", "--root", str(self.root), "--as", AGENT, "--for", PERSON, "status", "{}"]!r}
sys.stdout.buffer.write({raw!r})
sys.exit({code})
""")
        self.binary.chmod(0o700)

    def status(self):
        return {
            "server": {"chain": [PERSON, AGENT], "identity_trust": "local",
                       "vaults": ["org", "person/alex", "team/" + PRIVATE],
                       "write_vaults": ["org"], "version": "0.2.0", "principal": PRIVATE},
            "totals": {"repos": 3, "behind": 1, PRIVATE: PRIVATE},
            "vault": {"notes": 0, "lines": 0, "drifted": 0, "defects": 0,
                      "rejected_authors": 0, "skipped": {"unreadable": 1, "oversize": 0}},
            "repos": [{"repo": PRIVATE, "sync_error": {"message": PRIVATE}}],
            "request": {"title": PRIVATE, "token": PRIVATE},
        }

    def test_allowlist_and_report_local_vault_ids(self):
        body = self.status()
        body["server"]["config_error"] = None
        self.fake(body)
        first = self.run_report()
        second = self.run_report(save=False)
        self.assertEqual(first["transport"], "local-call")
        self.assertEqual(first["status"], "ok")
        self.assertEqual(first["cli_version"], "0.2.0")
        self.assertEqual(first["server_version"], "0.2.0")
        self.assertEqual(first["counts"]["behind"], 1)
        self.assertEqual(first["counts"]["notes"], 0)
        self.assertEqual(first["counts"]["unreadable"], 1)
        access = first["access"]
        self.assertIs(access["private_writable"], False)
        self.assertEqual(len(set(access["read"])), 3)
        self.assertEqual(len(access["write"]), 1)
        self.assertIn(access["write"][0], access["read"])
        self.assertTrue(set(access["read"]).isdisjoint(second["access"]["read"]))

    def test_malformed_errors_and_unavailable(self):
        self.assertEqual(self.run_report()["status"], "unavailable")
        for reply, outcome in [
            (b"", "unavailable"), (PRIVATE.encode() + b"\xff", "malformed"),
            (b"[" * 2000 + PRIVATE.encode(), "malformed"),
            (b'{"server": {}, "server": {}}', "malformed"),
            ({"error": {"code": [PRIVATE], "message": PRIVATE}}, "error"),
            ({"error": {"code": PRIVATE}}, "error"),
            ({"error": {"code": "not_indexed", "message": PRIVATE}}, "not_indexed"),
        ]:
            with self.subTest(outcome=outcome):
                self.fake(reply, 1, version="0.2.0+" + PRIVATE)
                report = self.run_report()
                self.assertEqual(report["status"], outcome)
                for key in ("access", "counts", "server_version", "cli_version"):
                    self.assertIsNone(report[key])

    def test_timeout_discards_partial_output(self):
        self.binary.write_text(f"""#!/usr/bin/env python3
import sys, time
if sys.argv[1:] == ["--version"]:
    print("exograph 0.2.0")
else:
    print("{PRIVATE}", flush=True)
    time.sleep(30)
""")
        self.binary.chmod(0o700)
        report = self.run_report()
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["cli_version"], "0.2.0")
        self.assertIsNone(report["counts"])

    def test_incomplete_or_wrong_caller_is_not_negative(self):
        for change, outcome in [
            ({"cut": True}, "partial"), ({"write_vaults": None}, "partial"),
            ({"write_vaults": [PRIVATE]}, "partial"),
            ({"config_error": PRIVATE}, "config"),
            ({"chain": None}, "partial"), ({"chain": []}, "partial"),
            ({"chain": [None, AGENT]}, "partial"),
            ({"identity_trust": [PRIVATE]}, "partial"),
            ({"identity_trust": "hosted"}, "mismatch"),
            ({"chain": ["person:" + PRIVATE, AGENT]}, "mismatch"),
        ]:
            body = self.status()
            body["server"].update(change)
            self.fake(body)
            report = self.run_report()
            self.assertEqual(report["status"], outcome)
            self.assertIsNone(report["access"])
            self.assertIsNone(report["counts"])
        body = self.status()
        body["server"]["version"] = "0.2.0\n" + PRIVATE
        body["totals"].update(behind=True, repos=PRIVATE)
        del body["vault"]["notes"]
        self.fake(body)
        report = self.run_report()
        self.assertIsNone(report["server_version"])
        for field in ("repos", "behind", "notes"):
            self.assertIsNone(report["counts"][field])
        self.assertEqual(report["status"], "partial")

    def test_save_requires_confirmation_and_new_path(self):
        self.fake(self.status())
        for reply in (b"", b"no\n"):
            self.run_report(confirm=reply)
        with subprocess.Popen(self.command("--save", str(self.save)), env=self.env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as child:
            try:
                self.assertTrue(select.select([child.stderr], [], [], 10)[0])
                self.assertTrue(select.select([child.stdout], [], [], 0)[0])
                preview = os.read(child.stdout.fileno(), 4096)
                self.assertEqual(json.loads(preview)["status"], "ok")
                self.assertFalse(self.save.exists())
                rest, prompt = child.communicate(b"save\n", timeout=10)
                self.check_output_privacy(preview, rest, prompt)
                self.assertEqual(rest, b"")
                self.assertEqual(self.save.read_bytes(), preview)
                self.save.unlink()
            finally:
                if child.poll() is None:
                    child.kill()
        self.save.symlink_to(self.binary)
        result = subprocess.run(self.command("--save", str(self.save)), env=self.env,
                                input=b"save\n", capture_output=True, timeout=20)
        self.check_output_privacy(result.stdout, result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.binary.read_bytes().startswith(b"#!"))

    def test_closed_stderr_keeps_the_preview_exact(self):
        self.fake(self.status())
        command = ["sh", "-c", 'exec "$@" 2>&-', "sh", *self.command("--save", str(self.save))]
        for reply in (b"no\n", b"save\n"):
            result = subprocess.run(command, env=self.env, input=reply,
                                    capture_output=True, timeout=20)
            self.check_output_privacy(result.stdout, result.stderr)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout)["status"], "ok")
        self.assertEqual(result.stdout, self.save.read_bytes())

    def test_bad_arguments_are_private(self):
        for extra in [("--" + PRIVATE,), ("--for", "person:" + PRIVATE)]:
            result = subprocess.run(self.command(*extra), env=self.env,
                                    capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 2)
            self.check_output_privacy(result.stdout, result.stderr)

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to the portable binary")
    def test_real_status_reach_and_failures(self):
        self.binary = Path(os.environ["EXOGRAPH"]).resolve(strict=True)
        missing = self.run_report()
        self.assertEqual(missing["status"], "config")
        self.assertIsNone(missing["counts"])
        self.assertFalse(self.root.exists())
        shutil.copytree(FIXTURE, self.root)
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace("example", PRIVATE) + f"""
[[repo]]
id = "example.test/{PRIVATE}/repo"
url = "https://example.test/{PRIVATE}/repo.git"
refs = ["{PRIVATE}"]
""")
        note = self.root / "vaults/org/operations.md"
        note.write_text(note.read_text().replace("Operations", PRIVATE))
        hidden = self.root / "vaults/person/sam"
        hidden.mkdir(parents=True)
        shutil.copy(note, hidden / (PRIVATE + ".md"))
        report = self.run_report()
        self.assertEqual(report["status"], "ok")
        self.assertIsNotNone(report["cli_version"])
        self.assertEqual(report["cli_version"], report["server_version"])
        self.assertEqual(report["counts"]["notes"], 2)
        self.assertEqual(report["counts"]["behind"], 1)
        self.assertEqual(len(report["access"]["read"]), 3)
        self.assertEqual(len(report["access"]["write"]), 2)
        self.assertIs(report["access"]["private_writable"], True)
        self.assertIs(report["access"]["private_default"], True)
        refused = self.run_report(person="person:sam")
        self.assertEqual(refused["status"], "refused")
        self.assertIsNone(refused["counts"])
        config.write_text("schema = " + PRIVATE)
        broken = self.run_report()
        self.assertEqual(broken["status"], "config")
        self.assertIsNone(broken["access"])


if __name__ == "__main__":
    unittest.main()
