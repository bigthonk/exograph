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

    repo = "example.test/juniper/webhooks"
    archive = repo + "/archive"

    @classmethod
    def setUpClass(cls):
        home = tempfile.TemporaryDirectory()
        cls.addClassCleanup(home.cleanup)
        cls.env = dict(HOME=home.name, PATH=os.environ["PATH"], GIT_CONFIG_NOSYSTEM="1")
        demo = HERE.parents[1] / "demo/decision"
        cls.root = shutil.copytree(demo / "root", Path(home.name) / "root")
        with (cls.root / "exograph.toml").open("a") as config:
            config.write('\n[agents.reader]\nkind = "ai"\nowner = "person:ines"\n')
            config.write(f'\n[[repo]]\nid = "{cls.archive}"\nurl = "https://{cls.archive}"\n'
                         'refs = ["HEAD"]\n')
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
        # The second repository has the same paths but never gets the guard edit.
        shutil.copytree(mirror, cls.root / f"mirrors/{cls.archive}.git")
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
M 100644 inline before.py
data <<END
if ready:
    def run():
        return 1
END
done
""")
        cls.commits["probe"] = git("rev-parse", "HEAD").decode().strip()
        source = git("show", "HEAD:delivery.py")
        guard = b"        if attempt < ATTEMPTS:"
        changed = source.replace(guard, b"        if attempt == 1:")
        for name, contents in (
            ("guard", changed + b"\n\nif paused:\n    def run():\n        return 1\n"),
            ("copy", source + b"\n\ndef send():\n    return False\n"),
            ("decoy", changed + b"\n\ndef other():\n    while True:\n" + guard + b"\n            pass\n"),
        ):
            remove = b"D before.py\n" if name == "guard" else b""
            git("fast-import", "--quiet", "--done", input=(
                b"commit refs/heads/main\ncommitter Ines <ines@example.test> 1785747800 +0000\n"
                b"data 4\nTest\nfrom refs/heads/main^0\n" + remove + b"M 100644 inline delivery.py\ndata "
                + str(len(contents)).encode() + b"\n" + contents + b"\ndone\n"))
            cls.commits[name] = git("rev-parse", "HEAD").decode().strip()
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

    def original(self):
        return dict(self.entry("retry.py#send", "renamed", "send",
                               "            sleep(wait_before(attempt))"),
                    condition="        if attempt < ATTEMPTS:")

    def compare(self, candidate, code, entries=None, owner="person:ines", extra=()):
        job = subprocess.run(
            [sys.executable, HERE / "verify.py", "--binary", BINARY, "--root", self.root,
             "--as", "agent:reader", "--for", owner, "--reviewed-candidate", candidate, *extra],
            input=json.dumps([self.original()] if entries is None else entries).encode(),
            capture_output=True, env=self.env, timeout=15,
        )
        self.assertEqual(job.returncode, code, job)
        self.assertEqual(job.stderr, b"")
        body = json.loads(job.stdout)
        self.assertEqual(body["check"], "comparison")
        self.assertIs(body["ok"], code == 0)
        if code == 2:
            self.assertEqual(body, dict(ok=False, check="comparison", error="invalid_input"))
        else:
            self.assertEqual(body["semantic_support"], "not_checked")
            self.assertEqual(list(body), ["ok", "check", "semantic_support", "before", "after"])
        return body

    def test_reviewed_rename_and_guard(self):
        section = (HERE / "README.md").read_text().split("## Compare a reviewed move")[1]
        example = section.split("```json")[1].split("```")[0]
        self.assertEqual(json.loads(example), [self.original()])
        self.assertIn("candidate='" + self.entry("delivery.py#send", "moved")["anchor"] + "'", section)
        before = dict(anchor=self.original()["anchor"], address="verified", support="matched",
                      symbol=dict(status="matched", lines=[17, 23]),
                      quote=dict(status="matched", lines=[22, 22]),
                      condition=dict(status="matched", lines=[21, 21]))
        for revision, code, change in (
            ("moved", 0, {}),
            ("guard", 1, dict(condition=dict(status="mismatch"), support="mismatch")),
            ("copy", 1, dict(symbol=dict(status="ambiguous"), support="ambiguous")),
        ):
            candidate = self.entry("delivery.py#send", revision)["anchor"]
            result = self.compare(candidate, code)
            self.assertEqual(result["before"], before)
            self.assertEqual(result["after"], dict(before, anchor=candidate, **change))

    def test_identical_symbol_under_an_outer_guard(self):
        entry = self.entry("before.py#run", "probe", "run", "    def run():\n        return 1")
        candidate = self.entry("delivery.py#run", "guard")["anchor"]
        self.check([entry, dict(entry, anchor=candidate)], 0,
                   dict(address="verified", support="matched", lines=[2, 3]),
                   dict(address="verified", support="matched", lines=[27, 28]))
        result = self.compare(candidate, 1, [dict(entry, condition="if ready:")])
        self.assertEqual(result["before"]["support"], "matched")
        self.assertEqual(result["before"]["condition"], dict(status="matched", lines=[1, 1]))
        self.assertEqual(result["after"]["condition"], dict(status="mismatch"))
        for key in ("symbol", "quote"):
            self.assertEqual(result["after"][key], dict(status="matched", lines=[27, 28]))

    def test_reviewed_webhook_wait(self):
        entry = dict(self.entry(), condition="def retry_delay(attempt):")
        shifted = self.entry("retry.py#L12-L13", "shifted")["anchor"]
        result = self.compare(shifted, 0, [entry])
        self.assertEqual(result["before"]["quote"]["lines"], [7, 7])
        self.assertEqual(result["after"]["quote"]["lines"], [13, 13])
        doubled = self.entry(revision="doubled")["anchor"]
        result = self.compare(doubled, 1, [entry])
        self.assertEqual(result["after"]["quote"], dict(status="mismatch"))
        self.assertEqual(result["after"]["symbol"], dict(status="matched", lines=[12, 14]))
        self.assertEqual(result["after"]["condition"], dict(status="matched", lines=[12, 12]))

    def test_reviewed_location_binds_the_quote_and_context(self):
        # The quote alone moved. Its guard is outside the reviewed line range.
        line = self.entry("delivery.py#L22", "moved")["anchor"]
        self.compare(line, 0)
        separated = dict(self.original(), condition="        if post(event):")
        result = self.compare(line, 1, [separated])
        self.assertEqual(result["after"]["reason"], "not_adjacent")
        block = dict(self.original(), condition="        if post(event):\n"
                                                "            return True\n"
                                                "        if attempt < ATTEMPTS:\n")
        result = self.compare(line, 0, [block])
        self.assertEqual(result["after"]["condition"], dict(status="matched", lines=[19, 21]))
        decoy = self.entry("delivery.py#L22", "decoy")["anchor"]
        self.assertEqual(self.compare(decoy, 1)["after"]["reason"], "not_adjacent")
        wrong = self.entry("delivery.py#L21", "moved")["anchor"]
        result = self.compare(wrong, 1)["after"]
        self.assertEqual(result["quote"], dict(status="mismatch"))
        self.assertEqual(result["condition"], dict(status="matched", lines=[21, 21]))
        self.assertEqual(result["symbol"]["status"], "matched")
        other = self.entry("delivery.py#L12-L14", "moved")["anchor"]
        self.assertEqual(self.compare(other, 1)["after"]["symbol"], dict(status="mismatch"))
        # A new name cannot replace the caller's original expectation.
        changed = dict(self.original(), symbol="deliver")
        result = self.compare(line, 1, [changed])
        for side in ("before", "after"):
            self.assertEqual(result[side]["symbol"], dict(status="mismatch"))
            self.assertEqual(result[side]["quote"]["status"], "matched")
            self.assertEqual(result[side]["condition"]["status"], "matched")

    def test_reviewed_file_requires_unique_and_related_evidence(self):
        file = self.entry("delivery.py", "moved")["anchor"]
        self.compare(file, 0)
        outside = dict(self.original(), symbol="wait_before")
        self.assertEqual(self.compare(file, 1, [outside])["after"]["reason"], "outside_symbol")
        repeated = self.entry("probe.py", "probe", "probe", "    ping()")
        result = self.compare(repeated["anchor"], 1, [dict(repeated, condition="    ping()")])
        self.assertEqual(result["after"]["quote"], dict(status="ambiguous"))
        self.assertEqual(result["after"]["condition"], dict(status="ambiguous"))
        self.assertEqual(result["after"]["symbol"]["status"], "matched")
        plain = self.entry("probe.txt", "probe", "probe", "    ping()")
        result = self.compare(plain["anchor"], 1, [dict(plain, condition="def probe():")])
        self.assertEqual(result["after"]["symbol"], dict(status="incomplete"))
        self.assertEqual(result["after"]["quote"], dict(status="matched", lines=[1, 1]))
        self.assertEqual(result["after"]["condition"], dict(status="mismatch"))

    def test_reviewed_missing_and_refused(self):
        candidate = self.entry("delivery.py#send", "moved")["anchor"]
        missing = self.entry("delivery.py#send", "removed")["anchor"]
        unknown = dict(status="incomplete")
        withheld = dict(address="incomplete", support="incomplete", symbol=unknown,
                        quote=unknown, condition=unknown)
        result = self.compare(missing, 1)
        self.assertEqual(result["before"]["support"], "matched")
        self.assertEqual(result["after"], withheld)
        clipped = self.entry("delivery.py#L22-L99", "moved")["anchor"]
        self.assertEqual(self.compare(clipped, 1)["after"], withheld)
        result = self.compare(candidate, 1, [dict(self.original(), anchor=missing)])
        self.assertEqual(result["before"], withheld)
        self.assertEqual(result["after"]["support"], "matched")
        result = self.compare(candidate, 1, owner="person:mara")
        self.assertEqual(result["before"], withheld)
        self.assertEqual(result["after"], withheld)

    def test_requires_one_explicit_review(self):
        original = self.original()
        candidate = self.entry("delivery.py#send", "moved")["anchor"]
        for entries in ([], [original, original], [self.entry()], [dict(original, condition=" ")],
                        [dict(original, condition="\ud800")], [dict(original, candidate=candidate)],
                        [dict(original, proposal={})]):
            self.compare(candidate, 2, entries)
        self.compare(candidate[:-1], 2)
        self.compare(candidate, 2, extra=["--support"])
        self.compare(candidate, 2, extra=["--reviewed-candidate", candidate])

    def premise(self, repo, revision="moved", target="delivery.py#send"):
        original = self.original()
        original["anchor"] = original["anchor"].replace(self.repo, repo)
        candidate = self.entry(target, revision)["anchor"].replace(self.repo, repo)
        return dict(repo=repo, original=original, reviewed_candidate=candidate)

    def batch(self, entries, code, owner="person:ines", extra=()):
        job = subprocess.run(
            [sys.executable, HERE / "verify.py", "--binary", BINARY, "--root", self.root,
             "--as", "agent:reader", "--for", owner, "--reviewed-batch", *extra],
            input=entries if isinstance(entries, bytes) else json.dumps(entries).encode(),
            capture_output=True, env=self.env, timeout=15,
        )
        self.assertEqual(job.returncode, code, job)
        self.assertEqual(job.stderr, b"")
        body = json.loads(job.stdout)
        self.assertEqual(body["check"], "reviewed_batch")
        self.assertIs(body["ok"], code == 0)
        if code == 2:
            self.assertEqual(body, dict(ok=False, check="reviewed_batch", error="invalid_input"))
        else:
            self.assertEqual(body["semantic_support"], "not_checked")
            self.assertEqual([r["premise"] for r in body["results"]], list(range(1, len(entries) + 1)))
        return body

    def test_batch_webhook_wait(self):
        section = (HERE / "README.md").read_text().split("## Check every reviewed pin")[1]
        entries = json.loads(section.split("```json")[1].split("```")[0])
        report = self.batch(entries, 1)
        self.assertEqual(report["matched"], 1)
        self.assertTrue(report["partial"])
        call, wait = report["results"]
        self.assertTrue(call["ok"])
        self.assertFalse(wait["ok"])
        self.assertEqual(wait["before"]["anchor"], self.pin)
        self.assertEqual(wait["before"]["support"], "matched")
        self.assertEqual(wait["after"]["anchor"], self.entry(revision="doubled")["anchor"])
        self.assertEqual(wait["after"]["quote"], dict(status="mismatch"))
        self.assertEqual(wait["after"]["symbol"], dict(status="matched", lines=[12, 14]))

    def test_batch_mixed_repositories(self):
        changed = self.premise(self.repo, "guard")
        missing = self.premise(self.archive, target="missing.py#send")
        intact = self.premise(self.archive)
        entries = [changed, missing, intact]
        report = self.batch(entries, 1)
        self.assertTrue(report["partial"])
        self.assertEqual(report["matched"], 1)
        guard, absent, moved = report["results"]
        for row, entry in zip(report["results"], entries):
            self.assertEqual(row["before"]["anchor"], entry["original"]["anchor"])
            self.assertEqual(row["before"]["support"], "matched")
        self.assertEqual(guard["after"]["anchor"], changed["reviewed_candidate"])
        self.assertEqual(guard["after"]["quote"], dict(status="matched", lines=[22, 22]))
        self.assertEqual(guard["after"]["symbol"], dict(status="matched", lines=[17, 23]))
        self.assertEqual(guard["after"]["condition"], dict(status="mismatch"))
        self.assertEqual(guard["after"]["support"], "mismatch")
        self.assertEqual(moved["after"]["anchor"], intact["reviewed_candidate"])
        self.assertEqual(moved["after"]["support"], "matched")
        self.assertEqual(absent["after"]["support"], "incomplete")
        self.assertNotIn("missing.py", json.dumps(report))
        self.assertNotIn("lines", json.dumps(absent["after"]))
        shutil.rmtree(self.root / "index")
        subprocess.check_call([BINARY, "sync", "--no-fetch", "--root", self.root],
                              env=self.env, stdout=subprocess.DEVNULL)
        self.assertEqual(self.batch(entries, 1), report)

    def test_batch_both_sides_required(self):
        intact = self.premise(self.repo)
        archived = self.premise(self.archive)
        report = self.batch([archived, intact], 0)
        self.assertEqual(report["matched"], 2)
        self.assertFalse(report["partial"])
        # A matching target cannot rescue a failed original.
        wrong_symbol = self.pin.replace(self.repo, self.archive)
        stale = dict(archived, original=dict(archived["original"], anchor=wrong_symbol))
        report = self.batch([intact, stale], 1)
        self.assertTrue(report["partial"])
        self.assertEqual(report["results"][1]["before"]["support"], "mismatch")
        self.assertEqual(report["results"][1]["after"]["support"], "matched")
        # A commit present in the first repository is unavailable in the other.
        unavailable = self.premise(self.archive, "guard")
        report = self.batch([intact, unavailable], 1)
        self.assertTrue(report["partial"])
        self.assertEqual(report["results"][1]["after"]["address"], "incomplete")
        self.assertNotIn(self.commits["guard"], json.dumps(report))
        denied = self.batch([archived, intact], 1, owner="person:mara")
        self.assertEqual(denied["matched"], 0)
        self.assertFalse(denied["partial"])
        for row in denied["results"]:
            for side in ("before", "after"):
                self.assertEqual(row[side]["support"], "incomplete")
                self.assertNotIn("anchor", row[side])
                self.assertNotIn("lines", json.dumps(row[side]))
        # A longer configured repo ID can share the declared prefix.
        wrong = self.batch([dict(archived, repo=self.repo)], 1)["results"][0]
        self.assertEqual(wrong, denied["results"][0])

    def test_batch_invalid_manifest(self):
        item = self.premise(self.repo)
        original = item["original"]
        for bad in (dict(item, binary="other"), dict(item, command="sync"),
                    dict(item, original=dict(original, condition="")),
                    dict(item, original=dict(original, tool="note_append")),
                    dict(item, reviewed_candidate=f'code://{self.repo}@{self.commits["moved"]}'),
                    dict(item, reviewed_candidate=self.pin[:-1]),
                    dict(item, reviewed_candidate=self.pin.replace(self.repo, "other")),
                    dict(item, repo=None), self.premise(self.repo, "guard")):
            self.batch([item, bad], 2)
        for bad in ([], [item] * 17, [original], b" " * 65536 + json.dumps([item]).encode(),
                    json.dumps([item]).replace('"original":', '"original": {}, "original":').encode()):
            self.batch(bad, 2)
        for extra in (["--support"], ["--on", "2026-01-01"], ["--reviewed-candidate", self.pin]):
            self.batch([item], 2, extra=extra)

    def test_batch_limit_and_escaped_path(self):
        pin = self.entry("@scope/my%20%23file%25.py#%4C7", "probe", "L7", "    return 42")
        escaped = dict(repo=self.repo, original=dict(pin, condition="def L7():"),
                       reviewed_candidate=pin["anchor"])
        report = self.batch([escaped, self.premise(self.archive)] * 8, 0)
        self.assertEqual(report["matched"], 16)
        for result in report["results"][::2]:
            self.assertEqual(result["after"]["anchor"], pin["anchor"])
            self.assertEqual(result["after"]["quote"]["lines"], [2, 2])

    def test_batch_manifest_is_only_data(self):
        item = self.premise(self.repo)
        marker = Path(self.env["HOME"]) / "executed"
        command = f"touch {marker}"
        raw = json.dumps([item, dict(item, command=command)]).encode()
        argv = ["verify.py", "--root", str(self.root), "--as", "person:ines", "--reviewed-batch"]
        with patch.object(sys, "argv", argv), patch.object(sys, "stdout", io.StringIO()), \
                patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw))), \
                patch.object(subprocess, "run") as run:
            self.assertEqual(verify.main(), 2)
            run.assert_not_called()  # Even the valid first entry must wait for validation.
        literal = dict(item["original"], quote=f"$({command})")
        report = self.batch([dict(item, original=literal)], 1)
        self.assertEqual(report["results"][0]["after"]["quote"], dict(status="mismatch"))
        self.assertFalse(marker.exists())

    def test_reviewed_context_must_be_complete_at_the_same_pin(self):
        entry = dict(self.entry(), condition="def retry_delay(attempt):")
        command = [BINARY, "call", "--root", self.root, "--as", "person:ines"]
        exact = dict(anchor=self.pin, verbosity="detailed", max_lines=2000)
        full = dict(exact, anchor=self.entry("retry.py")["anchor"])
        with patch.dict(os.environ, self.env, clear=True):
            pin = verify.call(command, "read", exact)
            file = verify.call(command, "read", full)
        for context in (verify.Incomplete(), dict(file, truncated=True),
                        dict(file, loc=dict(file["loc"], commit=self.commits["shifted"])),
                        dict(file, text=file["text"].replace("return 30", "return 60")),
                        dict(file, outline=[dict(file["outline"][0], cut=True)])):
            with patch.object(verify, "call", side_effect=[pin, context]) as read:
                result = verify.compare_at(command, self.pin, entry)
            self.assertEqual(read.call_args_list, [((command, "read", exact), {}),
                                                   ((command, "read", full), {})])
            self.assertEqual(result["address"], "incomplete")
            self.assertNotIn("anchor", result)
            self.assertNotIn("lines", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
