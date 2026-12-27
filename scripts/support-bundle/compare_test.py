"""Offline comparisons for the status and vault-reach question in eval/session.py."""

import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("compare.py").resolve()
FIXTURE = SCRIPT.parents[2] / "eval/current/root"
PRIVATE = "private-canary-276"
LABEL = "a4" * 12
MCP = {"transport": "mcp-stdio", "status": "interrupted"}


def healthy():
    return {"transport": "local-call", "status": "ok", "cli_version": "0.2.0",
            "server_version": "0.2.0", "counts": {"notes": 7654321},
            "access": {"read": [LABEL, "bc" * 12], "write": [LABEL],
                       "private_writable": True, "private_default": True}}


class Compare(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix=PRIVATE)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = {"HOME": str(self.home), "PATH": os.environ["PATH"]}
        self.left, self.right, self.save = (self.home / name for name in ("a", "b", "out"))
        self.command = [sys.executable, str(SCRIPT), str(self.left), str(self.right)]
        self.left.write_text(json.dumps(healthy()))
        self.right.write_text(json.dumps(MCP))

    def private(self, *streams, report=False):
        for stream in streams:
            if not report:
                self.assertNotRegex(stream, rb"[0-9a-f]{24}")
            for marker in (PRIVATE, str(self.home), "7654321", "Operations",
                           "Bearer", "person/", "alex", "reader", "Traceback"):
                self.assertNotIn(marker.encode(), stream)

    def compare(self, *options, reply=b"", fails=False):
        result = subprocess.run([*self.command, *options], input=reply, capture_output=True,
                                cwd=self.home, env=self.env, timeout=10)
        self.private(result.stdout, result.stderr)
        if fails:
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(result.stdout)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_cli_and_interrupted_mcp(self):
        result = self.compare()
        self.assertEqual(result["protocol"], {"left": "local-call", "right": "mcp-stdio",
                                              "comparison": "different"})
        self.assertEqual(result["status"]["left"], "ok")
        self.assertEqual(result["status"]["right"], "interrupted")
        for key in ("cli_version", "server_version", "identity_matches", "readable_vaults",
                    "writable_vaults", "private_default", "private_writable"):
            self.assertIsNone(result[key]["right"])
            self.assertEqual(result[key]["comparison"], "unobserved")
        self.assertIsNone(result["same_root"])
        self.assertFalse(self.save.exists())

    def test_coincident_labels_never_link_reports(self):
        self.right.write_bytes(self.left.read_bytes())
        coincident = self.compare()
        self.assertIsNone(coincident["same_root"])
        other = healthy()
        other["access"].update(read=["01" * 12, "02" * 12], write=["02" * 12])
        self.right.write_text(json.dumps(other))
        self.assertEqual(self.compare(), coincident)
        self.assertEqual(coincident["readable_vaults"]["comparison"], "same")
        self.assertIs(coincident["identity_matches"]["left"], True)

    def test_partial_and_mismatch(self):
        other = healthy()
        other.update(status="partial", server_version=None, cli_version="0.2.1")
        other["access"].update(read=[], write=[], private_default=False, private_writable=False)
        self.right.write_text(json.dumps(other))
        result = self.compare()
        self.assertEqual(result["cli_version"]["comparison"], "different")
        self.assertEqual(result["server_version"]["comparison"], "unobserved")
        self.assertIs(result["identity_matches"]["right"], True)
        self.assertIs(result["private_default"]["right"], False)
        self.assertEqual(result["readable_vaults"]["right"], 0)
        self.assertEqual(result["writable_vaults"]["comparison"], "different")
        other.update(access=None, counts=None)
        for status in ("partial", "unavailable", "refused", "mismatch"):
            self.right.write_text(json.dumps(dict(other, status=status)))
            result = self.compare()
            self.assertIs(result["identity_matches"]["right"], False if status == "mismatch" else None)
            self.assertIsNone(result["readable_vaults"]["right"])
            self.assertEqual(result["private_default"]["comparison"], "unobserved")
        self.left.write_text(json.dumps(MCP))
        self.assertEqual(self.compare()["server_version"]["comparison"], "unobserved")

    def test_explicit_roots_only(self):
        one = shutil.copytree(FIXTURE, self.home / "one")
        two = shutil.copytree(FIXTURE, self.home / "two")
        alias = self.home / "alias"
        alias.symlink_to(one)
        for path, expected in ((alias, True), (two, False), (self.home, None),
                               (self.home / "missing", None)):
            self.assertIs(self.compare("--verified-local-roots", one, path)["same_root"], expected)
        self.right.write_text(json.dumps(dict(MCP, transport="mcp-http")))
        result = self.compare("--verified-local-roots", one, alias)
        self.assertIsNone(result["same_root"])
        self.assertEqual(result["protocol"]["right"], "mcp-http")

    def test_relative_root_is_unknown_and_config_symlinks_are_followed(self):
        one = shutil.copytree(FIXTURE, self.home / "one")
        config = one / "exograph.toml"
        config.rename(one / "config")
        config.symlink_to("config")
        self.assertIs(self.compare("--verified-local-roots", one, one)["same_root"], True)
        self.assertIsNone(self.compare("--verified-local-roots", one, "one")["same_root"])

    def test_documented_invocation_and_file_size_limit(self):
        self.right.write_bytes(self.right.read_bytes().ljust(1024 * 1024))
        command = [sys.executable, "scripts/support-bundle/compare.py", self.left, self.right]
        result = subprocess.run(command, cwd=SCRIPT.parents[2], env=self.env,
                                input=b"", capture_output=True, timeout=10)
        self.private(result.stdout, result.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"]["right"], "interrupted")
        with self.right.open("ab") as stream:
            stream.write(b" ")
        self.compare(fails=True)

    def test_rejects_bad_reports_and_arguments_privately(self):
        secret = f"Operations Bearer {PRIVATE} {self.home}"
        for bad in (secret, "[]", "[" * 2000,
                    '{"transport":"mcp-stdio","status":"ok","status":"interrupted"}',
                    json.dumps(dict(MCP, transport=secret)), json.dumps(dict(MCP, status=secret)),
                    json.dumps(dict(healthy(), status="refused")),
                    json.dumps(dict(healthy(), access=dict(healthy()["access"], read=[secret]))),
                    json.dumps(dict(healthy(), access=dict(healthy()["access"], private_default=1)))):
            self.right.write_text(bad)
            self.compare("--save", self.save, reply=b"save\n", fails=True)
            self.assertFalse(self.save.exists())
        self.right.unlink()
        self.compare(fails=True)
        self.compare("--" + PRIVATE, fails=True)
        self.right.symlink_to(self.left)
        self.compare(fails=True)

    def test_private_fields_cannot_escape(self):
        secret = f"Operations Bearer {PRIVATE} {self.home}"
        other = healthy()
        other.update(cli_version="0.2.0+" + secret, counts={"notes": secret},
                     note=secret, token=secret, root=secret, same_root=True)
        self.right.write_text(json.dumps(other))
        result = self.compare("--save", self.save, reply=b"save\n")
        self.assertEqual(result["cli_version"]["comparison"], "unobserved")
        self.assertIsNone(result["same_root"])
        self.private(self.save.read_bytes())

    def test_preview_then_private_save(self):
        for cancel in (b"", b"no\n"):
            self.compare("--save", self.save, reply=cancel)
            self.assertFalse(self.save.exists())
        with subprocess.Popen([*self.command, "--save", self.save], cwd=self.home, env=self.env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as child:
            try:
                self.assertTrue(select.select([child.stderr], [], [], 10)[0])
                self.assertTrue(select.select([child.stdout], [], [], 0)[0])
                preview = os.read(child.stdout.fileno(), 4096)
                self.assertFalse(self.save.exists())
                self.assertEqual(json.loads(preview)["status"]["right"], "interrupted")
                self.right.write_bytes(self.left.read_bytes())
                rest, prompt = child.communicate(b"save\n", timeout=10)
                self.private(preview, rest, prompt)
                self.assertEqual(child.returncode, 0)
                self.assertEqual(rest, b"")
                self.assertEqual(self.save.read_bytes(), preview)
                self.assertEqual(self.save.stat().st_mode & 0o777, 0o600)
            finally:
                if child.poll() is None:
                    child.kill()
        result = subprocess.run([*self.command, "--save", self.save], env=self.env,
                                input=b"save\n", capture_output=True, timeout=10)
        self.private(result.stdout, result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.save.read_bytes(), preview)

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to the portable binary")
    def test_real_equal_versions_different_scopes(self):
        root = shutil.copytree(FIXTURE, self.home / "root")
        with (root / "exograph.toml").open("a") as config:
            config.write('\n[agents.narrow]\nkind = "ai"\nowner = "person:alex"\nceiling = ["org"]\n')
        for agent, destination in (("reader", self.left), ("narrow", self.right)):
            destination.unlink()
            command = [sys.executable, str(SCRIPT.with_name("report.py")), "--binary",
                       str(Path(os.environ["EXOGRAPH"]).resolve()), "--root", root, "--as",
                       "agent:" + agent, "--for", "person:alex", "--save", destination]
            result = subprocess.run(command, env=self.env, input=b"save\n", cwd=self.home,
                                    capture_output=True, timeout=25)
            self.private(result.stdout, result.stderr, report=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        result = self.compare()
        for key in ("cli_version", "server_version", "identity_matches"):
            self.assertEqual(result[key]["comparison"], "same")
        self.assertEqual(result["writable_vaults"], {"left": 2, "right": 1,
                                                     "comparison": "different"})
        self.assertEqual(result["readable_vaults"]["comparison"], "different")
        self.assertEqual(result["private_writable"]["comparison"], "different")
        self.assertIsNone(result["same_root"])


if __name__ == "__main__":
    unittest.main()
