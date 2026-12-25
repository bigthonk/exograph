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


def listing(root, caller, vault, size=None):
    """What a right server answers."""
    size = size or (25 if vault == "team/wide" else 200)
    listed = items(root, caller, vault)
    derived = [i for i in listed if not i.source]
    pages = [derived[i:i + size] for i in range(0, len(derived), size)] or [[]]
    return checker.render(vault, [i for i in listed if i.source], pages)


def search(root, caller, size=200):
    hits = [{"loc": {"vault": n.vault, "note": n.path, "checksum": n.checksum}}
            for n in root.all_expected(caller)]
    pages = [hits[i:i + size] for i in range(0, len(hits), size)] or [[]]
    return [{"hits": h, "vaults": root.readable(caller), "more": i < len(pages),
             **({"cursor": f"c{i}"} if i < len(pages) else {})} for i, h in enumerate(pages, 1)]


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
                    self.assertEqual(kinds(checker.check_listing(root, caller, "org", pages)),
                                     {"hidden", "elsewhere"})
                    found = search(root, caller)
                    found[0]["hits"].append(
                        {"loc": {"vault": note.vault, "note": note.path, "checksum": note.checksum}})
                    self.assertEqual(kinds(checker.check_search(root, caller, found)), {"hidden"})

    def test_the_hits_of_a_vault_must_be_in_path_order(self):
        """Also between folders, and between a source and a derived note: the listing groups
        those, so only the search shows their order."""
        root = fixtures.MIXED
        for one, other in (("a.md", "a/b.md"), ("same.md", "sources/2026/talk.md")):
            for size in (200, 1):
                pages = search(root, "alice", size)
                self.assertEqual(checker.check_search(root, "alice", pages), [])
                hits = {h["loc"]["note"]: h for p in pages for h in p["hits"] if h["loc"]["vault"] == "org"}
                hits[one]["loc"], hits[other]["loc"] = hits[other]["loc"], hits[one]["loc"]
                self.assertEqual(kinds(checker.check_search(root, "alice", pages)), {"order"})

    def test_an_answer_that_is_not_whole_or_miscounts(self):
        def after(change):
            pages = listing(PAGED, "alice", "org")
            change(pages)
            return kinds(checker.check_listing(PAGED, "alice", "org", pages))

        self.assertEqual(after(lambda p: p[0].update(cut=True)), {"shape"})
        self.assertEqual(after(lambda p: p[0].pop("cursor")), {"shape"})
        # A private note in a field that is not listed as notes.
        private = {"vault": "person/bob", "note": "f0/n000.md"}
        self.assertEqual(after(lambda p: p[0].update(edges=[{"kind": "relation", "to": private}])), {"shape"})
        self.assertEqual(after(lambda p: p[0]["vaults"][0].update(nearby=[private])), {"shape"})
        self.assertEqual(after(lambda p: p[0]["vaults"][0]["folders"][0].update(nearby=[private])), {"shape"})
        self.assertEqual(after(lambda p: p[0]["vaults"][0]["folders"][0]["notes"][0].update(next=private)), {"shape"})
        for field, value in (("prov", {"nearby": private}), ("kinds", {"nearby": private}), ("lines", private),
                             ("categories", [private]), ("prov", {"stated": private}), ("kinds", {"ai": "bob"})):
            with self.subTest(field, value=value):
                self.assertEqual(after(lambda p: p[0]["vaults"][0]["folders"][0]["notes"][0].update(
                    {field: value})), {"shape"})
        self.assertEqual(after(lambda p: p[0]["vaults"][0]["sources"][0].update(next=private)), {"shape"})
        self.assertEqual(after(lambda p: p[-1].update(more=True)), {"shape"})
        self.assertEqual(after(lambda p: p[1]["vaults"][0].update(sources=p[0]["vaults"][0]["sources"])),
                         {"shape", "repeated", "order"})
        self.assertEqual(after(lambda p: p[0]["vaults"][0]["folders"][0].update(path="f9")), {"shape"})
        self.assertEqual(after(lambda p: p[1]["vaults"][0].update(notes=400)), {"count"})
        self.assertEqual(after(lambda p: p[0]["vaults"][0]["folder_index"].pop()), {"count"})
        self.assertIn("shape", kinds(checker.check_listing(PAGED, "alice", "org", [])))
        for vault, size in (("org", 201), ("person/alice", 201), ("team/wide", 30)):
            self.assertEqual(kinds(checker.check_listing(PAGED, "alice", vault, listing(
                PAGED, "alice", vault, size))), {"shape"})
        self.assertEqual(kinds(checker.check_search(PAGED, "alice", search(PAGED, "alice", 201))), {"shape"})
        even = listing(PAGED, "alice", "team/even")
        more = checker.render("team/even", [], [[]])[0]
        more["vaults"][0].update(notes=200)
        del more["vaults"][0]["folder_index"]
        self.assertEqual(kinds(checker.check_listing(PAGED, "alice", "team/even", [
            {**even[0], "more": True, "cursor": "c"}, more])), {"shape"})
        for change in (lambda h: h.update(near=private), lambda h: h["loc"].update(near=private),
                       lambda h: h.update(by={"actor": "agent:unknown", "kind": "unknown", "nearby": private}),
                       lambda h: h.update(by={"actor": private}), lambda h: h["loc"].update(lines=[private])):
            pages = search(PAGED, "alice")
            change(pages[0]["hits"][0])
            self.assertEqual(kinds(checker.check_search(PAGED, "alice", pages)), {"shape"})
        pages = search(PAGED, "alice")
        del pages[0]["cursor"]
        self.assertEqual(kinds(checker.check_search(PAGED, "alice", pages)), {"shape"})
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
        # Also when the other refusal says nothing.
        never = checker.Refusal(404, {"error": {"code": "not_found"}})
        self.assertEqual(of(refusal("person/bob")), {"wording"})
        self.assertEqual(of(never), set())

    def test_refusals_that_are_alike_may_still_say_too_much(self):
        for extra in ({"message": 'no vault "%s"; there are org, person/zed'},
                      {"message": 'no vault "%s"', "vaults": ["person/zed"]}):
            def alike(vault):
                return checker.Refusal(404, {"error": {
                    "code": "not_found", **extra, "message": extra["message"] % vault}})

            for vault in ("person/bob", fixtures.NEVER):
                self.assertEqual(kinds(checker.check_listing(
                    fixtures.MIXED, "alice", vault, alike(vault), alike(fixtures.NEVER))), {"wording"})

    def test_the_search_controls_work_whatever_the_page_sizes(self):
        one = search(PAGED, "alice", 199)
        one[0:1] = [{**one[0], "hits": one[0]["hits"][:1]}, {**one[0], "hits": one[0]["hits"][1:]}]
        for _, pages, wanted in checker.search_controls(PAGED, "alice", one, "person/bob"):
            self.assertEqual(kinds(checker.check_search(PAGED, "alice", pages)), wanted)
        one[0] = {**one[0], "vaults": one[0]["vaults"] + ["org"]}
        self.assertEqual(kinds(checker.check_search(PAGED, "alice", one)), {"repeated"})

    def test_a_listing_in_another_vaults_name_is_still_read(self):
        root = fixtures.MIXED
        got = checker.check_listing(root, "alice", "org", listing(root, "bob", "person/bob"))
        for kind in ("hidden", "elsewhere"):
            self.assertEqual([text.split(" ")[0] for k, text in got if k == kind],
                             ["person/bob/diary.md", "person/bob/same.md"])
        got = checker.check_listing(root, "alice", "org", listing(root, "bob", "team/ops"))
        self.assertIn("team/ops/sources/outage.md", {text.split(" ")[0] for k, text in got if k == "hidden"})
        self.assertEqual(kinds(checker.check_listing(root, "alice", "org", [{"vaults": [], "more": False}])),
                         {"shape", "count", "missing"})

    def test_the_bytes_received_are_what_counts(self):
        page = checker.Answer(listing(PAGED, "alice", "team/even")[0])
        self.assertEqual(checker.check_listing(PAGED, "alice", "team/even", [page]), [])
        page.size = fixtures.ANSWER_BYTES + 1
        self.assertEqual(kinds(checker.check_listing(PAGED, "alice", "team/even", [page])), {"shape"})
        body = checker.Answer(overview(PAGED, "alice"))
        body.size = fixtures.ANSWER_BYTES + 1
        self.assertEqual(kinds(checker.check_overview(PAGED, "alice", body)), {"shape"})

    def test_the_overview(self):
        def after(change):
            body = overview(PAGED, "alice")
            change(body["vaults"])
            return kinds(checker.check_overview(PAGED, "alice", body))

        self.assertEqual(after(lambda v: v.pop()), {"refused"})
        self.assertEqual(after(lambda v: v.append({"id": "person/bob", "notes": 201})), {"served"})
        self.assertEqual(after(lambda v: v.append(v[0])), {"repeated"})
        self.assertEqual(after(lambda v: v[0].update(notes=1)), {"count"})
        self.assertEqual(after(lambda v: v[0].update(folders=[{"path": "", "notes": ["person/bob"]}])), {"shape"})


