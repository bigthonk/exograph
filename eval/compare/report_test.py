#!/usr/bin/env python3
"""Checks of report.py. No model: python3 eval/compare/report_test.py"""
import os, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gate, publish, report  # noqa: E402

SET2 = os.path.join(HERE, "results", "2026-12-06")
SET2_SHORT = os.path.join(HERE, "results", "2026-12-18")


def row(id, cls, exact, tokens, want=("x",), given=("x",), asker="amara", text=True):
    given = list(given) if given is not None else None
    return {"id": id, "class": cls, "as": asker, "for": None, "want": list(want), "given": given,
            "exact": exact, "overlap": float(exact), "input_tokens": tokens, "cached_tokens": 0,
            "output_tokens": 10, "tool_calls": 1, "seconds": 1.0,
            "text": 'ANSWER: ["%s"]' % '", "'.join(given) if text and given else None}


def question(id, cls, answer=("x",), asker="amara"):
    return {"id": id, "class": cls, "as": asker, "q": "?", "answer": list(answer)}


class Tables(unittest.TestCase):
    def test_tokens_per_exact_answer_are_over_every_row(self):
        rows = [row("a", "code", 1, 100), row("b", "code", 0, 300, given=("y",))]
        t = report.total(rows)
        self.assertEqual((t["exact"], t["questions"], t["input_tokens"], t["per_exact"]), (1, 2, 400, 400.0))
        self.assertIsNone(report.total([rows[1]])["per_exact"])

    def test_groups_are_the_matrix_groups(self):
        rows = [row("a", "access-person", 1, 100), row("b", "access-delegated", 1, 300),
                row("c", "chain", 0, 50, given=("y",)), row("d", "fact-code", 1, 70)]
        got = {name: (e, n, per) for name, e, n, per in report.groups(rows)}
        self.assertEqual(got["access"], (2, 2, 200.0))
        self.assertEqual(got["authorship"], (0, 1, None))
        self.assertEqual(got["code"], (1, 1, 70.0))
        self.assertEqual(sum(len(c) for _, c in report.GROUPS), 16)

    def test_abstentions_are_exact_answers_where_not_available_is_expected(self):
        na = ("NOT_AVAILABLE",)
        rows = [row("a", "access-person", 1, 100, want=na, given=na), row("b", "code", 1, 300),
                row("c", "as-of", 0, 50, want=na)]
        self.assertEqual(report.abstentions(rows), (2, 1, 450.0))


class Check(unittest.TestCase):
    def test_a_file_whose_scores_come_out_the_same_passes(self):
        rows = [row("a", "code", 1, 100), row("b", "code", 0, 100, given=("y",))]
        self.assertEqual(report.check(rows, [question("a", "code"), question("b", "code")]), ([], []))

    def test_a_stored_score_that_does_not_come_out_fails(self):
        problems, _ = report.check([row("a", "code", 1, 100, given=("y",))], [question("a", "code")])
        self.assertEqual(len(problems), 1)
        self.assertIn("scored again exact=0", problems[0])

    def test_another_answer_key_or_an_unknown_question_fails(self):
        problems, _ = report.check([row("a", "code", 1, 100)], [question("a", "code", answer=("z",))])
        self.assertTrue(any("differs from the set's" in p for p in problems))
        problems, _ = report.check([row("q", "code", 1, 100)], [question("a", "code")])
        self.assertEqual(problems, ["q: not in the question set"])

    def test_a_final_message_with_another_answer_fails(self):
        r = dict(row("a", "code", 1, 100), text='ANSWER: ["y"]')
        problems, _ = report.check([r], [question("a", "code")])
        self.assertEqual(problems, ["a: the final message does not give the stored answer"])

    def test_another_asker_and_a_missing_message_are_reported_not_failed(self):
        rows = [row("a", "code", 1, 100, asker="alice"), row("b", "code", 1, 100, text=False)]
        problems, notes = report.check(rows, [question("a", "code"), question("b", "code")])
        self.assertEqual(problems, [])
        self.assertEqual(len(notes), 2)
        self.assertIn("1 rows asked as another identity than the set names: a", notes[0])

    def test_report_exits_1_only_when_a_check_fails(self):
        good = [("s", {"rows": [row("a", "code", 1, 100)]})]
        bad = [("s", {"rows": [row("a", "code", 1, 100, given=("y",))]})]
        self.assertEqual(report.report(good, [question("a", "code")], True)[0], 0)
        self.assertEqual(report.report(bad, [question("a", "code")], True)[0], 1)
        self.assertEqual(report.report(bad)[0], 0)


