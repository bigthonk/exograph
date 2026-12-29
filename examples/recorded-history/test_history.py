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
            extra=(), code=0, binary=BINARY, stdin=None):
        before = tree(self.root)
        result = subprocess.run(
            [sys.executable, "-B", HERE / "history.py", "--binary", binary, "--root", self.root,
             "--vault", CASE["vault"], "--note", CASE["note"], "--as", actor,
             "--effective", on, "--recorded-through", through, *extra, query],
            env={"HOME": str(self.home), "PATH": os.defpath, "TMPDIR": str(self.root)},
            cwd=self.home, input=stdin, capture_output=True, text=True, timeout=30)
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

    def compare(self, through=DAY, later=DAY, on="2026-02-19", **kwargs):
        return self.ask(through, on, extra=("--compare-effective", DAY,
                                           "--compare-recorded-through", later), **kwargs)

    def trace(self, target, start=DAY, end="2026-03-15", extra=(), **kwargs):
        return self.ask(end, extra=("--trace-line", target, "--recorded-from", start, *extra),
                        **kwargs)

    def test_trace_time_axes_correction(self):
        target = CASE["lines"]["late"]["line_id"]
        self.add()
        result = self.trace(target)
        self.assertEqual(result["state"], "first_supported")
        self.assertEqual(result["first"], {"after": "2026-03-09", "through": "2026-03-10"})
        opening, change, closing = result["points"]
        self.assertEqual(opening["recorded_through"], DAY)
        self.assertIn("50 euros", opening["current"][0]["quote"])
        self.assertNotIn(target, json.dumps(opening))
        self.assertEqual(change["current"][0]["from"], "2026-02-16")
        self.assertEqual(change["recorded_through"], "2026-03-10")
        self.assertEqual(closing["recorded_through"], "2026-03-15")
        self.assertEqual(closing["current"], change["current"])
        self.assertEqual(self.trace(target, on="2026-02-15")["state"], "not_supported")
        later = self.trace(target, start="2026-03-11")
        self.assertEqual(later["state"], "by_start")
        self.assertEqual(later["first"], {"after": None, "through": "2026-03-11"})

    def test_trace_later_links_cannot_add_earlier_cutoffs(self):
        target = CASE["lines"]["late"]["line_id"]
        self.add()
        fee = self.choice("decision", "Reserve fee", written="2026-03-11")
        before = self.trace(target)
        self.choice("supersedes", f"Combine [[Harbor refunds#^{target}]] and {fee}",
                    written="2026-03-20", span="@effective:2026-02-18 ")
        self.assertEqual(self.trace(target), before)

    def delayed(self, approval_day="2026-03-12", withdrawal_day="2026-03-15"):
        with (self.root / "exograph.toml").open("a") as f:
            print('\n[legacy]\nalice = "human"', file=f)
        correction = LATE.replace("#stated", "#inferred")
        self.add(correction)
        target = history.resolver.line_id(correction)
        yes = (f"- [endorsed] Approved [[Harbor refunds#^{target}]] #stated "
               f"(by:alice {approval_day}) src:[[Harbor call 2026-02-13]] @m1 (2026-02-16)")
        stop = (f"- [supersedes] Withdraw [[Reviews#^{history.resolver.line_id(yes)}]] "
                f"#stated (by:alice {withdrawal_day}) src:[[Harbor call 2026-02-13]] @m1 (2026-02-18)")
        (self.vault / "reviews.md").write_text(f"# Reviews\n{yes}\n{stop}\n")
        return target, yes, stop

    def test_trace_finds_temporary_support_between_identical_endpoints(self):
        target, yes, stop = self.delayed()
        result = self.trace(target)
        self.assertEqual(result, self.trace(target))
        self.assertEqual(result["first"], {"after": "2026-03-11", "through": "2026-03-12"})
        opening, proposed, approved, closing = result["points"]
        self.assertEqual([p["supported"] for p in result["points"]], [False, False, True, False])
        self.assertEqual(opening["current"][0]["id"], closing["current"][0]["id"])
        self.assertIn(target, proposed["unconfirmed"][0]["id"])
        self.assertNotIn("Approved", json.dumps(proposed))
        self.assertNotIn("Withdraw", json.dumps(approved))
        self.assertIn(target, approved["current"][0]["id"])
        approval, = approved["reviews"]
        self.assertEqual((approval["note"], approval["line"], approval["quote"]), ("reviews.md", 2, yes))
        self.assertEqual(approval["id"], approved["current"][0]["endorsed_by"][0]["id"])
        self.assertEqual({r["quote"] for r in closing["reviews"]}, {yes, stop})
        withdrawal = next(row for row in closing["reviews"] if row["quote"] == stop)
        self.assertEqual((withdrawal["note"], withdrawal["line"]), ("reviews.md", 3))
        self.assertEqual(withdrawal["replaces"], [approval["id"]])
        self.assertNotIn("checksum", json.dumps(result))
        early = self.trace(target, end="2026-03-11")
        self.assertEqual(early["state"], "not_supported")
        self.assertNotIn("Approved", json.dumps(early))
        self.assertEqual(self.trace(target, end="2026-03-12")["points"][-1], approved)

    def handoffs(self, target, rows, end="2026-03-18", extra=(), **kwargs):
        return self.trace(target, end=end, extra=("--handoffs", *extra),
                          stdin=json.dumps(rows), **kwargs)

    def test_handoffs_between_equal_checks(self):
        target, yes, stop = self.delayed()
        note = f"{CASE['vault']}:{CASE['note']}#^"
        old, new = note + CASE["lines"]["first"]["line_id"], note + target
        rows = [{"at": "2026-03-11T15:00:00", "cite": old},
                {"at": "2026-03-13T10:00:00", "cite": new},
                {"at": "2026-03-18", "cite": old},
                {"at": "2026-03-12T23:59:59", "cite": old},
                {"at": "2026-03-15T00:00:00", "cite": new},
                {"at": "2026-03-14", "cite": old}]
        result = self.handoffs(target, rows)
        self.assertEqual(result, self.handoffs(target, rows))
        points = {p["recorded_through"]: p for p in result["points"]}
        self.assertEqual(points[DAY]["current"][0]["id"], points["2026-03-18"]["current"][0]["id"])
        joined = result["handoffs"]
        affected, stale = joined["affected"]
        self.assertEqual([affected["receipt"], stale["receipt"]], [2, 6])
        self.assertEqual((affected["cite"], stale["cite"]), (new, old))
        self.assertEqual((affected["reason"], stale["reason"]), ("changed_answer", "citation_mismatch"))
        start = {"day": "2026-03-12", "before": old, "after": new}
        end = {"day": "2026-03-15", "before": new, "after": old}
        self.assertEqual(affected["transition"], start)
        self.assertEqual(affected["next_transition"], end)
        self.assertEqual(points[start["day"]]["reviews"][0]["quote"], yes)
        self.assertIn(stop, [r["quote"] for r in points[end["day"]]["reviews"]])
        before, after = joined["unaffected"]
        self.assertEqual([before["receipt"], after["receipt"]], [1, 3])
        self.assertEqual(before["next_transition"], start)
        self.assertEqual(after["transition"], end)
        self.assertEqual([x["transition"] for x in joined["indeterminate"]], [start, end])
        self.assertTrue(all(x["reason"] == "same_day" for x in joined["indeterminate"]))
        closing = self.handoffs(target, [rows[4]], end=end["day"])
        self.assertEqual(closing["handoffs"]["indeterminate"][0]["transition"], end)

    def test_handoffs_require_visible_citations_and_local_times(self):
        target, _, _ = self.delayed()
        cite = f"{CASE['vault']}:{CASE['note']}#^{target}"
        rows = [{"at": "2026-03-13", "cite": "person:bob:private.md#^" + target},
                {"at": "2026-03-13", "cite": "team/harbor:other.md#^" + target},
                {"at": "2026-03-09", "cite": cite},
                {"at": "2026-03-13"},
                {"at": "2026-03-13T00:01:00Z", "cite": cite},
                {"at": "2026-02-29", "cite": cite},
                {"at": DAY, "cite": cite},
                {"at": "2026-03-19", "cite": cite}]
        result = self.handoffs(target, rows)
        joined = result["handoffs"]
        self.assertFalse(joined["affected"] or joined["unaffected"])
        self.assertEqual([x["reason"] for x in joined["indeterminate"]],
                         ["citation_unavailable"] * 3 + ["invalid_receipt"] +
                         ["invalid_time"] * 2 + ["outside_window"] * 2)
        self.assertNotIn("private.md", json.dumps(result))
        self.assertNotIn("other.md", json.dumps(result))

    def test_handoffs_denied_and_missing_evidence(self):
        target, _, _ = self.delayed()
        rows = [{"at": "2026-03-13", "cite": f"{CASE['vault']}:{CASE['note']}#^{target}"}]
        with (self.root / "exograph.toml").open("a") as f:
            print('\n[agents.helper]\nowner="person:alice"\nceiling=["org"]', file=f)
        denied = self.handoffs(target, rows, actor="agent:helper", extra=("--for", "person:alice"))
        self.assertEqual(denied["reason"], "not_found")
        (self.vault / "sources/meetings/harbor-call-2026-02-13.md").unlink()
        missing = self.handoffs(target, rows)
        self.assertEqual(missing["reason"], "incomplete_evidence")
        for result in (denied, missing):
            self.assertEqual(result["handoffs"], {"affected": [], "unaffected": [],
                             "indeterminate": [{"receipt": 1, "reason": "trace_unavailable"}]})
            self.assertNotIn("harbor", json.dumps(result).lower())
            self.assertNotIn(target, json.dumps(result))

    def test_handoffs_tied_writes_and_dispute(self):
        target, _, _ = self.delayed(withdrawal_day="2026-03-12")
        old = f"{CASE['vault']}:{CASE['note']}#^" + CASE["lines"]["first"]["line_id"]
        rows = [{"at": "2026-03-12", "cite": old}, {"at": "2026-03-13", "cite": old}]
        joined = self.handoffs(target, rows)["handoffs"]
        self.assertEqual(joined["indeterminate"][0]["reason"], "same_day")
        self.assertEqual(joined["unaffected"][0]["receipt"], 2)
        self.choice("decision", "The Harbor refund limit is 90 euros", written="2026-03-12")
        joined = self.handoffs(target, rows)["handoffs"]
        self.assertEqual([x["reason"] for x in joined["indeterminate"]],
                         ["same_day", "no_unique_answer"])

    def test_handoffs_need_trace_and_json_array(self):
        self.ask(extra=("--handoffs",), stdin="[]", code=2)
        for data in ("", "{}", '[{"cite":"private.md","cite":"other.md"}]'):
            error = self.trace("0123456789ab", extra=("--handoffs",), stdin=data, code=2)
            self.assertIn("JSON array", error)
            self.assertNotIn("private.md", error)

    def test_trace_needs_a_human_for_inferred_support(self):
        target, _, _ = self.delayed()
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().split("[legacy]")[0])
        result = self.trace(target)
        self.assertEqual(result["state"], "not_supported")
        self.assertTrue(all(p["supported"] is False for p in result["points"]))

    def test_trace_mixed_withdrawal_is_cited_as_the_new_choice(self):
        target, yes, _ = self.delayed()
        (self.vault / "reviews.md").write_text(f"# Reviews\n{yes}\n")
        approval = history.resolver.line_id(yes)
        old = CASE["lines"]["first"]["line_id"]
        self.choice("supersedes", f"Set 60 euros [[Reviews#^{approval}]] [[Harbor refunds#^{old}]]",
                    written="2026-03-15", span="@effective:2026-02-18 ")
        result = self.trace(target)
        self.assertEqual(result["first"]["through"], "2026-03-12")
        closing = result["points"][-1]
        self.assertFalse(closing["supported"])
        review, = closing["reviews"]
        replacement, = closing["current"]
        self.assertEqual(review["quote"], yes)
        self.assertEqual(review["replaced_by"], [replacement["id"]])
        self.assertIn("60 euros", replacement["quote"])

    def test_trace_same_day_bounds_and_no_tie_break(self):
        target, _, _ = self.delayed(approval_day="2026-03-10")
        result = self.trace(target)
        self.assertEqual(result["first"], {"after": "2026-03-09", "through": "2026-03-10"})
        self.assertIn("same_day_order_unknown", result["points"][1]["warnings"])
        self.add(LATE.replace("80 euros", "90 euros"))
        result = self.trace(target)
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(result["points"][1]["state"], "disputed")
        self.assertIsNone(result["first"])

    def test_trace_cannot_prove_support_within_one_day(self):
        target, yes, stop = self.delayed(withdrawal_day="2026-03-12")
        result = self.trace(target, start="2026-03-12", end="2026-03-12")
        point, = result["points"]
        self.assertEqual(result["state"], "not_supported")
        self.assertFalse(point["supported"])
        self.assertIsNone(result["first"])
        self.assertIn("same_day_order_unknown", point["warnings"])
        self.assertEqual({row["quote"] for row in point["reviews"]}, {yes, stop})

    def test_trace_requires_evidence_and_access(self):
        target, yes, _ = self.delayed()
        with (self.root / "exograph.toml").open("a") as f:
            print('\n[agents.helper]\nowner="person:alice"\nceiling=["org"]', file=f)
        denied = self.trace(target, actor="agent:helper", extra=("--for", "person:alice"))
        self.assertEqual(denied["state"], "unknown")
        self.assertNotIn("Harbor", json.dumps(denied))
        self.assertEqual(self.trace("abcd01234567")["state"], "unknown")
        reviews = self.vault / "reviews.md"
        reviews.write_text("# Reviews\n" + yes.replace(" (by:alice 2026-03-12)", "") + "\n")
        self.assertEqual(self.trace(target)["reason"], "missing_write_day")
        reviews.write_text("# Reviews\n" + yes.removesuffix(" (2026-02-16)") + "\n")
        self.assertEqual(self.trace(target)["reason"], "undated")
        reviews.write_text("# Reviews\n" + yes + "\n")
        (self.vault / "sources/meetings/harbor-call-2026-02-13.md").unlink()
        self.assertEqual(self.trace(target)["state"], "unknown")
        self.note.unlink()
        self.assertEqual(self.trace(target), denied)

    def test_trace_requires_a_line_and_an_ordered_window(self):
        target = CASE["lines"]["late"]["line_id"]
        self.ask(extra=("--trace-line", target), code=2)
        self.ask(extra=("--recorded-from", DAY), code=2)
        self.trace("wrong", code=2)
        self.trace(target, start="2026-03-16", code=2)
        self.trace(target, extra=("--compare-effective", "2026-04-01"), code=2)

    def choice(self, category, text, tag="stated", written="2026-02-10", span=""):
        row = (f"- [{category}] {span}{text} #{tag} (by:alice {written}) "
               "src:[[Harbor sync 2026-02-02]] @m1 (2026-02-10)")
        self.add(row)
        return f"[[Harbor refunds#^{history.resolver.line_id(row)}]]"

    def approve(self, *, start="2026-02-12", end=DAY, written="2026-02-12"):
        with (self.root / "exograph.toml").open("a") as f:
            print('\n[legacy]\nalice = "human"', file=f)
        old = CASE["lines"]["first"]["line_id"]
        guess = self.choice("supersedes", f"Allow 80 euros [[Harbor refunds#^{old}]]", "inferred")
        yes = self.choice("endorsed", "Approved " + guess, written=written,
                          span=f"@effective[{start},{end}) ")
        return guess, yes

    def test_expiry_restores_choice_and_flags_only_its_open_step(self):
        guess, yes = self.approve()
        (self.vault / "work.md").write_text(
            f"# Work\n- [next] Refund 75 euros {guess} #stated (by:alice 2026-02-13) "
            "src:[[Harbor sync 2026-02-02]] @m1 (2026-02-13)\n")
        self.choice("next", "Unrelated")
        done = self.choice("next", "Check " + guess)
        self.choice("supersedes", "Done " + done, written=DAY, span=f"@effective:{DAY} ")
        self.choice("next", "Later " + guess, span="@effective:2026-02-21 ")
        result = self.compare()
        self.assertEqual(result, self.compare())
        before, after = result["before"], result["after"]
        self.assertIn("80 euros", before["current"][0]["quote"])
        self.assertIn("50 euros", after["current"][0]["quote"])
        self.assertEqual(result["change"]["state"], "support_lost")
        lost, = result["change"]["lost"]
        self.assertEqual(lost["id"], before["current"][0]["id"])
        self.assertEqual(lost["restored"], after["current"][0]["id"])
        approval, = lost["approvals"]
        self.assertIn(approval["id"].split("#")[-1], yes)
        self.assertEqual(approval["ended"], {"how": "ended", "on": DAY})
        self.assertEqual(approval["sources"][0]["at"], "m1")
        self.assertEqual(lost["review"], "required")
        action, = lost["actions"]
        self.assertEqual(action["note"], "work.md")
        self.assertIn("Refund 75 euros", action["quote"])
        self.assertNotIn("checksum", json.dumps(result))
        self.assertEqual(self.ask()["recorded"]["reason"], "unconfirmed_replacement")

    def test_real_evaluation_endorsement_in_force_then_over(self):
        cases = HERE.parents[1] / "eval/resolution_cases"
        self.root = shutil.copytree(cases / "root", self.home / "heron")
        result = self.ask("2026-04-14", "2026-06-30", "press hums", actor="person:nora",
                          extra=("--vault", "org", "--note", "projects/machines.md",
                                 "--compare-effective", "2026-07-01"))
        self.assertEqual(result["before"]["state"], "current")
        self.assertEqual(result["after"]["state"], "unknown")
        self.assertEqual(result["after"]["reason"], "unconfirmed")
        self.assertEqual(result["change"]["state"], "support_lost")
        lost, = result["change"]["lost"]
        self.assertEqual(lost["id"], "org:projects/machines.md#^0b3ad41b7f05")
        approval, = lost["approvals"]
        self.assertEqual(approval["id"], "org:projects/machines.md#^2e57ce3a8368")
        self.assertEqual(approval["by"]["actor"], "person:nora")
        self.assertEqual(approval["ended"], {"how": "ended", "on": "2026-07-01"})
        self.assertIsNone(lost["restored"])
        self.assertEqual(lost["review"], "no_linked_action")

    def test_competing_unapproved_inference_cannot_hide_the_loss(self):
        guess, _ = self.approve()
        self.choice("supersedes", "Allow 90 euros " + guess, "inferred")
        result = self.compare(query="Allow")
        self.assertEqual(result["before"]["state"], "current")
        self.assertEqual(result["after"]["state"], "current")
        self.assertEqual(len(result["after"]["unconfirmed"]), 2)
        self.assertEqual(result["change"]["state"], "support_lost")

    def test_future_approval_and_overlapping_support(self):
        guess, _ = self.approve(start=DAY, end="2026-02-25")
        result = self.compare()
        self.assertIn("50 euros", result["before"]["current"][0]["quote"])
        self.assertIn("80 euros", result["after"]["current"][0]["quote"])
        self.assertEqual(result["change"]["state"], "no_support_lost")
        self.choice("endorsed", "Also agreed " + guess, span=f"@effective[2026-02-12,{DAY}) ")
        self.assertEqual(self.compare()["change"]["state"], "no_support_lost")

    def test_matching_an_explicitly_contradicted_inference_keeps_the_dispute(self):
        guess, _ = self.approve()
        other = self.choice("supersedes", "Allow 90 euros " + guess, "inferred")
        self.choice("contradiction", "Do not allow 90 euros " + other)
        result = self.compare(query="Allow")
        self.assertEqual(result["before"]["reason"], "contradiction")
        self.assertEqual(result["change"]["state"], "support_lost")

    def test_unstamped_review_of_a_mention_is_not_an_action_gap(self):
        guess, _ = self.approve()
        note = self.choice("note", "See " + guess)
        self.add(f"- [supersedes] Rename {note} #stated (2026-02-15)")
        lost, = self.compare()["change"]["lost"]
        self.assertEqual(lost["review"], "no_linked_action")
        self.assertTrue(lost["actions_complete"])

    def test_late_withdrawal_has_its_own_cutoff_and_evidence(self):
        _, yes = self.approve(end="")
        self.choice("supersedes", "Withdraw approval " + yes, written="2026-03-10",
                    span=f"@effective:{DAY} ")
        result = self.compare()
        self.assertNotIn("Withdraw approval", json.dumps(result))
        self.assertEqual(result["change"]["state"], "no_support_lost")
        later = self.compare(later="2026-03-10")
        self.assertEqual(result["before"], later["before"])
        lost, = later["change"]["lost"]
        approval, = lost["approvals"]
        withdrawal, = approval["withdrawals"]
        self.assertIn("Withdraw approval", withdrawal["quote"])
        self.assertEqual(withdrawal["written"], "2026-03-10")
        self.assertEqual(approval["ended"], {"how": "replaced", "on": DAY})
        self.assertEqual(lost["restored"], later["after"]["current"][0]["id"])

    def test_late_approval_does_not_rewrite_the_earlier_view(self):
        self.approve(written="2026-03-10")
        result = self.compare(later="2026-03-10")
        self.assertNotIn("Approved", json.dumps(result["before"]))
        self.assertIn("50 euros", result["before"]["current"][0]["quote"])
        self.assertEqual(result["change"]["state"], "no_support_lost")
        revised = self.compare(through="2026-03-10", later="2026-03-10")
        self.assertEqual(revised["change"]["state"], "support_lost")
        self.assertEqual(revised["after"], result["after"])

    def test_missing_old_answer_never_means_no_change(self):
        self.approve()
        result = self.compare(through="2026-02-01", query="50 euros")
        self.assertEqual(result["before"]["reason"], "no_evidence")
        self.assertEqual(result["change"]["state"], "unknown")
        self.assertEqual(result["after"]["state"], "current")
        self.assertEqual(self.compare(query="courier")["change"]["state"], "unknown")
        with (self.root / "exograph.toml").open("a") as f:
            print("\n[people.bob]", file=f)
        denied = self.compare(actor="person:bob")
        self.assertEqual(denied["change"]["state"], "unknown")
        self.assertNotIn("euros", json.dumps(denied))
        self.note.unlink()
        self.assertEqual(denied, self.compare())

    def test_reversion_also_found_by_the_lapsed_wording(self):
        self.approve()
        result = self.compare(query="Allow 80")
        self.assertEqual(result["after"]["state"], "current")
        self.assertIn("50 euros", result["after"]["current"][0]["quote"])
        self.assertEqual(result["change"]["state"], "support_lost")

    def test_competing_approvals_do_not_make_a_unique_old_choice(self):
        self.approve()
        old = CASE["lines"]["first"]["line_id"]
        other = self.choice("supersedes", f"Allow 90 euros [[Harbor refunds#^{old}]]", "inferred")
        self.choice("endorsed", "Agreed " + other)
        result = self.compare()
        self.assertEqual(result["before"]["state"], "disputed")
        self.assertEqual(result["after"]["state"], "current")
        self.assertIn("90 euros", result["after"]["current"][0]["quote"])
        lost, = result["change"]["lost"]
        self.assertIsNone(lost["restored"])
        self.assertIn("80 euros", next(x["quote"] for x in result["before"]["current"]
                                       if x["id"] == lost["id"]))

    def test_no_stamp_on_step_withholds_review_status(self):
        guess, _ = self.approve()
        self.add(f"- [next] Unstamped {guess} #stated (2026-02-14)")
        lost, = self.compare()["change"]["lost"]
        self.assertEqual(lost["review"], "unknown")
        self.assertFalse(lost["actions"])

    def test_comparison_respects_agent_ceiling_and_withholds_a_broken_history(self):
        self.approve()
        with (self.root / "exograph.toml").open("a") as f:
            print('\n[agents.helper]\nowner="person:alice"\nceiling=["org"]', file=f)
        denied = self.ask(on="2026-02-19", actor="agent:helper",
                          extra=("--for", "person:alice", "--compare-effective", DAY))
        self.assertEqual(denied["before"]["reason"], "not_found")
        self.assertEqual(denied["change"]["state"], "unknown")
        self.assertNotIn("Approved", json.dumps(denied))
        self.note.write_text(self.note.read_text().replace("80 euros", "90 euros"))
        result = self.compare()
        self.assertEqual(result["before"]["reason"], "missing_or_edited_history")
        self.assertEqual(result["change"]["state"], "unknown")
        self.assertNotIn("euros", json.dumps(result))

    def test_only_explicit_later_day_can_take_a_second_cutoff(self):
        self.ask(extra=("--compare-recorded-through", DAY), code=2)
        self.ask(extra=("--compare-effective", DAY), code=2)
        self.ask(extra=("--compare-effective", "2026-03"), code=2)

    def test_earlier_second_cutoff_can_hide_evidence_but_cannot_prove_expiry(self):
        self.approve()
        result = self.compare(later="2026-02-11")
        self.assertEqual(result["before"]["state"], "current")
        self.assertNotIn("Approved", json.dumps(result["after"]))
        self.assertEqual(result["change"]["state"], "unknown")

    def test_bad_step_completion_does_not_hide_loss_or_prove_the_step_closed(self):
        guess, _ = self.approve()
        step = self.choice("next", "Pay " + guess)
        before = self.note.read_text()
        for when in ("", "@effective[2026-02-15,2026-02-15) "):
            with self.subTest(when=when):
                self.note.write_text(before)
                who = "(by:alice 2026-02-15)" if when else ""
                self.add(f"- [supersedes] {when}Done {step} #stated {who} (2026-02-15)")
                result = self.compare()
                self.assertEqual(result["after"]["state"], "current")
                self.assertEqual(result["change"]["state"], "support_lost")
                self.assertEqual(result["change"]["lost"][0]["review"], "unknown")

    def test_mixed_withdrawal_still_replaces_a_choice(self):
        guess, yes = self.approve(end="")
        old = CASE["lines"]["first"]["line_id"]
        before = self.note.read_text()
        for target in (guess, f"[[Harbor refunds#^{old}]]"):
            with self.subTest(target=target):
                self.note.write_text(before)
                self.choice("supersedes", f"Withdraw and set 60 euros {yes} {target}",
                            written=DAY, span=f"@effective:{DAY} ")
                result = self.compare()
                self.assertTrue(any("60 euros" in x["quote"] for x in result["after"]["current"]))
                lost, = result["change"]["lost"]
                self.assertIsNone(lost["restored"])
                self.assertIn("60 euros", lost["approvals"][0]["withdrawals"][0]["quote"])

    def test_uncertain_steps_are_flagged_even_beside_a_known_open_step(self):
        guess, _ = self.approve()
        self.choice("next", "Maybe pay " + guess, "inferred")
        self.add(f"- [next] Recheck {guess} #stated (by:alice 2026-02-14)")
        lost, = self.compare()["change"]["lost"]
        self.assertEqual(lost["review"], "unknown")
        self.choice("next", "Send " + guess)
        lost, = self.compare()["change"]["lost"]
        self.assertEqual(lost["review"], "required")
        self.assertFalse(lost["actions_complete"])
        self.assertEqual(len(lost["actions"]), 1)

    def test_matching_steps_do_not_control_decision_history_or_warnings(self):
        guess, _ = self.approve()
        original = self.note.read_text()
        expected = self.compare()
        for case in ("unstamped", "missing_completion_stamp", "empty_range"):
            with self.subTest(case=case):
                self.note.write_text(original)
                if case == "unstamped":
                    self.add(f"- [next] Check refund limit {guess} #stated (2026-02-14)")
                else:
                    step = self.choice("next", "Check refund limit " + guess)
                    if case == "empty_range":
                        self.choice("supersedes", "Checked refund limit " + step,
                                    span="@effective[2026-02-15,2026-02-15) ")
                    else:
                        self.add(f"- [supersedes] Done {step} #stated (2026-02-15)")
                result = self.compare()
                for side in ("before", "after"):
                    self.assertEqual(result[side]["state"], expected[side]["state"])
                    self.assertEqual(result[side]["warnings"], expected[side]["warnings"])
                self.assertEqual(result["change"]["state"], "support_lost")
                self.assertEqual(result["change"]["lost"][0]["review"], "unknown")

    def test_known_loss_when_the_remaining_choice_is_indirect_or_future(self):
        self.approve()
        indirect = self.compare(query="Approved")
        self.assertEqual(indirect["after"]["reason"], "indirect")
        self.assertEqual(indirect["change"]["state"], "support_lost")
        self.assertIsNone(indirect["change"]["lost"][0]["restored"])
        guess = self.choice("decision", "Ship boxes", "inferred", span=f"@effective[2026-02-10,{DAY}) ")
        self.choice("endorsed", "Agreed " + guess, span=f"@effective[2026-02-12,{DAY}) ")
        self.choice("supersedes", "Wait " + guess, span="@effective:2026-02-25 ")
        future = self.compare(query="Ship boxes")
        self.assertEqual(future["after"]["reason"], "not_yet")
        self.assertEqual(future["change"]["state"], "support_lost")
        self.assertIsNone(future["change"]["lost"][0]["restored"])

    def test_step_completion_needs_support(self):
        guess, _ = self.approve()
        step = self.choice("next", "Check refund limit " + guess)
        done = self.choice("supersedes", "Done " + step, "inferred")
        lost, = self.compare()["change"]["lost"]
        self.assertEqual(lost["review"], "required")
        self.choice("endorsed", "Agreed " + done)
        closed, = self.compare()["change"]["lost"]
        self.assertEqual(closed["review"], "no_linked_action")

    def test_invalid_withdrawal_cannot_establish_expiry(self):
        _, yes = self.approve(end="")
        self.choice("supersedes", "Withdraw " + yes, written=DAY, span=f"@effective[{DAY},{DAY}) ")
        result = self.compare()
        self.assertEqual(result["after"]["reason"], "incomplete")
        self.assertEqual(result["change"], {"state": "unknown", "lost": []})

    def test_objections_to_approval_and_withdrawal_remain_visible(self):
        _, yes = self.approve(end="")
        original = self.note.read_text()
        self.choice("contradiction", "Never approved " + yes)
        before = self.compare()["before"]
        self.assertEqual(before["state"], "disputed")
        self.assertTrue(any("Never approved" in line["quote"] for line in before["current"]))
        self.note.write_text(original)
        withdrawal = self.choice("supersedes", "Withdraw " + yes, written=DAY, span=f"@effective:{DAY} ")
        self.choice("contradiction", "Still approved " + withdrawal, written=DAY, span=f"@effective:{DAY} ")
        result = self.compare()
        self.assertEqual(result["after"]["state"], "disputed")
        self.assertTrue(any("Still approved" in line["quote"] for line in result["after"]["current"]))
        self.assertIsNone(result["change"]["lost"][0]["restored"])

    def test_step_completion_cannot_hide_an_unstamped_decision_target(self):
        guess, _ = self.approve()
        row = "- [decision] Extra cap #stated (2026-02-10)"
        self.add(row)
        step = self.choice("next", "Check refund limit " + guess)
        self.choice("supersedes", f"Done refund limit {step} [[Harbor refunds#^{history.resolver.line_id(row)}]]")
        result = self.compare()
        self.assertEqual(result["before"]["reason"], "missing_write_day")
        self.assertEqual(result["change"]["state"], "unknown")

    def test_completion_of_an_unstamped_step_is_still_only_about_the_step(self):
        guess, _ = self.approve()
        row = f"- [next] Check refund limit {guess} #stated (2026-02-13)"
        self.add(row)
        self.choice("supersedes", f"Done refund limit [[Harbor refunds#^{history.resolver.line_id(row)}]]")
        result = self.compare()
        self.assertEqual(result["before"]["state"], "current")
        self.assertEqual(result["after"]["state"], "current")
        self.assertEqual(result["change"]["state"], "support_lost")
        self.assertEqual(result["change"]["lost"][0]["review"], "unknown")

    def test_objection_to_completion_or_its_approval_keeps_review_uncertain(self):
        guess, _ = self.approve()
        step = self.choice("next", "Refund 75 euros " + guess)
        original = self.note.read_text()
        for tag in ("stated", "inferred"):
            with self.subTest(tag=tag):
                self.note.write_text(original)
                done = self.choice("supersedes", "Done " + step, tag)
                target = done if tag == "stated" else self.choice("endorsed", "Confirmed " + done)
                self.choice("contradiction", "Never completed " + target, written=DAY)
                earlier, = self.compare(later="2026-02-19")["change"]["lost"]
                self.assertEqual(earlier["review"], "no_linked_action")
                lost, = self.compare()["change"]["lost"]
                self.assertEqual(lost["review"], "unknown")
                self.assertFalse(lost["actions_complete"])
                self.choice("next", "Call customer " + guess)
                mixed, = self.compare()["change"]["lost"]
                self.assertEqual(mixed["review"], "required")
                self.assertFalse(mixed["actions_complete"])
                action, = mixed["actions"]
                self.assertIn("Call customer", action["quote"])

    def test_future_and_resolved_objections_do_not_dispute_a_completion(self):
        guess, _ = self.approve()
        step = self.choice("next", "Pay " + guess)
        done = self.choice("supersedes", "Done " + step)
        self.choice("contradiction", "Check " + done, span="@effective:2026-02-21 ")
        objection = self.choice("contradiction", "Not paid " + done)
        self.choice("supersedes", "Resolved " + objection, span=f"@effective:{DAY} ")
        lost, = self.compare()["change"]["lost"]
        self.assertEqual(lost["review"], "no_linked_action")
        self.assertTrue(lost["actions_complete"])

    def test_objection_to_step_leaves_its_status_unknown(self):
        guess, _ = self.approve()
        step = self.choice("next", "Refund 75 euros " + guess)
        self.choice("contradiction", "This was not assigned " + step)
        lost, = self.compare()["change"]["lost"]
        self.assertEqual(lost["review"], "unknown")
        self.assertFalse(lost["actions_complete"])

    def test_incomplete_step_preserves_other_actions_on_this_and_later_choices(self):
        first, _ = self.approve()
        old = CASE["lines"]["first"]["line_id"]
        second = self.choice("supersedes", f"Allow 90 euros [[Harbor refunds#^{old}]]",
                             "inferred", span="@effective:2026-02-11 ")
        self.choice("endorsed", "Agreed " + second, span=f"@effective[2026-02-12,{DAY}) ")
        self.choice("next", "Call first customer " + first)
        unclear = self.choice("next", "Check payment " + first)
        self.add("- supersedes " + unclear)
        self.choice("next", "Refund 85 euros " + second)
        one, two = self.compare()["change"]["lost"]
        for lost, text, complete in ((one, "Call first customer", False), (two, "Refund 85 euros", True)):
            self.assertEqual(lost["review"], "required")
            self.assertEqual(lost["actions_complete"], complete)
            action, = lost["actions"]
            self.assertIn(text, action["quote"])

    def test_incomplete_citation_does_not_erase_open_steps(self):
        guess, yes = self.approve(end="")
        self.choice("supersedes", "Withdraw " + yes, written=DAY, span=f"@effective:{DAY} ")
        self.choice("next", "Pay customer " + guess)
        self.choice("next", "Check address " + guess)
        args = SimpleNamespace(binary=BINARY, root=self.root, vault=CASE["vault"], note=CASE["note"],
                               actor="person:alice", chain=[], query=QUESTION["query"],
                               effective="2026-02-19", recorded_through=DAY, compare_effective=DAY)
        receipt = history.Choices.receipt
        for prefix in ("Approved", "Withdraw", "Pay customer"):
            with self.subTest(prefix=prefix):
                def incomplete(answer, line):
                    result = receipt(answer, line)
                    if prefix in line.quote:
                        answer.reader.full = True
                    return result

                with patch.dict(os.environ, {"HOME": str(self.home), "PATH": os.defpath}, clear=True), \
                        patch.object(history.Choices, "receipt", incomplete):
                    lost, = history.report(args)["change"]["lost"]
                self.assertEqual(lost["review"], "required")
                self.assertEqual(len(lost["actions"]), 2)
                self.assertEqual(lost["actions_complete"], prefix != "Pay customer")
                approval, = lost["approvals"]
                citations = [approval, *approval["withdrawals"], *lost["actions"]]
                flagged, = [x for x in citations if x.get("citation_incomplete")]
                self.assertIn(prefix, flagged["quote"])


if __name__ == "__main__":
    unittest.main()
