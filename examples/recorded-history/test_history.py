"""Integration tests against the portable server and the unchanged time_axes case."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import history

HERE = Path(__file__).resolve().parent
AXES = HERE.parents[1] / "eval/time_axes"
CASE = json.loads((AXES / "case.json").read_text())
QUESTION = next(q for q in CASE["questions"] if q["id"] == "known-feb-20")
DAY = QUESTION["on"]
LATE = CASE["correction"]["line"]
BINARY = Path(os.environ.get("EXOGRAPH", "rattle/rust/target/debug/exograph")).resolve()


def tree(root):
    # Also catches transient index and lock creation via the parent directory ctime.
    return {p.relative_to(root): (p.lstat().st_ctime_ns, p.read_bytes() if p.is_file() else None)
            for p in [root, *root.rglob("*")]}


class History(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = shutil.copytree(AXES / "root", self.home / "root")
        self.vault = self.root / "vaults" / CASE["vault"]
        self.note = self.vault / CASE["note"]

    def add(self, line=LATE):
        with self.note.open("a") as f:
            print(line, file=f)

    def ask(self, through=DAY, on=DAY, query=QUESTION["query"], actor="person:alice",
            extra=(), code=0, binary=BINARY):
        before = tree(self.root)
        result = subprocess.run(
            [sys.executable, "-B", HERE / "history.py", "--binary", binary, "--root", self.root,
             "--vault", CASE["vault"], "--note", CASE["note"], "--as", actor,
             "--effective", on, "--recorded-through", through, *extra, query],
            env={"HOME": str(self.home), "PATH": os.defpath, "TMPDIR": str(self.root)},
            cwd=self.home, capture_output=True, text=True, timeout=30)
        self.assertEqual(tree(self.root), before)
        self.assertEqual(result.returncode, code, result.stderr)
        if code:
            self.assertFalse(result.stdout)
            return result.stderr
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def test_known_feb_20_before_after_and_rebuild(self):
        before = self.ask()
        self.add()
        after = self.ask()
        self.assertEqual(after, self.ask())
        for answer, stage in [(before, "before"), (after, "after")]:
            past = answer["recorded"]
            self.assertEqual(past["effective"], DAY)
            self.assertEqual(past["recorded_through"], DAY)
            self.assertEqual(past["state"], "current")
            line, = past["current"]
            self.assertTrue(line["id"].endswith(CASE["lines"][QUESTION[stage][0]]["line_id"]))
            self.assertIn("50 euros", line["quote"])
            self.assertEqual(line["note"], CASE["note"])
            self.assertEqual(line["written"], "2026-02-02")
            self.assertEqual(line["sources"][0]["at"], "m1")
            self.assertIsNone(line["to"])
            self.assertFalse(line["replaced_by"])
        self.assertEqual(before["recorded"], after["recorded"])
        self.assertIn("80 euros", after["current_evidence"]["current"][0]["quote"])

    def test_inclusive_write_day_and_effective_start(self):
        self.add()
        self.assertEqual(self.ask("2026-03-09")["recorded"], self.ask()["recorded"] |
                         {"recorded_through": "2026-03-09"})
        for on, amount in [("2026-02-15", "50"), ("2026-02-16", "80"), (DAY, "80")]:
            past = self.ask("2026-03-10", on)["recorded"]
            self.assertEqual(past["state"], "current")
            self.assertIn(amount + " euros", past["current"][0]["quote"])
            if on == "2026-02-15":
                self.assertEqual(past["current"][0]["to"], "2026-02-16")

    def test_real_server_write_with_author_and_read_set(self):
        # The unchanged runner makes a second Harbor root using note_append.
        work = self.home / "axes"
        subprocess.run([sys.executable, "-B", AXES / "run.py", "--binary", BINARY,
                        "--keep", work], check=True, stdout=subprocess.PIPE, timeout=60,
                       env={"HOME": str(self.home), "PATH": os.defpath, "TMPDIR": str(self.home)})
        self.root = work / "note_append"
        vault = self.root / "vaults" / CASE["vault"]
        log, = (vault / ".exograph/writes").glob("*/*.jsonl")
        entry = json.loads(log.read_text())
        # A read-set continuation in this vault is not a missing write.
        continuation = {"v": 1, "write": "abcdef123456.1", "time": entry["time"], "vault": "org",
                        "notes": [{"path": CASE["note"], "checksum": entry["after"], "at": 0}]}
        with log.open("a") as f:
            print(json.dumps(continuation), file=f)
        written = entry["lines"][0].split("(by:")[1].split(")")[0].split()[-1]
        past = self.ask(written)["recorded"]
        self.assertEqual(past["state"], "current")
        line, = past["current"]
        self.assertEqual(line["by"]["kind"], "human")
        self.assertEqual(line["quote"], entry["lines"][0])
        self.assertIn("80 euros", line["quote"])

    def test_denied_and_missing_are_indistinguishable(self):
        with (self.root / "exograph.toml").open("a") as f:
            print('\n[people.bob]\n[agents.helper]\nowner="person:alice"\nceiling=["org"]', file=f)
        denied = self.ask(actor="person:bob")
        self.assertEqual(denied, self.ask(actor="agent:helper", extra=["--for", "person:alice"]))
        self.note.unlink()
        self.assertEqual(denied, self.ask())
        self.assertEqual(denied["recorded"]["state"], "unknown")
        self.assertNotIn("Harbor", json.dumps(denied))

    def test_agent_with_team_access_sees_the_same_record(self):
        with (self.root / "exograph.toml").open("a") as f:
            print('\n[agents.helper]\nowner="person:alice"\nceiling=["team"]', file=f)
        self.add()
        self.assertEqual(self.ask(actor="agent:helper", extra=["--for", "person:alice"]), self.ask())

    def test_later_objection_does_not_open_a_past_dispute(self):
        before = self.ask()["recorded"]
        self.add(LATE.replace("[supersedes]", "[contradiction]"))
        answer = self.ask()
        self.assertEqual(answer["current_evidence"]["state"], "disputed")
        self.assertEqual(answer["recorded"], before)
        self.assertEqual(self.ask("2026-03-10")["recorded"]["reason"], "contradiction")

    def test_same_day_conflict_is_not_ordered(self):
        self.add(LATE)
        self.add(LATE.replace("80 euros", "90 euros"))
        result = self.ask("2026-03-10")
        for view in result["current_evidence"], result["recorded"]:
            self.assertEqual(view["state"], "disputed")
            self.assertIn("same_day_order_unknown", view["warnings"])
            self.assertEqual(len(view["current"]), 2)
        self.assertEqual(self.ask()["recorded"]["state"], "current")

    def test_cross_note_rewording_and_explicit_end(self):
        old = self.note.read_text().replace("[decision] The Harbor refund",
                                            "[decision] @effective[2026-02-02,2026-04-01) The Harbor refund")
        self.note.write_text(old)
        line, = [row for row in old.splitlines() if "50 euros" in row]
        key = hashlib.sha256(line[2:].encode()).hexdigest()[:12]
        late = LATE.replace("The Harbor refund limit is", "Make that").replace(
            CASE["lines"]["first"]["line_id"], key)
        (self.vault / "exception.md").write_text("# Exception\n" + late + "\n")
        answer = self.ask()
        self.assertEqual(answer["current_evidence"]["current"][0]["note"], "exception.md")
        self.assertEqual(answer["recorded"]["current"][0]["to"], "2026-04-01")
        self.assertNotIn("exception.md", json.dumps(answer["recorded"]))
        self.assertEqual(self.ask("2026-03-10")["recorded"]["current"][0]["note"], "exception.md")

    def test_no_stamp_and_undated_are_different(self):
        courier = self.ask(query="courier")
        self.assertEqual(courier["current_evidence"]["state"], "current")
        self.assertEqual(courier["recorded"]["reason"], "missing_write_day")
        self.assertEqual(set(courier["recorded"]), set(courier["current_evidence"]) | {"recorded_through"})
        self.assertEqual(self.ask(query="box supplier")["recorded"]["reason"], "undated")
        self.add(LATE.replace("(by:alice 2026-03-10)", "").replace("refund limit", "ceiling"))
        self.assertEqual(self.ask()["recorded"]["reason"], "missing_write_day")

    def test_unstamped_target_of_a_stamped_match(self):
        text = self.note.read_text().replace("(by:alice 2026-02-02) ", "")
        self.note.write_text(text)
        first, = [row for row in text.splitlines() if "50 euros" in row]
        key = hashlib.sha256(first[2:].encode()).hexdigest()[:12]
        self.add(LATE.replace(CASE["lines"]["first"]["line_id"], key))
        past = self.ask("2026-03-10", query="80 euros")["recorded"]
        self.assertEqual(past["reason"], "missing_write_day")

    def test_unconfirmed_change_does_not_win(self):
        self.add(LATE.replace("#stated", "#inferred"))
        result = self.ask("2026-03-10")
        self.assertEqual(result["recorded"]["state"], "unknown")
        self.assertEqual(result["recorded"]["reason"], "unconfirmed_replacement")

    def test_later_human_endorsement_cannot_confirm_a_past_inference(self):
        with (self.root / "exograph.toml").open("a") as f:
            print('\n[legacy]\nalice = "human"', file=f)
        text = self.note.read_text().replace("#stated", "#inferred", 1)
        self.note.write_text(text)
        line, = [row for row in text.splitlines() if "50 euros" in row]
        key = hashlib.sha256(line[2:].encode()).hexdigest()[:12]
        self.add(f"- [endorsed] Agreed [[Harbor refunds#^{key}]] #stated "
                 "(by:alice 2026-03-10) src:[[Harbor sync 2026-02-02]] @m1 (2026-02-02)")
        answer = self.ask()
        self.assertEqual(answer["current_evidence"]["state"], "current")
        self.assertEqual(answer["recorded"]["reason"], "unconfirmed")
        self.assertNotIn("2026-03-10", json.dumps(answer["recorded"]))

    def test_same_actor_after_access_is_revoked(self):
        self.add()
        self.assertEqual(self.ask()["recorded"]["state"], "current")
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace('["harbor"]', '[]'))
        answer = self.ask()
        self.assertEqual(answer["recorded"]["reason"], "not_found")
        self.assertNotIn("euros", json.dumps(answer))

    def test_edited_target_and_deleted_logged_text(self):
        self.add()
        old = self.note.read_text()
        self.note.write_text(old.replace("50 euros", "40 euros"))
        answer = self.ask()
        self.assertIn("missing_or_edited_target", answer["current_evidence"]["warnings"])
        self.assertEqual(answer["recorded"]["reason"], "missing_or_edited_history")
        self.note.write_text(old)
        log = self.vault / ".exograph/writes/2026-02/session.jsonl"
        log.parent.mkdir(parents=True)
        log.write_text(json.dumps({"note": CASE["note"], "lines": ["a lost line"]}) + "\n")
        self.assertEqual(self.ask()["recorded"]["reason"], "missing_or_edited_history")

    def test_no_history_and_incomplete_evidence(self):
        past = self.ask("2026-02-01", query="50 euros")["recorded"]
        self.assertEqual(past["state"], "unknown")
        self.assertEqual(past["reason"], "no_evidence")
        (self.vault / "sources/meetings/harbor-sync-2026-02-02.md").unlink()
        self.assertIn("incomplete_evidence", self.ask()["recorded"]["warnings"])

    def test_configured_repositories_stay_offline(self):
        config = self.root / "exograph.toml"
        original = config.read_text()
        config.write_text(original + '\n[[repo]]\nid="demo"\nurl="./missing"\n'
                          '[[repo]]\nid="other"\nurl="./other"\n')
        with patch.dict(os.environ, {"HOME": str(self.home), "PATH": os.defpath}, clear=True):
            settings = history.offline(BINARY, self.home, config.read_text())
        self.assertEqual(tomllib.loads(settings), tomllib.loads(original))
        self.assertEqual(self.ask()["recorded"]["state"], "current")
        config.write_text("repo = []\n" + original)
        self.assertEqual(self.ask()["recorded"]["state"], "current")

    def test_invalid_configuration_with_and_without_repositories(self):
        config = self.root / "exograph.toml"
        original = config.read_text()
        for repos in ("", '\n[[repo]]\nid="demo"\nurl="./missing"\n'):
            for invalid in ('colour="red"\n', 'schema =\n'):
                config.write_text(invalid + original + repos)
                self.assertEqual(self.ask()["recorded"]["reason"], "server_unavailable")

    def test_anchor_only_evidence_is_unchecked_offline(self):
        anchor = "code://github.com/acme/pay/src/limit.rs#LIMIT@" + "a" * 40
        self.note.write_text(self.note.read_text().replace("src:[[Harbor sync 2026-02-02]] @m1", anchor))
        answer = self.ask()
        for view in answer["current_evidence"], answer["recorded"]:
            self.assertEqual(view["state"], "current")
            self.assertEqual(view["warnings"], ["code_not_checked"])
            line, = view["current"]
            self.assertEqual(line["anchors"], [{"anchor": anchor}])
            self.assertNotIn("has_source", line)

    def test_changed_input_at_final_check_withholds_both_answers(self):
        # Simulate a different second read without writing anything to the source.
        args = SimpleNamespace(binary=BINARY, root=self.root, vault=CASE["vault"], note=CASE["note"],
                               actor="person:alice", chain=[], query=QUESTION["query"],
                               effective=DAY, recorded_through=DAY)
        files = history.snapshot(self.root, args.vault)
        changed = files | {args.note: files[args.note] + LATE + "\n"}
        before = tree(self.root)
        with patch.dict(os.environ, {"HOME": str(self.home), "PATH": os.defpath}, clear=True), \
                patch.object(history, "snapshot", side_effect=[files, changed]):
            answer = history.report(args)
        self.assertEqual(tree(self.root), before)
        for view in answer["current_evidence"], answer["recorded"]:
            self.assertEqual(view["reason"], "incomplete")
            self.assertFalse(view["current"])

    def test_symlinks_and_unreadable_text_fail_closed(self):
        private = self.root / "vaults/person/bob/secret.md"
        private.parent.mkdir(parents=True)
        private.write_text(self.note.read_text().replace("50 euros", "SECRET"))
        self.assertEqual(self.ask()["recorded"]["state"], "current")
        self.note.unlink()
        self.note.symlink_to(private)
        answer = self.ask()
        self.assertEqual(answer["recorded"]["reason"], "incomplete")
        self.assertNotIn("SECRET", json.dumps(answer))
        self.note.unlink()
        self.note.write_bytes(b"\xff")
        self.assertEqual(self.ask()["recorded"]["state"], "unknown")

    def test_only_explicit_calendar_days(self):
        self.ask("2026-02-29", code=2)
        self.ask(on="2026-02", code=2)
        self.ask(on="20260201", code=2)

    def test_bad_query_and_missing_executable(self):
        self.assertIn("UTF-8", self.ask(query=b"limit\xff", code=2))
        self.assertIn("binary", self.ask(binary=self.home / "absent", code=2))
        invalid = self.home / "invalid"
        invalid.write_bytes(b"invalid executable")
        invalid.chmod(0o700)
        self.assertEqual(self.ask(binary=invalid)["recorded"]["reason"], "server_unavailable")
        self.assertEqual(self.ask(binary="echo")["recorded"]["reason"], "server_unavailable")

    def test_rejected_caller_cannot_start_server(self):
        result = self.ask(actor="person:undefined")
        self.assertEqual(result["recorded"]["reason"], "server_unavailable")
        self.assertNotIn("Harbor", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