class Publication(unittest.TestCase):
    def test_order_and_code_search_results(self):
        runs = publish.results()
        order = []
        for name in publish.SYSTEMS:
            date = publish.LATE if name == "exograph2" else publish.EARLY
            rows = runs[date, name]
            t = report.total(rows)
            order.append((-t["exact"], t["per_exact"]))
            if name in ("sourcebot", "cbm", "zoekt"):
                for row in rows:
                    if row["class"] in ("code", "code-cross-repo", "fact-code"):
                        self.assertEqual(row["exact"], row["class"] != "fact-code", (name, row["id"]))
        self.assertEqual(order, sorted(order))

    def test_full_run_requires_each_id_once_and_the_same_key(self):
        questions = [question("a", "code"), question("b", "code")]
        a, b = row("a", "code", 1, 100), row("b", "code", 1, 100)
        publish.check_full([b, a], questions)
        for rows in ([a], [a, a], [a, b, b], [a, dict(b, want=["z"])]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                publish.check_full(rows, questions)

    def test_the_three_pages_match_the_archives(self):
        pages = publish.pages()
        self.assertEqual(set(pages), {"README.md", "docs/BENCHMARKS.md", "site/index.html"})
        for path, block in pages.items():
            with self.subTest(path=path):
                text = (publish.ROOT / path).read_text(encoding="utf-8")
                self.assertEqual(publish.replace(text, block), text,
                                 f"{path} is stale. Run python3 eval/compare/publish.py --write")


class Committed(unittest.TestCase):
    """The set-2 runs in results/2026-12-06 give the rows of
    docs/landscape/matrix.md: exact answers of 199 and input tokens per exact answer."""

    PUBLISHED = {"exograph2": (198, 21869), "baseline": (180, 7011), "cognee2": (127, 42590),
                 "pipeshub2": (115, 115146), "basic-memory": (115, 62328), "krimto": (83, 21465),
                 "mms": (83, 98108), "sourcebot": (75, 51061), "graphiti": (51, 200275),
                 "cbm": (47, 101004), "zoekt": (42, 12818), "exograph2-wave3": (199, 21663)}

    def test_the_published_rows(self):
        results = dict(report.load(SET2))
        self.assertEqual(set(publish.SYSTEMS), set(self.PUBLISHED) - {"exograph2-wave3"})
        for name, (exact, per_exact) in self.PUBLISHED.items():
            t = report.total(results[name]["rows"])
            self.assertEqual((name, t["questions"], t["exact"], round(t["per_exact"])), (name, 199, exact, per_exact))

    def test_the_published_ratio_is_under_the_gate(self):
        results = dict(report.load(SET2))
        code, lines = gate.compare(results["exograph2"], results["baseline"])
        self.assertEqual((code, lines[-1]), (0, "ratio 3.12, limit 3.15: pass"))

    def test_every_stored_score_comes_out_the_same(self):
        import json
        with open(os.path.join(SET2, "questions.json")) as f:
            questions = json.load(f)["questions"]
        for name, r in report.load(SET2):
            self.assertEqual(report.check(r["rows"], questions)[0], [], name)

    def test_the_shorter_descriptions_run(self):
        """results/2026-12-18: the branch and the control of contract row 97, both 199 of
        199; the branch passes the gate and the control, at 3.20, would not."""
        results = dict(report.load(SET2_SHORT))
        for name, (exact, per_exact) in {"exograph2": (199, 20562), "exograph2-main": (199, 22450),
                                         "baseline": (180, 7011)}.items():
            t = report.total(results[name]["rows"])
            self.assertEqual((name, t["questions"], t["exact"], round(t["per_exact"])), (name, 199, exact, per_exact))
        code, lines = gate.compare(results["exograph2"], results["baseline"])
        self.assertEqual((code, lines[-1]), (0, "ratio 2.93, limit 3.15: pass"))
        code, lines = gate.compare(results["exograph2-main"], results["baseline"])
        self.assertEqual((code, lines[-1]), (1, "ratio 3.20, limit 3.15: FAIL"))
        import json
        with open(os.path.join(SET2_SHORT, "questions.json")) as f:
            questions = json.load(f)["questions"]
        for name, r in results.items():
            self.assertEqual(report.check(r["rows"], questions)[0], [], name)

    def test_no_machine_path_or_address_is_published(self):
        import re
        address = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
        results = os.path.join(HERE, "results")
        for folder in ("2026-12-03", "2026-12-04", "2026-12-06", "2026-12-18"):
            for name in sorted(os.listdir(os.path.join(results, folder))):
                with open(os.path.join(results, folder, name), encoding="utf-8") as f:
                    text = f.read()
                self.assertNotIn("/Users/", text, name)
                self.assertNotIn("/home/", text, name)
                left = [m for m in address.findall(text) if not m.endswith(".example")]
                self.assertEqual(left, [], name)


if __name__ == "__main__":
    unittest.main()
