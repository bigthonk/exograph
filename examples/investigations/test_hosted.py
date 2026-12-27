"""Controls for the hosted follow-up to an accepted investigation."""

from functools import cache
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import hosted
import investigate
from mcp_http import ToolError

HERE = Path(__file__).resolve().parent


@cache
def binary():
    if supplied := os.environ.get("EXOGRAPH_BIN"):
        return Path(supplied).resolve()
    build = subprocess.run(
        ["cargo", "build", "--manifest-path", "rattle/rust/Cargo.toml", "--locked",
         "-p", "exograph", "--message-format=json-render-diagnostics"],
        cwd=HERE.parents[1], stdout=subprocess.PIPE, text=True, check=True)
    for artifact in map(json.loads, build.stdout.splitlines()):
        if artifact.get("executable") and artifact["target"]["name"] == "exograph":
            return Path(artifact["executable"])
    raise RuntimeError("Cargo did not report the portable binary")


class Recovery(unittest.TestCase):
    def test_command_rejects_unexpected_action_or_counts(self):
        for action, counts in (("abstain", [1, 2, 2]), ("duplicate", [1, 1, 1])):
            row = dict(action=action, counts=counts, citation=None if action == "abstain" else {})
            with (patch.object(sys, "argv", ["hosted.py", "--state", ".", "--binary", "test"]),
                  patch.dict(hosted.EXPECTED, {"blind": ("duplicate", [1, 2, 2])}, clear=True),
                  patch.object(hosted, "evidence", return_value="attempt"),
                  patch.object(hosted, "scenario", return_value=row),
                  patch("sys.stderr"), patch("sys.stdout"), self.assertRaises(SystemExit) as error):
                hosted.main()
            self.assertEqual(error.exception.code, 1)

    def test_incomplete_or_inaccessible_is_not_zero(self):
        for body in ({}, {"truncated": True}, {"loc": hosted.NOTE, "lines": []}):
            client = Mock()
            client.tool.return_value = body
            self.assertEqual(hosted.recover(client, {"finding": "test"}, False), ("abstain", None))
            self.assertEqual([call.args[0] for call in client.tool.call_args_list], ["read"])

        for code in ("refused", "not_found", "not_indexed"):
            client = Mock()
            client.tool.side_effect = ToolError(code)
            self.assertEqual(hosted.recover(client, {"finding": "test"}, False), ("abstain", None))
            client.tool.assert_called_once_with("read", dict(hosted.NOTE, verbosity="detailed"))

    def test_changed_without_match_or_another_session_is_inconclusive(self):
        old = [{"write_id": "111111111111.1"}]
        prior = {"finding": "test", "checksum": "old", "rows": old}
        for rows in ([], old, old + [{"write_id": "222222222222.2"}]):
            client = Mock()
            with patch.object(hosted, "inspect", return_value=("changed", rows)):
                self.assertEqual(hosted.recover(client, prior, False), ("abstain", None))
            client.tool.assert_not_called()

    def test_sequence_counts_writes_in_the_session(self):
        old = [{"write_id": "111111111111.2"}]
        prior = {"finding": "test", "checksum": "old", "rows": old}
        new = {"write_id": "111111111111.3"}
        with patch.object(hosted, "inspect", return_value=("changed", old + [new])):
            self.assertEqual(hosted.recover(Mock(), prior, False), ("found", new))
        skipped = {"write_id": "111111111111.4"}
        with patch.object(hosted, "inspect", return_value=("changed", old + [skipped])):
            self.assertEqual(hosted.recover(Mock(), prior, False), ("abstain", None))

    def test_refused_write_and_incomplete_reads(self):
        root = hosted.LocalRoot(str(binary()))
        self.addCleanup(root.remove)
        endpoint, tokens = root.start()
        with hosted.session(endpoint, tokens, "A") as (writer, _):
            writer.tool("note_append", hosted.append("seed", title="Test"))
            stale = hosted.append(hosted.DECISION, expected_checksum="sha256:" + "0" * 64)
            with self.assertRaisesRegex(ValueError, "unverified fixture"):
                hosted.disconnect(writer, stale, False)
            checksum, rows = hosted.inspect(writer, "seed")
            self.assertEqual(len(rows), 1)
            prior = {"finding": "seed", "checksum": checksum, "rows": rows}
            body = writer.tool("read", dict(hosted.NOTE, verbosity="detailed"))
            for change in ({"truncated": True}, {"vaults": ["org"]}, {"lines": []},
                           {"lines": [dict(body["lines"][0], write_id=None)]}):
                client = Mock()
                client.tool.return_value = dict(body, **change)
                self.assertEqual(hosted.recover(client, prior, False), ("abstain", None))
                client.tool.assert_called_once_with("read", dict(hosted.NOTE, verbosity="detailed"))

    def test_fresh_receiver(self):
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / ".lock").touch()
            args = SimpleNamespace(state=Path(home), binary=binary(),
                                   records=HERE / "records.json", command="read")

            def run():
                return subprocess.run(
                    [sys.executable, "-B", str(HERE / "hosted.py"), "--state", home,
                     "--binary", str(args.binary)],
                    env={"HOME": home, "TMPDIR": home, "PATH": os.environ.get("PATH", os.defpath)},
                    capture_output=True, text=True, timeout=90)

            args.token = investigate.cycle(args, None)["proposal"]
            args.command = "approve"
            request = investigate.cycle(args, None)
            args.command = "run"
            result = investigate.cycle(args, request)
            self.assertEqual(run().returncode, 1)  # pending result cannot authorize the follow-up
            args.command = "accept"
            investigate.cycle(args, result)
            ledger = args.state / request["id"]
            before = ledger.read_bytes()
            done = run()
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(ledger.read_bytes(), before)
            self.assertNotIn("exg_", done.stdout + done.stderr)
            report = json.loads(done.stdout)
            self.assertEqual(report["evidence"], result["attempt_id"])
            for case, counts, action in (
                ("blind", [1, 2, 2], "duplicate"),
                ("lost", [1, 1, 1], "found"),
                ("before", [0, 1, 1], "saved"),
                ("identical", [2, 2, 2], "found"),
                ("ambiguous", [2, 2, 2], "abstain"),
                ("denied", [1, 1, 1], "abstain"),
            ):
                with self.subTest(case=case):
                    row = report[case]
                    self.assertEqual(row["counts"], counts)
                    self.assertEqual(row["action"], action)
                    if action == "abstain":
                        self.assertIsNone(row["citation"])
                    else:
                        self.assertRegex(row["citation"]["line_id"], r"^[a-f0-9]{12}$")
                        self.assertTrue(row["citation"]["write_id"])
            same = report["identical"]
            self.assertNotEqual(same["citation"]["write_id"], same["prior"]["write_id"])
            self.assertEqual(same["citation"]["line_id"], same["prior"]["line_id"])
            self.assertEqual(list(Path(home).glob("exograph-hosted-smoke-*")), [])


if __name__ == "__main__":
    unittest.main()
