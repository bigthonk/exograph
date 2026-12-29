"""Exercise the adapter through the portable tools in disposable, synthetic roots."""

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import collect
import explore
from test_explore import HERE, sample

BINARY = os.environ.get("EXOGRAPH", HERE.parents[1] / "rattle/rust/target/debug/exograph")
INCOMPLETE = {"coverage": "incomplete", "candidates": [], "prior": []}


class Vault:
    def __init__(self, root, projects):
        self.root = root
        self.env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root))
        (root / "exograph.toml").write_text(
            'schema = 2\norganisation = "city"\n[people.alex]\n[people.bob]\n'
            '[agents.scout]\nowner = "person:alex"\n[agents.reader]\nowner = "person:alex"\n',
            encoding="utf-8")
        self.directory = root / "vaults/org/exploration"
        self.directory.mkdir(parents=True)
        self.add("history", "scope", " ".join(projects))
        for project in projects:
            self.add(project, "project", project)

    def add(self, name, category, data, day="2026-03-20"):
        if isinstance(data, dict):
            data = json.dumps(data)
        line = f"[{category}] {data} #stated ({day})"
        path = self.directory / (name + ".md")
        if not path.exists():
            path.write_text(f"# {name}\n\n", encoding="utf-8")
        with path.open("a", encoding="utf-8") as f:
            f.write(f"- {line}\n")
        return f"org/exploration/{name}.md#^{hashlib.sha256(line.encode()).hexdigest()[:12]}"

    def repeat(self, name, ref):
        return self.add(name, "endorsed", f"repeats [[{ref.removeprefix('org/')}]]")

    def sync(self):
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"],
                       env=self.env, capture_output=True, timeout=30, check=True)

    def call(self, tool, args):
        if tool not in ("status", "search", "read", "links"):
            raise AssertionError(tool)
        run = subprocess.run([BINARY, "call", "--root", self.root, "--as",
                              "person:alex", tool, json.dumps(args)], check=True,
                             env=self.env, capture_output=True, timeout=10)
        return json.loads(run.stdout)

    def cli(self, projects, *extra, vault="org", actor="person:alex"):
        command = [sys.executable, "-I", "-B", str(HERE / "collect.py"),
                   "--binary", str(BINARY), "--root", str(self.root), "--as", actor,
                   "--vault", vault, "--minutes", "10", "--topic", "writes", "--topic", "search"]
        for project in projects:
            command.extend(["--project", project])
        run = subprocess.run([*command, *extra], env=self.env, capture_output=True, timeout=60)
        report = json.loads(run.stdout)
        if run.stderr or run.returncode != (0 if report["coverage"] == "complete" else 1):
            raise AssertionError(run)
        return report


class Permission(unittest.TestCase):
    def test_missing_binary_has_a_safe_diagnostic(self):
        with tempfile.TemporaryDirectory() as home:
            missing = str(Path(home) / "absent")
            run = subprocess.run([sys.executable, "-I", "-B", str(HERE / "collect.py"),
                                  "--binary", missing, "--root", home, "--as", "person:alex",
                                  "--vault", "org", "--project", "Solo", "--topic", "writes",
                                  "--minutes", "10"], env={"HOME": home}, capture_output=True,
                                 text=True, timeout=10)
            self.assertEqual(run.returncode, 1)
            self.assertEqual(json.loads(run.stdout), INCOMPLETE)
            self.assertIn("Exograph status failed", run.stderr)
            self.assertNotIn(home, run.stderr)

    def test_no_calls_before_scope_and_permission(self):
        def forbidden(*_):
            self.fail("called a tool")

        for vault, projects, allow in [
                ("org", ["A", "B"], False), ("org", ["A", "B"], "false"),
                ("org", [], True), ("*", ["A"], True), ("org", ["../private"], True),
                ("org", ["*"], True), ("org", list("ABCDEFGHI"), True)]:
            policy = dict(sample()["policy"], projects=projects)
            self.assertEqual(collect.collect(forbidden, vault, ["person:alex"], policy,
                                             allow_cross_project=allow), INCOMPLETE)


@unittest.skipUnless("EXOGRAPH" in os.environ or shutil.which(str(BINARY)),
                     "build the portable binary or set EXOGRAPH")
