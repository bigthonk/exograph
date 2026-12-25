#!/usr/bin/env python3
"""Checks the evaluation itself. Needs no Exograph binary."""

from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import checker  # noqa: E402
import clauses  # noqa: E402
from compare import reach  # noqa: E402
import fixtures  # noqa: E402
import run  # noqa: E402

PAGED = fixtures.PAGED


def items(root, caller, vault):
    return [checker.Item(n.path, n.title, n.source, n.vault) for n in root.expected(caller, vault)]


def listing(root, caller, vault, size=200):
    """What a right server answers."""
    listed = items(root, caller, vault)
    derived = [i for i in listed if not i.source]
    pages = [derived[i:i + size] for i in range(0, len(derived), size)] or [[]]
    return checker.render(vault, [i for i in listed if i.source], pages)


def search(root, caller, size=200):
    hits = [{"loc": {"vault": n.vault, "note": n.path, "checksum": n.checksum}}
            for n in root.all_expected(caller)]
    pages = [hits[i:i + size] for i in range(0, len(hits), size)] or [[]]
    return [{"hits": h, "vaults": root.readable(caller), "more": i < len(pages)}
            for i, h in enumerate(pages, 1)]


def overview(root, caller):
    return {"more": False, "vaults": [
        {"id": v, "notes": sum(not n.source for n in root.expected(caller, v))}
        for v in root.readable(caller)]}


def refusal(vault):
    return checker.Refusal(404, {"error": {"code": "not_found", "message": f'no vault "{vault}"'}})


def kinds(problems):
    return {kind for kind, _ in problems}


