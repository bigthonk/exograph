"""Offline checks with the public eval/current fixture and a local portable binary."""

from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import verify

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parents[1] / "eval/current/root"
BINARY = os.environ.get("EXOGRAPH", "exograph")


class Citations(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.env = {"HOME": home.name, "PATH": os.environ["PATH"]}
        if "TZ" in os.environ:
            self.env["TZ"] = os.environ["TZ"]
        self.root = shutil.copytree(FIXTURE, Path(home.name) / "root")
        self.org = self.root / "vaults/org"
        self.caller = ["--root", self.root, "--as", "agent:reader", "--for", "person:alex"]

    def line(self, number, note="operations.md", vault="org"):
        args = dict(vault=vault, note=note, lines=[number, number], verbosity="detailed")
        output = subprocess.check_output(
            [BINARY, "call", *self.caller, "read", json.dumps(args)], env=self.env
        )
        return json.loads(output)["lines"][0]

    def loc(self, number, note="operations.md", vault="org"):
        return self.line(number, note, vault)["loc"]

    def run_cli(self, raw, code, day="2026-03-01"):
        date_args = [] if day is None else ["--on", day]
        job = subprocess.run(
            [sys.executable, HERE / "verify.py", "--binary", BINARY, *self.caller, *date_args],
            input=raw, capture_output=True, env=self.env, timeout=15,
        )
        self.assertEqual(job.returncode, code, job)
        self.assertEqual(job.stderr, b"")
        body = json.loads(job.stdout)
        self.assertIs(body["ok"], code == 0)
        self.assertEqual(body["check"], "structure")
        if code != 2:
            self.assertEqual(body.keys(), {"ok", "check", "on", "results"})
            if day is not None:
                self.assertEqual(body["on"], day)
        return body

    def check_one(self, loc, day, code, **result):
        body = self.run_cli(json.dumps([loc]).encode(), code, day)
        self.assertEqual(body["results"], [result])

    def check(self, locations, *expected, day="2026-03-01"):
        code = int(any(status != "verified" for status in expected))
        body = self.run_cli(json.dumps(locations).encode(), code, day)
        self.assertEqual([r["status"] for r in body["results"]], list(expected))
        return body["results"]

    def test_pager_two_hops(self):
        args = dict(query="pager", scope=["notes"], verbosity="detailed")
        output = subprocess.check_output(
            [BINARY, "call", *self.caller, "search", json.dumps(args)], env=self.env
        )
        first = json.loads(output)["hits"][0]["line"]["loc"]
        self.assertEqual(first, self.loc(11))
        example = (HERE / "README.md").read_text().split("```json")[1].split("```")[0]
        self.assertEqual(json.loads(example), [first])
        second = self.loc(9, "revisions.md")
        last = self.loc(10, "revisions.md")
        results = self.check([first, second, last], "invalid", "invalid", "verified")
        self.assertEqual(results[0]["effective"], [last])
        self.assertEqual(results[1]["effective"], [last])
        self.assertNotIn("control room", json.dumps(results))

    def test_all_dated_questions(self):
        cases = json.loads((FIXTURE.parent / "cases.json").read_text())
        for case in cases:
            refs = {}
            for key in case["valid"]:
                path, number = key.rsplit(":", 1)
                refs[key] = self.loc(int(number), path.removeprefix("org/"))
            for row in case["dates"]:
                with self.subTest(question=case["question"], day=row["as_of"]):
                    current = row.get("effective", row.get("conflict"))
                    expected = ["verified" if key in current else "invalid" for key in refs]
                    results = self.check(list(refs.values()), *expected, day=row["as_of"])
                    for result in results:
                        if result["status"] == "invalid":
                            self.assertEqual(result["reason"], "not_effective")

    def test_future_drill_and_read_only_rebuild(self):
        old, new = self.loc(12), self.loc(13)

        def snapshot():
            return {p: p.read_bytes() if p.is_file() else None for p in self.root.rglob("*")}

        for _ in range(2):
            before = snapshot()
            self.assertEqual(self.line(12)["superseded_by"], [new])
            self.check_one(old, "2026-12-31", 0, status="verified")
            self.check_one(new, "2026-12-31", 1, status="invalid",
                           reason="not_effective", effective=[])
            self.check([old, new], "invalid", "verified", day="2027-01-01")
            self.check_one(old, "2027-01-01", 1, status="invalid",
                           reason="not_effective", effective=[new])
            self.check_one(new, "2027-01-01", 0, status="verified")
            self.assertEqual(before, snapshot())
            if not (self.root / "index").exists():
                subprocess.run([BINARY, "sync", "--no-fetch", "--root", self.root],
                               check=True, env=self.env, stdout=subprocess.DEVNULL)

    def test_fabricated_and_edited(self):
        loc = self.loc(10)
        fabricated = self.check([dict(loc, lines=[99, 99]), dict(loc, lines=[1, 1]),
                                 dict(loc, line_id="0" * 12)], "invalid", "invalid", "invalid")
        self.assertEqual([r["reason"] for r in fabricated], ["line"] * 3)
        with (self.org / "operations.md").open("a") as f:
            f.write("\n")
        stale, _ = self.check([loc, self.loc(10)], "invalid", "verified")
        self.assertEqual(stale["reason"], "revision")

    def test_scoped_location_is_literal(self):
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace("teams = []", 'teams = ["on-call"]'))
        team = self.root / "vaults/team/on-call"
        team.mkdir(parents=True)
        note = "-request $(echo hello).md"
        shutil.copyfile(self.org / "operations.md", team / note)
        loc = self.loc(10, note, "team/on-call")
        self.check([loc, dict(loc, vault="team/oncall")], "verified", "incomplete")

    def test_missing_path_with_a_matching_title(self):
        loc = self.loc(11)
        note = self.org / loc["note"]
        note.unlink()
        (self.org / "other.md").write_text("---\ntitle: operations.md\n---\n")
        self.check([loc], "incomplete")
        note.write_text("shorter\n")
        stale, = self.check([loc], "invalid")
        self.assertEqual(stale["reason"], "revision")

    def test_revocation_matches_absence_even_with_same_path_in_org(self):
        config = self.root / "exograph.toml"
        initial = config.read_text()
        config.write_text(initial.replace("teams = []", 'teams = ["ops"]'))
        team = self.root / "vaults/team/ops"
        shutil.copytree(self.org, team)
        loc = self.loc(10, vault="team/ops")
        self.check([loc], "verified")
        config.write_text(initial.replace("[people.sam]\nteams = []",
                                          '[people.sam]\nteams = ["ops"]'))
        revoked = self.check([loc], "incomplete")
        shutil.rmtree(team)
        config.write_text(initial)
        self.assertEqual(self.check([loc], "incomplete"), revoked)
        self.assertNotIn("ops", json.dumps(revoked))

    def test_incomplete(self):
        loc = self.loc(10)
        (self.org / "skipped.md").symlink_to("operations.md")
        self.check([loc], "incomplete")
        shutil.rmtree(self.root)
        self.check([loc], "incomplete")

    def test_status_failure(self):
        loc = self.loc(10)
        args = ([BINARY, "call", *self.caller], [loc], verify.day("2026-03-01"))
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired(BINARY, 10)):
            self.assertEqual(verify.verify(*args), [{"status": "incomplete"}])
        status = dict(server=dict(vaults=["org"], config_error="bad config"),
                      vault=dict(skipped=dict(oversize=0, unreadable=0)))
        with patch.object(verify, "call", return_value=status) as call:
            self.assertEqual(verify.verify(*args), [{"status": "incomplete"}])
            call.assert_called_once_with(args[0], "status", {})

    def test_removed_source_and_broken_pointer(self):
        sources = self.org / "sources"
        sources.mkdir()
        memo = sources / "memo.md"
        memo.write_text("---\ntitle: Memo\n---\nDrill on Tuesday\n")
        with (self.org / "operations.md").open("a") as f:
            f.write("- [rule] Tuesday #stated src:[[Memo]] (2026-01-01)\n")
        loc = self.loc(16)
        self.check([loc], "verified")
        memo.unlink()
        self.check([loc], "incomplete")
        replacement = self.loc(9, "revisions.md")
        (self.org / "operations.md").unlink()
        self.check([replacement], "incomplete")

    def test_bounded_chain(self):
        with (self.org / "operations.md").open("a") as f:
            f.write("- [rule] Original #stated (2026-01-01)\n")
        for i in range(verify.MAX_NODES):
            previous = self.loc(16 + i)["line_id"]
            with (self.org / "operations.md").open("a") as f:
                f.write(f"- [supersedes] Update [[Operations#^{previous}]] #stated (2026-02-01)\n")
        self.check([self.loc(16)], "incomplete")
        self.check([self.loc(17)], "invalid")

    def test_future_branch_must_also_be_readable(self):
        first = self.loc(11)
        with (self.org / "revisions.md").open("a") as f:
            f.write(f"- [supersedes] Later [[Operations#^{first['line_id']}]] #stated (2027-01-01)\n")
        self.check([first], "verified", day="2026-01-31")
        with (self.org / "revisions.md").open("a") as f:
            f.write(f"- [supersedes] Undated [[Operations#^{first['line_id']}]] #stated\n")
        self.check([first], "incomplete", day="2026-01-31")

    def test_branches_join_after_sync(self):
        first = self.loc(12)
        subprocess.run([BINARY, "sync", "--no-fetch", "--root", self.root],
                       check=True, env=self.env, stdout=subprocess.DEVNULL)
        self.check([first], "verified")
        # Only the other note changes. No sync between the edit and the check.
        with (self.org / "revisions.md").open("a") as f:
            for plan in ("A", "B"):
                f.write(f"- [supersedes] Plan {plan} [[Operations#^{first['line_id']}]] "
                        "#stated (2026-02-01)\n")
        a, b = (self.loc(i, "revisions.md")["line_id"] for i in (11, 12))
        with (self.org / "revisions.md").open("a") as f:
            f.write(f"- [supersedes] Joint [[Revisions#^{a}]] [[Revisions#^{b}]] "
                    "#stated (2026-03-01)\n")
        result, = self.check([first], "invalid")
        self.assertEqual(result["effective"], [self.loc(13, "revisions.md")])

    def test_overlapping_validity(self):
        with (self.org / "operations.md").open("a") as f:
            f.write("- [rule] @effective[2026,2027) Original #stated (2026-01-01)\n")
        previous = self.loc(16)["line_id"]
        with (self.org / "operations.md").open("a") as f:
            f.write(f"- [supersedes] Update [[Operations#^{previous}]] #stated (2026-06)\n")
        first, replacement = self.loc(16), self.loc(17)
        self.check_one(first, "2026-05-31", 0, status="verified")
        self.check_one(first, "2026-06-01", 1, status="incomplete")
        self.check_one(replacement, "2026-06-01", 0, status="verified")
        self.check_one(first, "2027-01-01", 1, status="invalid",
                       reason="not_effective", effective=[replacement])

    def test_review_without_pointer(self):
        categories = ("supersedes", "endorsed", "contradiction")
        with (self.org / "operations.md").open("a") as f:
            for category in categories:
                f.write(f"- [{category}] Missing pointer #stated (2026-01-01)\n")
        for number, category in enumerate(categories, 16):
            with self.subTest(category=category):
                review = self.line(number)
                self.assertEqual(review["category"], category)
                self.assertEqual(review["pointers"], [])
                self.check_one(review["loc"], "2026-06-01", 1, status="incomplete")

    def test_unresolved_endorsement(self):
        target = self.loc(14)["line_id"]
        with (self.org / "revisions.md").open("a") as f:
            f.write(f"- [endorsed] Checked [[Operations#^{target}]] #stated (2026-06-01)\n")
        endorsement = self.loc(11, "revisions.md")
        self.check_one(endorsement, "2026-05-31", 1, status="invalid",
                       reason="not_effective", effective=[])
        self.check_one(endorsement, "2026-06-01", 0, status="verified")
        # Change only the target line's ID, leaving the endorsement untouched.
        note = self.org / "operations.md"
        note.write_text(note.read_text().replace("at noon", "at one"))
        review = self.line(11, "revisions.md")
        self.assertEqual(review["loc"], endorsement)
        self.assertEqual(review["pointers"], [
            dict(type="endorses", target="Operations", line_id=target, resolved=False)
        ])
        self.check_one(endorsement, "2026-06-01", 1, status="incomplete")

    def test_default_day_is_utc(self):
        with (self.org / "operations.md").open("a") as f:
            f.write("- [rule] Open daily #stated (2000-01-01)\n")
        raw = json.dumps([self.loc(16)]).encode()
        # Opposite local dates expose a local-time default at any hour.
        for zone in ("UTC-14", "UTC+12"):
            with self.subTest(zone=zone):
                self.env["TZ"] = zone
                before = datetime.now(timezone.utc).date().isoformat()
                body = self.run_cli(raw, 0, day=None)
                after = datetime.now(timezone.utc).date().isoformat()
                self.assertIn(body["on"], (before, after))
                self.assertEqual(body["results"], [{"status": "verified"}])

    def test_incomplete_reads(self):
        loc = self.loc(10)
        command = [BINARY, "call", *self.caller]
        on = verify.day("2026-03-01")
        with patch.dict(os.environ, self.env, clear=True):
            body = verify.call(command, "read", dict(vault="org", note="operations.md",
                                                    lines=[10, 10], verbosity="detailed"))
        with patch.object(subprocess, "run") as run:
            def trace(**changes):
                raw = json.dumps(dict(body, **changes)).encode()
                run.return_value = subprocess.CompletedProcess(command, 0, stdout=raw)
                return verify.trace(command, loc, on)

            self.assertEqual(trace(), {"status": "verified"})
            with self.assertRaises(verify.Incomplete):
                trace(cut=True)
            with self.assertRaises(verify.Incomplete):
                trace(truncated=True)
            with self.assertRaises(verify.Incomplete):
                trace(superseded=[{"line": 10, "by": [loc]}])
            with self.assertRaisesRegex(verify.Invalid, "^line$"):
                trace(lines=[])

    def test_cycles_and_unsafe_edges(self):
        first, second = self.loc(11), self.loc(9, "revisions.md")
        command = [BINARY, "call", *self.caller]
        on = verify.day("2026-01-01")
        with patch.dict(os.environ, self.env, clear=True):
            body = verify.call(command, "read", dict(vault="org", note="operations.md",
                                                    lines=[11, 11], verbosity="detailed"))
        # Even a matching return pointer cannot make a cycle valid.
        pointer = dict(type="supersedes", line_id=first["line_id"], resolved=True)
        for edge in [first, dict(second, vault="team/hidden"), dict(second, note="../x.md")]:
            line = dict(body["lines"][0], superseded_by=[edge], pointers=[pointer])
            with patch.object(verify, "read", return_value=line) as read:
                with self.assertRaises(verify.Incomplete):
                    verify.trace(command, first, on)
                read.assert_called_once_with(command, first)

    def test_broken_successor_is_incomplete(self):
        first, second = self.loc(11), self.loc(9, "revisions.md")
        original = dict(loc=first, valid={"from": "2026-01-01"}, superseded_by=[second])
        child = dict(loc=second, valid={"from": "2026-02-01"}, pointers=[])
        for broken in [child, verify.Invalid("revision"), verify.Invalid("line")]:
            with patch.object(verify, "read", side_effect=[original, broken]):
                with self.assertRaises(verify.Incomplete):
                    verify.trace([], first, verify.day("2026-01-31"))

    def test_closed_stdin(self):
        with patch.object(sys, "argv", ["verify.py", *map(str, self.caller)]), \
                patch.object(sys, "stdin", None), patch.object(sys, "stdout", io.StringIO()) as out:
            self.assertEqual(verify.main(), 2)
            self.assertEqual(json.loads(out.getvalue())["error"], "invalid_input")

    def test_bad_inputs(self):
        loc = self.loc(10)
        duplicate = json.dumps([loc]).replace('{"', '{"vault":"org","', 1)
        full = json.dumps([loc] * 16).encode().ljust(65536)
        self.assertEqual(len(self.run_cli(full, 0)["results"]), 16)
        for raw in [b"", b"\xff", b"[" * 2000, duplicate.encode(), full + b" ",
                    b"[]", b"null", b"[NaN]", json.dumps([loc] * 17).encode()]:
            self.run_cli(raw, 2)
        for fields in [dict(vault="*"), dict(vault="person/sam\n"), dict(lines=[True, True]),
                       dict(note="../escape.md"), dict(note="/absolute.md"), dict(note="x\\a.md"),
                       dict(note="\ud800.md"), dict(note="x\u0000.md"), dict(lines=[1, 2]),
                       dict(checksum="bad"), dict(line_id="0"), dict(tool="note_append")]:
            self.run_cli(json.dumps([loc, dict(loc, **fields)]).encode(), 2)
        self.run_cli(json.dumps([loc]).encode(), 2, "2026-02-29")