class Runner(unittest.TestCase):
    def test_pages_are_followed_to_the_end_or_not_at_all(self):
        answers = {None: {"more": True, "cursor": "a"}, "a": {"more": True, "cursor": "b"}, "b": {"more": False}}
        follow = run.Client.pages
        self.assertEqual(len(follow({}, lambda q: answers[q.get("cursor")])), 3)
        self.assertEqual(follow({}, lambda q: refusal("org")), refusal("org"))
        for broken in ({"more": True}, {"more": True, "cursor": "a"}, refusal("org")):
            with self.assertRaises(RuntimeError):
                follow({}, lambda q: {**answers, "a": broken}[q.get("cursor")])

    def answers(self, root):
        answers = {}
        for caller in root.callers:
            answers[caller, "overview"] = overview(root, caller)
            answers[caller, "search"] = search(root, caller)
            for v in root.vaults:
                answers[caller, v.id] = listing(root, caller, v.id) if caller in v.readers else refusal(v.id)
        return answers

    def report(self, root, change):
        """The report's clauses that were not shown, and its row on the root, when these are
        the answers but for one change."""
        answers = self.answers(root)
        change(answers)
        asked = {r.name: run.judge(r, answers if r is root else self.answers(r)) for r in fixtures.ROOTS}
        text, passed = run.report({}, asked, [], [])
        self.assertEqual(passed, not any(problems for _, problems in asked.values()))
        clause = {line.split(" | ")[0].strip("| "): line for line in text.splitlines() if " | Held" in line
                  or "**Not shown.**" in line}
        return clause, next(line for line in text.splitlines() if line.startswith(f"| {root.name} |"))

    def test_a_clause_is_held_up_only_by_answers_without_a_problem(self):
        root = fixtures.MIXED
        shown = [c for c in clauses.CLAUSES if c.shown_by]
        faults = {
            "search": lambda a: a["alice", "search"][0]["hits"].pop(),
            "overview": lambda a: a["alice", "overview"]["vaults"].pop(),
            "listing": lambda a: a["alice", "org"][0]["vaults"][0]["sources"].pop(),
        }
        clause, _ = self.report(root, lambda a: None)
        self.assertEqual(len(clause), len(shown))
        self.assertFalse([c for c, line in clause.items() if "Not shown" in line])
        for operation, fault in faults.items():
            clause, _ = self.report(root, fault)
            self.assertEqual({c for c, line in clause.items() if "Not shown" in line},
                             {c.id for c in shown if operation in c.shown_by})

    def test_a_given_file_is_not_called_a_cargo_build(self):
        asked = {r.name: run.judge(r, self.answers(r)) for r in fixtures.ROOTS}
        self.assertIn("which Cargo built", run.report({}, asked, [], [])[0])
        text, _ = run.report({}, asked, [], [], built=False)
        self.assertNotIn("which Cargo built", text)
        self.assertIn("Nothing below says what built it", text)

    def test_the_report_counts_what_was_given(self):
        self.assertIn("| 98 (98) | 52 | 98 (98) |", self.report(fixtures.MIXED, lambda a: None)[1])
        _, row = self.report(fixtures.MIXED, lambda a: a["alice", "search"][0]["hits"].pop())
        self.assertIn("| 98 (98) | 52 | 97 (98) |", row)
        refused = refusal("org")

        def change(answers):
            answers["alice", "overview"] = answers["alice", "search"] = refused

        clause, _ = self.report(fixtures.BARE, change)
        self.assertIn("Not shown", clause["`complete`: which rows"])
        answers = self.answers(fixtures.BARE)
        change(answers)
        seen, _ = run.judge(fixtures.BARE, answers)
        self.assertEqual((seen["overviews"], seen["searches"], seen["callers"]), (1, 1, 2))

    def test_an_unexpected_refusal_or_answer_is_judged_not_a_crash(self):
        root = fixtures.MIXED
        for asked in ("search", "overview", "org", fixtures.NEVER, "person/bob"):
            answers = self.answers(root)
            answers["alice", asked] = checker.Refusal(403, {"error": {"code": "refused", "message": "no"}})
            self.assertEqual({a for _, a, _, _ in run.judge(root, answers)[1]},
                             {asked} | (
                                 {v.id for v in root.vaults if "alice" not in v.readers}
                                 if asked == fixtures.NEVER else set()))
        answers = self.answers(root)
        answers["alice", fixtures.NEVER] = checker.render(fixtures.NEVER, [], [[]])
        self.assertEqual([(a, k) for _, a, k, _ in run.judge(root, answers)[1]], [(fixtures.NEVER, "served")])

    def test_the_build_ignores_another_compiler_and_its_settings(self):
        given = {"RUSTC": "x", "RUSTC_WRAPPER": "x", "RUSTFLAGS": "x", "CARGO_PROFILE_DEV_DEBUG": "0",
                 "CARGO_BUILD_RUSTC": "x", "CARGO_INCREMENTAL": "0", "CARGO_TARGET_X86_64_RUSTFLAGS": "x"}
        self.assertFalse(set(given) & set(run.build_environment(**given)))
        self.assertEqual(run.build_environment(CARGO_TARGET_DIR="d")["CARGO_TARGET_DIR"], "d")
        self.assertNotIn("CARGO_TARGET_DIR", run.build_environment(CARGO_TARGET_DIR=None))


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

    def test_the_recorded_report_is_of_this_version(self):
        text = (HERE / "report.md").read_text(encoding="utf-8")
        for clause in clauses.CLAUSES:
            self.assertIn(f"| {clause.id} | {clause.proved} | {clause.operation} |", text)
            self.assertIn(f"| {clause.gap} |", text)
        for what, checked in clauses.ASSUMPTIONS:
            self.assertIn(f"| {what} | {checked} |", text)
        for kind, meaning in checker.KINDS.items():
            self.assertIn(f"| {kind} | {meaning} |", text)
        for what, _, _, _, wanted in run.FAULTS:
            self.assertIn(f"| {what} | {run.words(wanted)} |", text)
        self.assertIn(f"passed at Exograph `{clauses.PROOF['exograph']}`", text)
        self.assertNotIn("**with uncommitted changes**", text)
        self.assertTrue(text.endswith("PASS on these examples. That is no proof about other vaults.\n"))


if __name__ == "__main__":
    unittest.main()
