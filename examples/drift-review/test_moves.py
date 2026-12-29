"""Can Ines still see what changed when the cited file moves?"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import moves
import review
import sample

HERE = Path(__file__).resolve().parent
BINARY = review.BINARY
PIN = sample.REVISIONS["pinned"]["commit"]


class MoveTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        sample.isolate_git(home.name)
        self.root = sample.seed(BINARY, Path(home.name).resolve() / "root", "pinned")

    def git(self, *args, **kwargs):
        return subprocess.check_output(["git", "-C", self.root.mirror, *args], **kwargs)

    def change(self, *paths, edit=None, remove="retry.py", body=None):
        if body is None:
            body = self.git("show", "pinned:retry.py")
        if edit:
            body = body.replace(b"return 30\n", edit)
        commands = f"D {remove}\n".encode() if remove else b""
        for path in paths:
            commands += f"M 100644 inline {path}\ndata {len(body)}\n".encode() + body + b"\n"
        self.git("fast-import", "--quiet", "--done", input=(
            b"commit refs/heads/main\ncommitter Ines <ines@example.test> 1789990000 +0000\n"
            b"data 4\nmove\nfrom refs/heads/main^0\n" + commands + b"\ndone\n"))
        commit = self.git("rev-parse", "HEAD").decode().strip()
        self.root.index({"commit": commit})
        return commit

    def cli(self, *args, identity="person:ines"):
        return subprocess.check_output([
            sys.executable, HERE / "review.py", "--root", self.root.path,
            "--as", identity, "--binary", BINARY, *args], encoding="utf-8")

    def rows(self, *args):
        report = json.loads(self.cli("--json", *args))
        return [r for group in report["groups"].values() for r in group]

    def symbol(self):
        row, = self.rows("--find-moves", "--path", "retries.md")
        return row["moves"]

    def recheck(self, proposal, **kwargs):
        path = self.root.path.parent / "proposal.json"
        path.write_text(json.dumps(proposal), encoding="utf-8")
        result = json.loads(self.cli("--recheck", path, "--json", **kwargs))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), proposal)
        if result["status"] != "confirmed":
            self.assertNotIn("candidate", result)
        return result

    def check_support(self, proposal, manifest, *args, **kwargs):
        directory = self.root.path.parent
        move, check = directory / "move.json", directory / "check.json"
        move.write_text(json.dumps(proposal), encoding="utf-8")
        check.write_text(json.dumps(manifest), encoding="utf-8")
        return self.cli("--recheck", move, "--check-support", check, *args, **kwargs)

    def wait_check(self, proposal, candidate):
        repo = proposal["pinned"]["repo"]
        return [{"repo": repo, "reviewed_candidate": f'code://{repo}/{candidate}',
                 "original": {"anchor": proposal["anchor"], "symbol": "retry_delay",
                              "quote": "    return 30", "condition": "def retry_delay(attempt):"}}]

    def test_support_shift(self):
        self.root.move_to(sample.REVISIONS["shifted"])
        row, = [r for r in self.rows("--find-moves") if r["pin"]["drift"] == "changed"]
        proposal = row["moves"]["proposal"]
        manifest = self.wait_check(proposal, "retry.py#L12-L13@" + proposal["head"])
        report = json.loads(self.check_support(proposal, manifest, "--json"))
        self.assertEqual(report["status"], "confirmed")
        comparison = report["comparison"]
        self.assertTrue(comparison["ok"])
        for side, start in (("before", 6), ("after", 12)):
            self.assertEqual(comparison[side]["symbol"]["lines"], [start, start + 1])
            self.assertEqual(comparison[side]["condition"]["lines"], [start, start])
            self.assertEqual(comparison[side]["quote"]["lines"], [start + 1, start + 1])
        shutil.rmtree(self.root.path / "index")
        self.root.index({"commit": proposal["head"]})
        self.assertEqual(json.loads(self.check_support(proposal, manifest, "--json")), report)

    def test_support_changed_outer_guard(self):
        quote = "    def run():\n        return 1"
        original = self.change("before.py", body=f"if ready:\n{quote}\n".encode())
        repo = "example.test/juniper/webhooks"
        pin = f"code://{repo}/before.py#run@{original}"
        self.root.call("mara", "note_append", vault="org", note="guard.md", title="Guard",
                       observations=[dict(category="decision", provenance="stated",
                                          text=f"Only run when ready {pin}")])
        note = self.root.path / "vaults/org/guard.md"
        saved = note.read_bytes()
        head = self.change("after.py", remove="before.py", body=f"if busy:\n{quote}\n".encode())
        row, = self.rows("--find-moves", "--path", "guard.md")
        proposal = row["moves"]["proposal"]
        manifest = [{"repo": repo, "reviewed_candidate": f"code://{repo}/after.py#run@{head}",
                     "original": dict(anchor=pin, symbol="run", quote=quote, condition="if ready:")}]
        report = json.loads(self.check_support(proposal, manifest, "--json"))
        self.assertEqual(report["status"], "confirmed")
        comparison = report["comparison"]
        self.assertFalse(comparison["ok"])
        self.assertEqual(comparison["before"]["support"], "matched")
        after = comparison["after"]
        self.assertEqual(after["address"], "verified")
        self.assertEqual(after["support"], "mismatch")
        self.assertEqual(after["condition"], {"status": "mismatch"})
        for key in ("symbol", "quote"):
            self.assertEqual(after[key], dict(status="matched", lines=[2, 3]))
        output = self.check_support(proposal, manifest)
        for text in ("before", "after", "address verified", "symbol matched", "quote matched",
                     "condition mismatch", "support mismatch"):
            self.assertIn(text, output)
        self.assertEqual(note.read_bytes(), saved)

    def test_support_requires_the_selected_move(self):
        head = self.change("client.py")
        proposal = self.symbol()["proposal"]
        manifest = self.wait_check(proposal, "client.py#retry_delay@" + head)
        report = json.loads(self.check_support(proposal, manifest, "--json"))
        self.assertTrue(report["comparison"]["ok"])
        wrong_pin = self.wait_check(proposal, "client.py#retry_delay@" + head)
        wrong_pin[0]["original"]["anchor"] = manifest[0]["reviewed_candidate"]
        self.assertEqual(json.loads(self.check_support(proposal, wrong_pin, "--json"))["status"],
                         "review")
        for other in ("client.py#deliver@", "client.py#L6-L7@", "client.py@"):
            wrong = self.wait_check(proposal, other + head)
            result = json.loads(self.check_support(proposal, wrong, "--json"))
            self.assertEqual(result["status"], "review")
            self.assertNotIn("comparison", result)
            self.assertNotIn("candidate", result)
        # An unchanged file at a newer head is eligible for a fresh selection only.
        advanced = self.change(remove=None)
        self.assertEqual(self.recheck(proposal)["status"], "confirmed")
        result = json.loads(self.check_support(proposal, manifest, "--json"))
        self.assertEqual(result["status"], "review")
        self.assertNotIn("comparison", result)
        selected = self.wait_check(proposal, "client.py#retry_delay@" + advanced)
        report = json.loads(self.check_support(proposal, selected, "--json"))
        self.assertTrue(report["comparison"]["ok"])
        copied = self.change("copy.py", remove=None)
        selected = self.wait_check(proposal, "client.py#retry_delay@" + copied)
        result = json.loads(self.check_support(proposal, selected, "--json"))
        self.assertIn("multiple", result["reason"])
        self.assertNotIn("comparison", result)
        self.assertNotIn("candidate", result)

    def test_support_incomplete_context(self):
        # The old symbol fits, but its containing file exceeds the verifier's budget.
        body = self.git("show", "pinned:retry.py") + b"# filler\n" * moves.MAX_LINES
        first = self.change("long.py", body=body)
        anchor = f"code://example.test/juniper/webhooks/long.py#retry_delay@{first}"
        self.root.call("mara", "note_append", vault="org", note="long.md", title="Long",
                       observations=[dict(category="decision", provenance="stated",
                                          text=f"Keep this delay {anchor}")])
        head = self.change("short.py", remove="long.py")
        row, = self.rows("--find-moves", "--path", "long.md")
        proposal = row["moves"]["proposal"]
        manifest = self.wait_check(proposal, "short.py#retry_delay@" + head)
        report = json.loads(self.check_support(proposal, manifest, "--json"))
        self.assertEqual(report["status"], "confirmed")
        self.assertFalse(report["comparison"]["ok"])
        before = report["comparison"]["before"]
        self.assertEqual(before["support"], "incomplete")
        self.assertNotIn("anchor", before)
        self.assertEqual(report["comparison"]["after"]["support"], "matched")

    def test_support_one_explicit_predicate(self):
        head = self.change("a #1%.py")
        proposal = self.symbol()["proposal"]
        manifest = self.wait_check(proposal, "a%20%231%25.py#retry_delay@" + head)
        report = json.loads(self.check_support(proposal, manifest, "--json"))
        self.assertTrue(report["comparison"]["ok"])
        move = self.root.path.parent / "move.json"
        check = self.root.path.parent / "check.json"
        missing = dict(manifest[0]["original"])
        del missing["condition"]
        no_repo = dict(manifest[0])
        del no_repo["repo"]
        for flags, data in [
            ([], manifest),
            (["--find-moves"], manifest),
            (["--recheck", move], manifest * 2),
            (["--recheck", move], [no_repo]),
            (["--recheck", move], [dict(manifest[0], original=missing)]),
            (["--recheck", move], ["x" * 65536]),
        ]:
            check.write_text(json.dumps(data), encoding="utf-8")
            result = subprocess.run([sys.executable, HERE / "review.py", "--root", self.root.path,
                                     "--as", "person:ines", "--binary", BINARY, *flags,
                                     "--check-support", check], capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(result.stdout)

    def test_support_missing_verifier_result(self):
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")
        for stdout in (b"", b'{"ok": false}', b'{"results": null}'):
            broken = subprocess.CompletedProcess([], 1, stdout=stdout)
            with patch.object(subprocess, "run", return_value=broken):
                self.assertIsNone(review.run_verifier(args, b"[]"))

    def test_support_sync_during_verification(self):
        head = self.change("client.py")
        proposal = self.symbol()["proposal"]
        path = self.root.path.parent / "check.json"
        path.write_text(json.dumps(self.wait_check(proposal, "client.py#retry_delay@" + head)))
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines",
                                  check_support=path)

        def invoke(tool, **params):
            return review.call(args, tool, **params)

        confirmed = moves.recheck(invoke, proposal)
        run = subprocess.run

        def advance(command, **kwargs):
            result = run(command, **kwargs)
            if "--reviewed-batch" in command:
                self.change(remove=None)
            return result

        with patch.object(subprocess, "run", advance):
            result = review.compare_move(args, invoke, proposal, confirmed)
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("comparison", result)
        self.assertNotIn("candidate", result)

    def test_recheck_copy_after_rename(self):
        head = self.change("client.py")
        row, = self.rows("--find-moves", "--path", "retries.md")
        proposal = row["moves"]["proposal"]
        self.assertEqual(proposal["anchor"], row["pin"]["anchor"])
        self.assertEqual(proposal["pinned"], row["pinned"]["loc"])
        self.assertEqual(proposal["head"], head)
        self.assertEqual(proposal["candidate"], row["moves"]["candidates"][0]["loc"])
        self.assertEqual(self.recheck(proposal)["status"], "confirmed")
        self.change("copy.py", remove=None)
        result = self.recheck(proposal)
        self.assertEqual(result["status"], "review")
        self.assertIn("multiple", result["reason"])
        self.assertNotIn("proposal", self.symbol())
        self.change(remove="client.py")
        self.assertEqual(self.symbol()["status"], "candidate")
        self.assertEqual(self.recheck(proposal)["reason"], "different candidate location")
        self.change(remove="copy.py")
        result = self.recheck(proposal)
        self.assertEqual(result["status"], "review")
        self.assertIn("no match", result["reason"])

    def test_recheck_control_and_edit(self):
        vault = self.root.path / "vaults"
        originals = {p: p.read_bytes() for p in vault.rglob("*") if p.is_file()}
        head = self.change("client.py")
        proposal = self.symbol()["proposal"]
        # A commit without changes leaves the same unique candidate.
        new_head = self.change(remove=None)
        self.assertNotEqual(new_head, head)
        result = self.recheck(proposal)
        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(result["candidate"], dict(proposal["candidate"], commit=new_head))
        self.assertEqual(result["observed_head"], head)
        self.change("client.py", edit=b"return 60\n", remove=None)
        result = self.recheck(proposal)
        self.assertEqual(result["status"], "review")
        self.assertIn("edit", result["reason"])
        self.assertNotIn("proposal", self.symbol())
        self.assertEqual({p: p.read_bytes() for p in vault.rglob("*") if p.is_file()}, originals)

    def test_recheck_shifted_lines(self):
        self.root.move_to(sample.REVISIONS["shifted"])
        row, = [r for r in self.rows("--find-moves") if r["pin"]["drift"] == "changed"]
        proposal = row["moves"]["proposal"]
        self.assertEqual(proposal["pinned"]["lines"], [6, 7])
        self.assertEqual(proposal["candidate"]["lines"], [12, 13])
        head = self.change(remove=None)
        result = self.recheck(proposal)
        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(result["candidate"], dict(proposal["candidate"], commit=head))
        self.change("copy.py", remove=None)
        result = self.recheck(proposal)
        self.assertEqual(result["status"], "review")
        self.assertIn("multiple", result["reason"])
        shifted = self.git("show", "shifted:retry.py")
        self.change("retry.py", remove="copy.py", body=b"# New header\n" + shifted)
        result = self.recheck(proposal)
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["reason"], "different candidate location")

    def test_recheck_observed_copy_and_revert(self):
        self.change("client.py")
        proposal = self.symbol()["proposal"]
        copied = self.change("copy.py", remove=None)
        self.change(remove="copy.py")
        self.assertEqual(self.recheck(proposal)["status"], "confirmed")
        # A claim that the proposal came from the ambiguous commit must fail.
        altered = dict(proposal, head=copied, candidate=dict(proposal["candidate"], commit=copied))
        result = self.recheck(altered)
        self.assertEqual(result["status"], "review")
        self.assertIn("observed head", result["reason"])
        self.change("retry.py", remove="client.py")
        result = self.recheck(proposal)
        self.assertEqual(result["status"], "review")
        self.assertIn("no longer drifts", result["reason"])

    def test_recheck_cli(self):
        head = self.change("client.py")
        proposal = self.symbol()["proposal"]
        path = self.root.path.parent / "move.json"
        path.write_text(json.dumps(proposal), encoding="utf-8")
        output = self.cli("--recheck", path)
        self.assertIn("confirmed", output)
        self.assertIn("client.py@" + head, output)
        del proposal["candidate"]["path"]
        path.write_text(json.dumps(proposal), encoding="utf-8")
        for args, reason in [(("",), "cannot be empty"), ((path,), "incomplete or inconsistent"),
                             ((path, "--allow-skip"), "scope"), ((path, "--limit", "1"), "scope")]:
            result = subprocess.run([sys.executable, HERE / "review.py", "--root", self.root.path,
                                     "--as", "person:ines", "--binary", BINARY, "--recheck", *args],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn(reason, result.stderr)
            self.assertFalse(result.stdout)

    def test_recheck_invalid_spans(self):
        self.change("client.py")
        proposal = self.symbol()["proposal"]
        for key, lines in [("decision", [13]), ("pinned", [True, 7]), ("candidate", [7, 6]),
                           ("candidate", "13"), ("candidate", None)]:
            loc = dict(proposal[key], lines=lines)
            if lines is None:
                del loc["lines"]
            with self.subTest(key=key, lines=lines), self.assertRaises(ValueError):
                moves.recheck(self.fail, {**proposal, key: loc})
        candidate = proposal["candidate"].copy()
        del candidate["symbol"]
        with self.assertRaises(ValueError):
            moves.recheck(self.fail, dict(proposal, candidate=candidate))

    def test_recheck_missing_branch(self):
        self.change("client.py")
        proposal = self.symbol()["proposal"]
        self.git("update-ref", "-d", "refs/heads/main")
        sync = subprocess.check_output([BINARY, "sync", "--root", self.root.path, "--no-fetch"])
        self.assertEqual(json.loads(sync)["repos"][0]["missing_refs"], ["HEAD"])
        self.assertEqual(self.recheck(proposal)["status"], "unavailable")

        # A second tracked branch at the very same commit cannot stand in for main.
        self.git("update-ref", "refs/heads/other", proposal["head"])
        config = self.root.path / "exograph.toml"
        config.write_text(config.read_text().replace('["HEAD"]', '["other"]'))
        self.root.index({"commit": proposal["head"]})
        self.assertEqual(self.symbol()["status"], "candidate")
        self.assertEqual(self.recheck(proposal)["status"], "unavailable")

    def test_recheck_access_and_identity(self):
        self.change("client.py")
        proposal = self.symbol()["proposal"]
        for key in ("candidate", "pinned"):
            other = dict(proposal[key], repo="example.test/juniper/other")
            result = self.recheck({**proposal, key: other})
            self.assertEqual(result["status"], "unavailable")
        private = self.root.path / "vaults/person/mara"
        private.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.root.path / "vaults/org/retries.md", private / "private.md")
        report = json.loads(self.cli("--find-moves", "--json", "--path", "private.md",
                                     identity="person:mara"))
        row, = report["groups"]["missing"]
        private_move = row["moves"]["proposal"]
        self.assertEqual(self.recheck(private_move, identity="person:mara")["status"], "confirmed")
        denied = self.recheck(private_move)
        self.assertEqual(denied, {"status": "unavailable", "reason": "decision unavailable"})
        manifest = self.wait_check(private_move, "client.py#retry_delay@" + proposal["head"])
        self.assertEqual(json.loads(self.check_support(private_move, manifest, "--json")), denied)

        note = self.root.path / "vaults/org/retries.md"
        note.write_text(note.read_text(encoding="utf-8") + "\nNew paragraph.\n", encoding="utf-8")
        self.assertEqual(self.recheck(proposal)["status"], "unavailable")

    def test_recheck_rewritten_history(self):
        self.change("client.py")
        proposal = self.symbol()["proposal"]
        self.root.move_to(sample.REVISIONS["pinned"])
        self.change(remove=None)
        self.change("client.py")
        self.assertEqual(self.symbol()["status"], "candidate")
        self.assertEqual(self.recheck(proposal)["status"], "unavailable")

    def test_recheck_during_sync(self):
        self.change("client.py")
        proposal = self.symbol()["proposal"]
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")

        def advance(tool, **params):
            result = review.call(args, tool, **params)
            if tool == "read" and params.get("path") == "client.py":
                self.change("copy.py", remove=None)
            return result

        self.assertEqual(moves.recheck(advance, proposal)["status"], "unavailable")

    def test_recheck_incomplete_reads(self):
        self.change("client.py")
        proposal = self.symbol()["proposal"]
        self.change(remove=None)
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")
        for missing in ("history", "status", "note", "anchor", "observed", "current"):
            def partial(tool, **params):
                if tool == "read":
                    if "note" in params:
                        part = "note"
                    elif "anchor" in params:
                        part = "anchor"
                    else:
                        part = "observed" if params["as_of"] == proposal["head"] else "current"
                else:
                    part = tool
                if part == missing:
                    return {"error": {"code": "not_found"}}
                return review.call(args, tool, **params)

            with self.subTest(missing=missing):
                self.assertEqual(moves.recheck(partial, proposal)["status"], "unavailable")

    def test_recheck_incomplete_evidence(self):
        self.change("client.py")
        proposal = self.symbol()["proposal"]
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")
        for missing in ("anchors", "category", "loc", "cut line", "cut anchor", "cut pin"):
            def partial(tool, **params):
                result = review.call(args, tool, **params)
                if tool == "read" and "note" in params:
                    line = result["lines"][0]
                    if missing == "cut line":
                        line.update(anchors=[], cut=True)
                    elif missing == "cut anchor":
                        line["anchors"][0]["cut"] = True
                    elif missing != "cut pin":
                        del line[missing]
                if tool == "read" and "anchor" in params and missing == "cut pin":
                    result["cited_by"] = [{"cut": True}]
                return result

            with self.subTest(missing=missing):
                result = moves.recheck(partial, proposal)
                self.assertEqual(result["status"], "unavailable")
                self.assertNotIn("candidate", result)
                if missing.startswith("cut"):
                    self.assertIn("incomplete", result["reason"])

    def test_rename(self):
        head = self.change("new name.py")
        vault = self.root.path / "vaults"

        def snapshot():
            return {p: p.read_bytes() for p in vault.rglob("*") if p.is_file()}

        originals = snapshot()
        baseline = self.rows()
        rows = self.rows("--find-moves")
        self.assertEqual(len(baseline), 5)
        for row in rows:
            result = row.pop("moves")
            if row["pin"]["drift"] == "unresolved":
                self.assertEqual(result["status"], "unavailable")
                self.assertFalse(result["candidates"])
                continue
            self.assertEqual(result["status"], "candidate")
            candidate, = result["candidates"]
            self.assertEqual(candidate["loc"], dict(row["pinned"]["loc"],
                                                    path="new name.py", commit=head))
            self.assertEqual(candidate["diff"], [])
            self.assertIn("identical", candidate["reason"])
        self.assertEqual(rows, baseline)
        self.assertEqual(snapshot(), originals)
        output = self.cli("--find-moves")
        for fragment in (PIN, head, "new name.py", "identical", "candidate"):
            self.assertIn(fragment, output)
        report = self.rows("--find-moves")
        shutil.rmtree(self.root.path / "index")
        self.root.index({"commit": head})
        self.assertEqual(self.rows("--find-moves"), report)

    def test_moved_after_edits(self):
        self.root.move_to(sample.REVISIONS["moved"])
        rows = self.rows("--find-moves")
        self.assertCountEqual([r["moves"]["status"] for r in rows],
                              ["candidate", "no_match", "no_match", "unavailable", "unavailable"])
        match, = [r for r in rows if r["moves"]["candidates"]]
        self.assertIn("#L1@", match["pin"]["anchor"])
        self.assertEqual(match["moves"]["candidates"][0]["loc"]["path"], "delivery.py")

    def test_shifted_lines(self):
        self.root.move_to(sample.REVISIONS["shifted"])
        row, = [r for r in self.rows("--find-moves", "--path", "delivery.md")
                if r["pin"]["drift"] == "changed"]
        self.assertEqual(row["pinned"]["loc"]["lines"], [6, 7])
        self.assertEqual(row["moves"]["status"], "candidate")
        candidate, = row["moves"]["candidates"]
        self.assertEqual(candidate["loc"]["lines"], [12, 13])
        self.assertEqual(candidate["diff"], [])

    def test_file_anchor_and_access(self):
        anchor = f"code://example.test/juniper/webhooks/retry.py@{PIN}"
        for vault in ("org", "person/mara"):
            self.root.call("mara", "note_append", vault=vault, note="file.md",
                           title="File", observations=[{
                               "category": "decision", "provenance": "stated",
                               "text": f"Keep {vault} on {anchor}",
                           }])
        self.change("client\x1b.py")
        row, = self.rows("--find-moves", "--path", "file.md")
        self.assertEqual(row["decision"]["vault"], "org")
        candidate, = row["moves"]["candidates"]
        self.assertEqual(candidate["reason"], "identical file")
        self.assertEqual(self.recheck(row["moves"]["proposal"])["status"], "confirmed")
        self.assertEqual(candidate["loc"]["path"], "client\x1b.py")
        output = self.cli("--find-moves", "--path", "file.md")
        self.assertIn(r"client\x1b.py", output)
        self.assertNotIn("\x1b", output)
        self.assertNotIn("person/mara", output)

    def test_two_copies(self):
        self.change("b.py", "a.py")
        result = self.symbol()
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual([c["loc"]["path"] for c in result["candidates"]], ["a.py", "b.py"])

    def test_edited(self):
        self.change("client.py", edit=b"return 60\n")
        result = self.symbol()
        self.assertEqual(result["status"], "uncertain")
        candidate, = result["candidates"]
        self.assertIn("symbol", candidate["reason"])
        self.assertIn("-    return 30", candidate["diff"])
        self.assertIn("+    return 60", candidate["diff"])

    def test_deleted(self):
        self.change()
        result = self.symbol()
        self.assertEqual(result["status"], "no_match")
        self.assertFalse(result["candidates"])

    def test_limits(self):
        self.change(*(f"copy{i}.py" for i in range(moves.MAX_CANDIDATES + 1)))
        result = self.symbol()
        self.assertEqual(result["status"], "uncertain")
        self.assertIn("omitted", result["reason"])
        self.assertEqual(len(result["candidates"]), moves.MAX_CANDIDATES)
        diff, shortened = moves.difference("before\n", ("x" * 500 + "\n") * 80)
        self.assertTrue(shortened)
        self.assertEqual(len(diff), moves.MAX_DIFF_LINES)
        self.assertEqual(max(map(len, diff)), moves.MAX_WIDTH)

    def test_ineligible_pins_and_file_limit(self):
        self.change(*(f"copy{i}.py" for i in range(moves.MAX_FILES + 1)))
        row, = self.rows("--path", "retries.md")
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")
        find = moves.finder(lambda tool, **params: review.call(args, tool, **params))
        old = row["pinned"]
        commit = {key: old["loc"][key] for key in ("repo", "commit")}
        for pin, reason in [(old, "changed file limit exceeded"),
                            (dict(old, loc=commit), "whole commit"),
                            (dict(old, text=" \t\n"), "empty or whitespace-only pin")]:
            with self.subTest(reason=reason):
                result = find(dict(row, pinned=pin))
                self.assertEqual(result, moves.unavailable(reason))

    def test_only_symbols_need_the_outline(self):
        self.change("client.py")
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")

        def capped(tool, **params):
            result = review.call(args, tool, **params)
            if tool == "read" and params.get("verbosity") == "detailed":
                result["cut"] = True
            return result

        find = moves.finder(capped)
        for row in self.rows():
            if row["pin"]["drift"] == "gone":
                expected = "unavailable" if "symbol" in row["pinned"]["loc"] else "candidate"
                self.assertEqual(find(row)["status"], expected)

    def test_missing_newline(self):
        before = "x" * (moves.MAX_WIDTH - 1)
        diff, shortened = moves.difference(before, "y")
        marker = r"\ No newline at end of file"
        self.assertEqual(diff[-4:], ["-" + before, marker, "+y", marker])
        self.assertFalse(shortened)
        with patch.object(moves, "MAX_DIFF_LINES", len(diff) - 1):
            self.assertEqual(moves.difference(before, "y"), (diff[:-1], True))

    def test_incomplete_history_and_reads(self):
        self.change("client.py")
        row, = self.rows("--path", "retries.md")
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")
        # A truncated symbol excerpt loses its name. Re-read the anchor before matching.
        shortened = review.call(args, "read", anchor=row["pin"]["anchor"], max_lines=1)
        self.assertTrue(shortened["truncated"])
        find = moves.finder(lambda tool, **params: review.call(args, tool, **params))
        self.assertEqual(find(dict(row, pinned=shortened)), find(row))
        for tool, override in [("history", {"more": True}), ("history", {"cut": True}),
                               ("history", {"commits": []}), ("read", {"truncated": True}),
                               ("read", {"error": {"code": "not_found"}})]:
            def incomplete(name, **params):
                result = review.call(args, name, **params)
                if name == tool:
                    result.update(override)
                return result

            with self.subTest(tool=tool, override=override):
                result = moves.finder(incomplete)(row)
                self.assertEqual(result["status"], "unavailable")
                self.assertFalse(result["candidates"])

    def test_shallow(self):
        head = self.change("client.py")
        mirror = self.root.mirror
        source = mirror.rename(self.root.path.parent / "source.git")
        subprocess.run(["git", "clone", "-q", "--bare", "--no-local", "--no-tags",
                        "--depth=1", source, mirror], check=True)
        shutil.rmtree(self.root.path / "index")
        self.root.index({"commit": head})
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), b"1\n")
        result = self.symbol()
        self.assertEqual(result["status"], "unavailable")
        self.assertFalse(result["candidates"])

    def test_missing_details_are_not_a_negative_result(self):
        self.change("client.py")
        row, = self.rows("--path", "retries.md")
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")
        for missing in ("commits", "files", "outline"):
            def omit(tool, **params):
                result = review.call(args, tool, **params)
                if missing == "files" and tool == "history":
                    del result["commits"][0]["files"]
                else:
                    result.pop(missing, None)
                return result

            with self.subTest(missing=missing):
                result = moves.finder(omit)(row)
                self.assertEqual(result["status"], "unavailable")
                self.assertFalse(result["candidates"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=BINARY)
    BINARY = parser.parse_args().binary.resolve()
    unittest.main(argv=[sys.argv[0]], verbosity=2)