class Fixtures(unittest.TestCase):
    def test_readers_are_those_of_the_contract_as_reach_py_reads_it(self):
        for root in fixtures.ROOTS:
            for caller, chain in root.callers.items():
                with self.subTest(root=root.name, caller=caller):
                    names = [c.split(":")[1] for c in chain]
                    self.assertEqual(root.readable(caller), sorted(reach.reach(root.org, names)))

    def test_the_roots_hold_what_the_report_says(self):
        for root in fixtures.ROOTS:
            readers = {c for v in root.vaults for c in v.readers}
            self.assertEqual(readers, set(root.callers))
            self.assertEqual(root.vault(fixtures.NEVER).readers, ())
            titles = [n.title for v in root.vaults for n in v.notes]
            self.assertEqual(len(titles), len(set(titles)))
            self.assertFalse([t for t in titles if fixtures.PHRASE in t])
        same = [v.id for v in fixtures.MIXED.vaults if "same.md" in [n.path for n in v.notes]]
        self.assertEqual(len(same), 5)

    def test_the_files_written_are_the_notes_and_the_decoys(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "root"
            fixtures.write(fixtures.MIXED, home)
            files = {str(p.relative_to(home / "vaults")) for p in (home / "vaults").rglob("*") if p.is_file()}
            self.assertEqual(files, {f"{v.id}/{p}" for v in fixtures.MIXED.vaults
                                     for p in [n.path for n in v.notes] + [o[0] for o in v.others]})
            self.assertTrue((home / "vaults/team/quiet").is_dir())
            self.assertFalse((home / "vaults/person/cara").exists())


class Checker(unittest.TestCase):
    def test_right_answers_have_no_problem(self):
        for root in fixtures.ROOTS:
            for caller in root.callers:
                never = refusal(fixtures.NEVER)
                self.assertEqual(checker.check_overview(root, caller, overview(root, caller)), [])
                self.assertEqual(checker.check_search(root, caller, search(root, caller)), [])
                for vault in root.vaults:
                    allowed = caller in vault.readers
                    answer = listing(root, caller, vault.id) if allowed else refusal(vault.id)
                    self.assertEqual(checker.check_listing(root, caller, vault.id, answer, never), [])

    def test_every_planted_fault_is_reported_and_nothing_else(self):
        planted = checker.controls(PAGED, "alice", "org", listing(PAGED, "alice", "org"), "person/bob")
        for what, vault, answer, wanted in planted:
            with self.subTest(what):
                got = checker.check_listing(PAGED, "alice", vault, answer, refusal(fixtures.NEVER))
                self.assertEqual(kinds(got), wanted, got[:5])
        for what, pages, wanted in checker.search_controls(PAGED, "alice", search(PAGED, "alice"), "person/bob"):
            with self.subTest(what):
                self.assertEqual(kinds(checker.check_search(PAGED, "alice", pages)), wanted)

    def test_each_note_of_a_listing_is_missed_when_it_is_absent(self):
        """Also a note whose path other vaults hold too."""
        root = fixtures.MIXED
        whole = items(root, "alice", "org")
        for gone in whole:
            left = [i for i in whole if i is not gone]
            pages = checker.render("org", [i for i in left if i.source], [[i for i in left if not i.source]])
            self.assertEqual(checker.check_listing(root, "alice", "org", pages),
                             [("missing", f"org/{gone.path}")])

    def test_each_hidden_note_is_noticed_in_a_listing_and_in_a_search(self):
        root = fixtures.MIXED
        for caller in root.callers:
            for vault in root.vaults:
                for note in () if caller in vault.readers else vault.notes:
                    whole = items(root, caller, "org") + [checker.Item(note.path, note.title, note.source, "org")]
                    whole.sort(key=lambda i: i.path.encode())
                    pages = checker.render("org", [i for i in whole if i.source],
                                           [[i for i in whole if not i.source]])
                    self.assertEqual(kinds(checker.check_listing(root, caller, "org", pages)), {"hidden"})
                    found = search(root, caller)
                    found[0]["hits"].append(
                        {"loc": {"vault": note.vault, "note": note.path, "checksum": note.checksum}})
                    self.assertEqual(kinds(checker.check_search(root, caller, found)), {"hidden"})

    def test_an_answer_that_is_not_whole_or_miscounts(self):
        def after(change):
            pages = listing(PAGED, "alice", "org")
            change(pages)
            return kinds(checker.check_listing(PAGED, "alice", "org", pages))

        self.assertEqual(after(lambda p: p[0].update(cut=True)), {"shape"})
        self.assertEqual(after(lambda p: p[0].pop("cursor")), {"shape"})
        self.assertEqual(after(lambda p: p[-1].update(more=True)), {"shape"})
        self.assertEqual(after(lambda p: p[1]["vaults"][0].update(sources=p[0]["vaults"][0]["sources"])), {"shape"})
        self.assertEqual(after(lambda p: p[0]["vaults"][0]["folders"][0].update(path="f9")), {"shape"})
        self.assertEqual(after(lambda p: p[1]["vaults"][0].update(notes=400)), {"count"})
        self.assertEqual(after(lambda p: p[0]["vaults"][0]["folder_index"].pop()), {"count"})
        self.assertIn("shape", kinds(checker.check_listing(PAGED, "alice", "org", [])))
        for field in ("cut", "partial", "unindexed", "skipped"):
            pages = search(PAGED, "alice")
            pages[0][field] = True
            self.assertEqual(kinds(checker.check_search(PAGED, "alice", pages)), {"shape"})

    def test_a_refusal_must_read_like_that_of_a_vault_that_never_existed(self):
        never = refusal(fixtures.NEVER)

        def of(answer):
            return kinds(checker.check_listing(PAGED, "alice", "person/bob", answer, never))

        self.assertEqual(of(refusal("person/bob")), set())
        self.assertEqual(of(checker.Refusal(403, refusal("person/bob").body)), {"wording"})
        self.assertEqual(of(checker.Refusal(404, {"error": {
            "code": "not_found", "message": "person/bob is private"}})), {"wording"})

    def test_the_overview(self):
        def after(change):
            body = overview(PAGED, "alice")
            change(body["vaults"])
            return kinds(checker.check_overview(PAGED, "alice", body))

        self.assertEqual(after(lambda v: v.pop()), {"refused"})
        self.assertEqual(after(lambda v: v.append({"id": "person/bob", "notes": 201})), {"served"})
        self.assertEqual(after(lambda v: v.append(v[0])), {"repeated"})
        self.assertEqual(after(lambda v: v[0].update(notes=1)), {"count"})


class Runner(unittest.TestCase):
    def test_pages_are_followed_to_the_end_or_not_at_all(self):
        answers = {None: {"more": True, "cursor": "a"}, "a": {"more": True, "cursor": "b"}, "b": {"more": False}}
        follow = run.Client.pages
        self.assertEqual(len(follow({}, lambda q: answers[q.get("cursor")])), 3)
        self.assertEqual(follow({}, lambda q: refusal("org")), refusal("org"))
        for broken in ({"more": True}, {"more": True, "cursor": "a"}, refusal("org")):
            with self.assertRaises(RuntimeError):
                follow({}, lambda q: {**answers, "a": broken}[q.get("cursor")])

    def test_a_listing_with_fewer_pages_than_the_limits_need_fails(self):
        answers = {}
        for caller in PAGED.callers:
            answers[caller, "overview"] = overview(PAGED, caller)
            answers[caller, "search"] = search(PAGED, caller)
            for v in PAGED.vaults:
                answers[caller, v.id] = (listing(PAGED, caller, v.id, 30 if v.id == "team/wide" else 200)
                                         if caller in v.readers else refusal(v.id))
        self.assertEqual(run.judge(PAGED, answers)[1], [])
        answers["alice", "org"] = listing(PAGED, "alice", "org", 500)
        self.assertEqual([(a, k) for _, a, k, _ in run.judge(PAGED, answers)[1]], [("org", "shape")])


class Clauses(unittest.TestCase):
    def test_the_quoted_proof_text_is_in_the_checkout(self):
        self.assertEqual(clauses.check_sources(run.REPO), [])

    def test_a_changed_contract_is_noticed(self):
        for name in {name for name, _ in clauses.QUOTED}:
            quoted = [text for n, text in clauses.QUOTED if n == name]
            for text in quoted:
                with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                    for other in {n for n, _ in clauses.QUOTED}:
                        file = Path(directory) / other
                        file.parent.mkdir(parents=True, exist_ok=True)
                        right = (run.REPO / other).read_text(encoding="utf-8")
                        file.write_text(right.replace(text, "") if other == name else right, encoding="utf-8")
                    self.assertEqual(len(clauses.check_sources(Path(directory))), 1)

    def test_every_problem_but_a_broken_shape_contradicts_a_clause(self):
        named = {kind for clause in clauses.CLAUSES for kind in clause.kinds}
        self.assertEqual(set(checker.KINDS) - named, {"shape", "wording"})
        self.assertFalse(named - set(checker.KINDS))
        for clause in clauses.CLAUSES:
            self.assertEqual(bool(clause.kinds), bool(clause.operation))

    def test_the_recorded_report_is_of_this_version(self):
        text = (HERE / "report.md").read_text(encoding="utf-8")
        for clause in clauses.CLAUSES:
            self.assertIn(f"| {clause.id} | {clause.proved} | {clause.operation or 'none'} |", text)
            self.assertIn(f"| {clause.gap} |", text)
        for what, checked in clauses.ASSUMPTIONS:
            self.assertIn(f"| {what} | {checked} |", text)
        for what, _, _, _, wanted in run.FAULTS:
            self.assertIn(f"| {what} | {run.words(wanted)} |", text)
        self.assertIn(f"passed at Exograph `{clauses.PROOF['exograph']}`", text)
        self.assertNotIn("**with uncommitted changes**", text)
        self.assertTrue(text.endswith("PASS on these examples. That is no proof about other vaults.\n"))


if __name__ == "__main__":
    unittest.main()