class CodeSupport(unittest.TestCase):
    """The pins from eval/drift_review.md, with the mirror past the file move."""

    @classmethod
    def setUpClass(cls):
        home = tempfile.TemporaryDirectory()
        cls.addClassCleanup(home.cleanup)
        cls.env = dict(HOME=home.name, PATH=os.environ["PATH"], GIT_CONFIG_NOSYSTEM="1")
        demo = HERE.parents[1] / "demo/decision"
        cls.root = shutil.copytree(demo / "root", Path(home.name) / "root")
        with (cls.root / "exograph.toml").open("a") as config:
            config.write('\n[agents.reader]\nkind = "ai"\nowner = "person:ines"\n')
        expected = json.loads((demo / "expected.json").read_text())
        cls.pin = expected["decision"]["anchor"]
        cls.commits = {r["name"]: r["commit"] for r in expected["revisions"]}
        mirror = cls.root / "mirrors/example.test/juniper/webhooks.git"
        mirror.mkdir(parents=True)

        def git(*args, **kwargs):
            return subprocess.check_output(["git", "-C", mirror, *args], env=cls.env, **kwargs)

        git("init", "-q", "--bare", "-b", "main", "--object-format=sha1")
        with (demo / "history.fi").open("rb") as history:
            git("fast-import", "--quiet", "--done", stdin=history)
        # Leave 'removed' in the mirror, unreachable from the tracked branch.
        git("update-ref", "refs/heads/main", cls.commits["moved"])
        git("fast-import", "--quiet", "--done", input=b"""commit refs/heads/main
committer Ines <ines@example.test> 1785747700 +0000
data 5
Probe
from refs/heads/main^0
M 100644 inline probe.py
data <<END
def probe():
    ping()
    ping()
    ping()


def repeated():
    return 1


def repeated():
    return 2
END
M 100644 inline probe.txt
data <<END
    ping()
END
M 100644 inline @scope/my #file%.py
data <<END
def L7():
    return 42
END

done
""")
        cls.commits["probe"] = git("rev-parse", "HEAD").decode().strip()
        subprocess.check_call([BINARY, "sync", "--no-fetch", "--root", cls.root],
                              env=cls.env, stdout=subprocess.DEVNULL)

    def entry(self, target="retry.py#retry_delay", revision="pinned", symbol="retry_delay",
              quote="    return 30"):
        anchor = f"code://example.test/juniper/webhooks/{target}@{self.commits[revision]}"
        return dict(anchor=anchor, symbol=symbol, quote=quote)

    def check(self, entries, code, *results, caller=("--as", "person:ines")):
        job = subprocess.run(
            [sys.executable, HERE / "verify.py", "--binary", BINARY, "--root", self.root,
             *caller, "--support"],
            input=json.dumps(entries).encode(), capture_output=True, env=self.env, timeout=15,
        )
        self.assertEqual(job.returncode, code, job)
        self.assertEqual(job.stderr, b"")
        expected = dict(ok=code == 0, check="predicates", semantic_support="not_checked",
                        results=list(results))
        if code == 2:
            expected = dict(ok=False, check="predicates", error="invalid_input")
        self.assertEqual(json.loads(job.stdout), expected)

    def test_caller_chain_and_refusal(self):
        caller = ["--as", "agent:reader", "--for"]
        self.check([self.entry()], 0, dict(address="verified", support="matched", lines=[7, 7]),
                   caller=[*caller, "person:ines"])
        self.check([self.entry()], 1, dict(address="incomplete", support="incomplete"),
                   caller=[*caller, "person:mara"])

    def test_encoded_pin(self):
        entry = self.entry("@scope/my%20%23file%25.py#%4C7", "probe", "L7", "    return 42")
        self.check([entry], 0, dict(address="verified", support="matched", lines=[2, 2]))

    def test_pinned_even_after_move(self):
        self.assertEqual(self.entry()["anchor"], self.pin)
        examples = (HERE / "README.md").read_text().split("```json")
        self.assertEqual(json.loads(examples[2].split("```")[0]), [self.entry()])
        self.check([self.entry(), self.entry("retry.py#L6-L7",
                                             quote="def retry_delay(attempt):\n    return 30\n"),
                    self.entry("delivery.py#wait_before", "moved", "wait_before",
                               "    return 30 * 2 ** (attempt - 1)")], 0,
                   dict(address="verified", support="matched", lines=[7, 7]),
                   dict(address="verified", support="matched", lines=[6, 7]),
                   dict(address="verified", support="matched", lines=[14, 14]))

    def test_readable_but_unrelated(self):
        # deliver calls retry_delay. A mention cannot satisfy the symbol predicate.
        unrelated = self.entry("retry.py#deliver", quote="            sleep(retry_delay(attempt))")
        self.check([unrelated], 1, dict(address="verified", support="mismatch", reason="symbol"))
        self.check([self.entry("retry.py", "renamed")], 1,
                   dict(address="verified", support="mismatch", reason="symbol"))
        self.check([self.entry("retry.py", symbol="deliver"), self.entry(revision="doubled"),
                    self.entry()], 1,
                   dict(address="verified", support="mismatch", reason="outside_symbol"),
                   dict(address="verified", support="mismatch", reason="quote"),
                   dict(address="verified", support="matched", lines=[7, 7]))

    def test_ambiguous_including_overlaps(self):
        for quote in ("    ping()", "    ping()\n    ping()"):
            self.check([self.entry("probe.py#probe", "probe", "probe", quote)], 1,
                       dict(address="verified", support="ambiguous", reason="quote"))
        self.check([self.entry("probe.py", "probe", "repeated", "    return 1")], 1,
                   dict(address="verified", support="ambiguous", reason="symbol"))

    def test_incomplete_context(self):
        self.check([self.entry("probe.txt", "probe", "probe", "    ping()")], 1,
                   dict(address="verified", support="incomplete"))
        for entry in (self.entry("retry.py#wait_before", "moved"),
                      self.entry("delivery.py#send", "removed", "send", "    return post(event)"),
                      self.entry("retry.py#L6-L99"),
                      dict(self.entry(), anchor=self.pin.replace("/retry.py#retry_delay", "")),
                      dict(self.entry(), anchor=self.pin.replace("juniper", "unknown"))):
            self.check([entry], 1, dict(address="incomplete", support="incomplete"))

    def test_no_fallback_on_partial_or_wrong_read(self):
        command = [BINARY, "call", "--root", self.root, "--as", "agent:reader",
                   "--for", "person:alex"]
        args = dict(anchor=self.pin, verbosity="detailed")
        loc = dict(repo="example.test/juniper/webhooks", path="retry.py", lines=[6, 7],
                   symbol="retry_delay", commit=self.commits["pinned"])
        body = dict(loc=loc, text="def retry_delay(attempt):\n    return 30\n",
                    outline=[dict(loc=loc)], truncated=False)

        def result(**changes):
            reply = json.dumps(dict(body, **changes)).encode()
            with patch.object(subprocess, "run") as run:
                run.return_value = subprocess.CompletedProcess(command, 0, stdout=reply)
                verdict = verify.check_code(command, self.entry())
                run.assert_called_once_with(
                    [*command, "read", json.dumps(args)], stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10,
                )
                return verdict

        self.assertEqual(result(), dict(address="verified", support="matched", lines=[7, 7]))
        for change in (dict(cut=True), dict(truncated=True), dict(error={"code": "not_found"}),
                       dict(loc=dict(loc, commit=self.commits["doubled"])),
                       dict(loc=dict(loc, path="other.py")), dict(text="    return 30\n")):
            self.assertEqual(result(**change), dict(address="incomplete", support="incomplete"))
        self.assertEqual(result(outline=[dict(loc=dict(loc, symbol="other"))]),
                         dict(address="verified", support="incomplete"))

    def test_invalid_predicates(self):
        entry = self.entry()
        for change in (dict(anchor=self.pin[:-1]), dict(anchor=self.pin.split("@")[0] + "@HEAD"),
                       dict(anchor=self.pin.replace("retry.py", "%2E%2E/retry.py")),
                       dict(anchor=self.pin.replace("retry.py", "%FF.py")),
                       dict(anchor="../retry.py"), dict(symbol=""), dict(quote=" \n"),
                       dict(quote="\ud800"), dict(tool="note_append")):
            self.check([entry, dict(entry, **change)], 2)
        self.check([dict(anchor=self.pin)], 2)
        self.check([entry], 2, caller=["--as", "person:ines", "--on", "2026-01-01"])


if __name__ == "__main__":
    unittest.main()