class Live(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = sample()
        self.projects = self.data["policy"]["projects"]
        self.vault = Vault(Path(tmp.name), self.projects)
        refs = {}
        for row in self.data["records"]:
            if "repeats" in row:
                row["repeats"] = refs[row["repeats"]]
                ref = self.vault.repeat("Atlas", row["repeats"])
            else:
                ref = self.vault.add(row["project"], "finding",
                                     "{seq} {trigger} {symptom}".format(**row))
            refs[row["ref"]] = ref
            row["ref"] = ref
        self.refs = refs
        self.data["readable_refs"] = list(refs.values())

    def run_live(self):
        self.vault.sync()
        return self.vault.cli(self.projects, "--allow-cross-project")

    def test_sample_rebuild_and_withdrawal_in_another_note(self):
        expected = explore.propose(self.data)
        self.assertEqual(self.run_live(), expected)
        self.assertEqual(self.refs["a1"], "org/exploration/Quill.md#^d01356a04e09")
        _, actual = collect._snapshot(self.vault.call, "org", ["person:alex"], self.data["policy"])
        self.assertCountEqual(actual["records"], self.data["records"])
        shutil.rmtree(self.vault.root / "index")
        self.assertEqual(self.run_live(), expected)
        # The correction need not mention the pattern, or be in a project file.
        self.vault.add("review", "supersedes",
                       f"Withdrawn [[Quill#^{self.refs['a1'].split('^')[1]}]]")
        self.assertEqual(self.run_live(), INCOMPLETE)

    def test_pending_closure_and_new_evidence(self):
        request = explore.propose(self.data)["candidates"][0]["request"]
        self.vault.add("history", "request", request)
        entry = {"request": request}
        self.data["history"].append(entry)
        self.assertEqual(self.run_live(), explore.propose(self.data))
        trial = self.vault.add("Atlas", "context", "One durable save")
        self.data["readable_context_refs"] = [trial]
        closed = {"closed_seq": 9, "result": {
            "version": 1, "request_id": request["id"], "attempt_id": "run1",
            "result_refs": [trial], "outcome": "refuted", "limitations": ["One writer"]}}
        self.vault.add("history", "closed", closed)
        entry.update(closed)
        self.assertEqual(self.run_live(), explore.propose(self.data))
        self.vault.repeat("Loft", self.refs["copy"])
        self.assertEqual(self.run_live(), explore.propose(self.data))
        fresh = self.vault.add("Quill", "finding", "10 retry_after_ack_loss duplicate_save")
        self.data["records"].append(dict(self.data["records"][0], ref=fresh, seq=10))
        self.data["readable_refs"].append(fresh)
        self.assertEqual(self.run_live(), explore.propose(self.data))
        self.vault.add("history", "closed", dict(closed, closed_seq=11))
        self.assertEqual(self.run_live(), INCOMPLETE)

    def test_scope_and_missing_history(self):
        self.vault.sync()
        self.assertEqual(self.vault.cli(self.projects), INCOMPLETE)
        self.assertEqual(self.vault.cli(["Quill", "Atlas"], "--allow-cross-project"), INCOMPLETE)
        self.assertEqual(self.vault.cli(self.projects, "--allow-cross-project",
                                        vault="person/bob"), INCOMPLETE)
        (self.vault.directory / "history.md").unlink()
        self.assertEqual(self.run_live(), INCOMPLETE)

    def test_delegated_access_and_private_vault(self):
        private = self.vault.root / "vaults/person/alex/exploration"
        private.parent.mkdir(parents=True)
        self.vault.directory.rename(private)
        self.vault.sync()
        report = self.vault.cli(self.projects, "--allow-cross-project", "--for", "person:alex",
                                "--for", "agent:scout", actor="agent:reader", vault="person/alex")
        expected = json.loads(json.dumps(self.data).replace("org/", "person/alex/"))
        self.assertEqual(report, explore.propose(expected))
        self.assertEqual(self.vault.cli(self.projects, "--allow-cross-project", actor="person:bob",
                                        vault="person/alex"), INCOMPLETE)

    def test_dispute_and_future_statement(self):
        self.vault.add("review", "contradiction",
                       f"Disputed [[Quill#^{self.refs['a1'].split('^')[1]}]]")
        self.assertEqual(self.run_live(), INCOMPLETE)
        (self.vault.directory / "review.md").unlink()
        self.assertEqual(self.run_live(), explore.propose(self.data))
        self.vault.add("Loft", "finding", "9 restart missing_save", day="9999-12-31")
        self.assertEqual(self.run_live(), INCOMPLETE)

    def test_incomplete_traversal_and_revision_conflicts(self):
        self.vault.sync()
        answers = []

        def record(tool, args):
            body = self.vault.call(tool, args)
            answers.append((tool, args, body))
            return body

        def propose(call):
            return collect.collect(call, "org", ["person:alex"], self.data["policy"],
                                   allow_cross_project=True)

        self.assertEqual(propose(record), explore.propose(self.data))
        self.assertEqual(len(answers), 26)
        self.assertEqual(answers[:13], answers[13:])
        for tool, target, break_reply in [
                ("status", None, lambda b: b["server"].update(chain=["person:bob"])),
                ("status", None, lambda b: b["vault"]["skipped"].update(unreadable=1)),
                ("search", "history", lambda b: b.update(partial=[{}])),
                ("search", "Atlas", lambda b: b.update(more=True, cursor="next")),
                ("search", "Atlas", lambda b: b.update(unindexed={"notes": True})),
                ("search", "Quill", lambda b: b["hits"].pop()),
                ("search", "Quill", lambda b: b["hits"][0]["loc"].update(checksum="other")),
                ("read", "history", lambda b: b.update(truncated=True)),
                ("read", "Quill", lambda b: b["lines"][1].update(cut=True)),
                ("read", "Quill", lambda b: b.update(text=b["text"] + "\n")),
                ("read", "Loft", lambda b: b.update(superseded=[{"line": 4}])),
                ("links", "Atlas", lambda b: b.update(more=True)),
                ("links", "history", lambda b: b.pop("edges")),
                ("links", "Atlas", lambda b: b["edges"].clear()),
                ("links", "Quill", lambda b: b["edges"][0]["to"].update(checksum="other")),
                ("links", "Quill", lambda b: b["edges"][0]["from"].update(vault="person:bob"))]:
            with self.subTest(tool=tool, target=target, change=break_reply):
                replies = copy.deepcopy(answers)
                for name, args, body in replies[13:]:
                    path = args.get("note", args.get("path"))
                    if tool == name and (target is None or path == f"exploration/{target}.md"):
                        break_reply(body)
                        break
                else:
                    self.fail("missing call")
                self.assertEqual(propose(lambda *_: replies.pop(0)[2]), INCOMPLETE)

        # Each pass is internally consistent, but a new revision changed only whitespace.
        with (self.vault.directory / "Quill.md").open("a", encoding="utf-8") as f:
            f.write("\n")
        self.vault.sync()
        self.assertEqual(propose(record), explore.propose(self.data))
        replies = answers[:13] + answers[-13:]
        self.assertEqual(propose(lambda *_: replies.pop(0)[2]), INCOMPLETE)

    def test_copy_outside_scope(self):
        other = self.vault.add("Other", "finding", "20 rename stale_hit")
        self.vault.repeat("Atlas", other)
        self.assertEqual(self.run_live(), INCOMPLETE)

    def test_one_project_and_an_unresolved_repeat(self):
        root = self.vault.root / "single"
        root.mkdir()
        vault = Vault(root, ["Solo"])
        vault.add("Solo", "finding", "1 rename stale_hit")
        vault.sync()
        self.assertEqual(vault.cli(["Solo"]),
                         {"coverage": "complete", "candidates": [], "prior": []})
        vault.repeat("Solo", "org/exploration/Solo.md#^000000000000")
        vault.sync()
        self.assertEqual(vault.cli(["Solo"]), INCOMPLETE)

    def test_continuity_lift(self):
        story = json.loads((HERE.parents[1] / "eval/continuity/timeline-v1.json").read_text())
        # Give each bulletin its own project. Only independent visits count.
        sources = [s for w in story["windows"] for s in w["sources"]
                   if "lift" in s["messages"][0].lower()]
        projects = [f"Paper{i}" for i in range(len(sources))]
        root = self.vault.root / "lift"
        root.mkdir()
        vault = Vault(root, projects)
        refs, records = {}, []
        for window in story["windows"]:
            for source in window["sources"]:
                if source not in sources:
                    continue
                name = projects[len(refs)]
                if "repeats" in source:
                    ref = vault.repeat(name, refs[source["repeats"]])
                    records.append(dict(ref=ref, repeats=refs[source["repeats"]]))
                else:
                    ref = vault.add(name, "finding", f"{len(refs)} rename stale_hit")
                    records.append(dict(ref=ref, project=name, seq=len(refs),
                                        trigger="rename", symptom="stale_hit"))
                refs[source["title"]] = ref
            vault.sync()
            report = vault.cli(projects, "--allow-cross-project")
            policy = dict(self.data["policy"], projects=projects)
            _, actual = collect._snapshot(vault.call, "org", ["person:alex"], policy)
            self.assertCountEqual(actual["records"], records)
            self.assertEqual(report, explore.propose(dict(complete=True, policy=policy,
                                                         records=records, history=[],
                                                         readable_refs=list(refs.values()))))
            self.assertEqual(report["coverage"], "complete")
            expected = story["expected"][window["cutoff"]]["lift"]
            self.assertEqual(len(refs), expected["reports"])
            if len(expected["origins"]) < 2:
                self.assertEqual(report["candidates"], [])
            else:
                self.assertEqual(report["candidates"][0]["request"]["evidence_refs"],
                                 sorted(refs[s.removesuffix(" m1")] for s in expected["origins"]))
