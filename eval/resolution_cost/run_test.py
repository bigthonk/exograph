#!/usr/bin/env python3
"""Checks that need no exograph: python3 eval/resolution_cost/run_test.py

A stand-in serves the generated files, with short pages, so that the raw routes and the judge
can be tried on answers that lack something. run.py itself checks the real server.
"""
import copy
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import histories  # noqa: E402
import judge  # noqa: E402
import project  # noqa: E402
import report  # noqa: E402
import routes  # noqa: E402
import run  # noqa: E402
from current_answer import current_answer  # noqa: E402
from tool_client import Replay  # noqa: E402

CLIENT = HERE.parents[1] / "examples/current-answer"
RESULTS = HERE / "results.json"
WORDS = histories.QUERY.split()
POINTS = {"supersedes": "supersedes", "contradiction": "contradicts"}


class StandIn(routes.Session):
    """`search`, `read` and `links` over the files of a history, as far as the raw routes use them.
    `forget` names a relation that it keeps to itself."""

    def __init__(self, history, forget=None):
        self.calls, self.lines, self.text = [], [], {}
        chains = {name.rsplit("/", 1)[-1].removesuffix(".md"): re.search("chain: (.*)", text)[1].split(" > ")
                  for name, text in history.files.items() if "/authors/" in name}
        for name, text in history.files.items():
            vault, _, note = name.removeprefix("vaults/").partition("/")
            if vault != "org" or note.startswith("."):
                continue
            self.text[note] = text
            for number, row in enumerate(text.split("\n"), 1):
                if row.startswith("- ["):
                    self.lines.append({"row": row, "loc": {
                        "vault": "org", "note": note, "checksum": self.checksum(note), "lines": [number, number],
                        "line_id": hashlib.sha256(row[2:].encode()).hexdigest()[:12]}})
                    said = judge.said(row)
                    self.lines[-1]["line"] = {
                        "loc": self.lines[-1]["loc"], "category": said["category"], "provenance": said["provenance"],
                        "author": {"id": said["author"], "actor": said["actor"], "chain": chains[said["author"]]},
                        "written": said["written"], "valid": {"from": said["from"]},
                        "sources": [{"target": t, "at": at, "resolved": True} for t, at in said["sources"]],
                        "pointers": [{"line_id": x, "resolved": True} for x in said["pointers"]]}
        self.edges = [
            {"kind": "relation", "name": name, "from": x["loc"], "to": y["loc"], "depth": 1, "by": self.by(x)}
            for x in self.lines for y in self.lines for name in [POINTS.get(x["row"][3:].split("]")[0])]
            if name and name != forget and "#^%s]]" % y["loc"]["line_id"] in x["row"]]
        self.edges += [{"kind": "relation", "name": "src", "from": x["loc"], "depth": 1, "by": self.by(x),
                        "to": {"vault": "org", "note": histories.LOG, "checksum": self.checksum(histories.LOG)}}
                       for x in self.lines]
        self.edges.sort(key=lambda e: (e["from"]["note"], e["from"]["lines"]))

    def checksum(self, note):
        return "sha256:" + hashlib.sha256(self.text[note].encode()).hexdigest()

    def by(self, line):
        return {"actor": "agent:" + re.search(r"\(by:(\w+)@", line["row"])[1], "kind": "ai"}

    def newer(self, loc):
        return [e["from"] for e in self.edges if e["name"] == "supersedes" and e["to"] == loc]

    def detailed(self, x):
        newer = self.newer(x["loc"])
        if not newer:
            return x["line"]
        first = min(y["line"]["valid"]["from"] for y in self.lines if y["loc"] in newer)
        return {**x["line"], "superseded_by": newer, "valid": {**x["line"]["valid"], "to": first}}

    def call(self, tool, args):
        body = getattr(self, "do_" + tool)(**args)
        self.calls.append({"tool": tool, "arguments": args, "text": routes.compact(body)})
        return True, body

    def page(self, name, items, limit, cursor):
        start = int(cursor or 0)
        limit = min(limit, 2)   # so that the objection to a line is not on its first page of links
        more = start + limit < len(items)
        return {name: items[start:start + limit], "more": more, **({"cursor": str(start + limit)} if more else {})}

    def do_search(self, query, scope, limit, verbosity="concise", as_of=None, cursor=None):
        hits = []
        for x in self.lines:
            if any(word in x["row"].lower() for word in query.split()) and not (as_of and self.newer(x["loc"])):
                newer = {"superseded_by": self.newer(x["loc"])} if self.newer(x["loc"]) else {}
                more = {"text": [x["row"]], "line": self.detailed(x)} if verbosity == "detailed" else {}
                hits.append({"loc": x["loc"], "scope": "notes", **newer, **more})
        return self.page("hits", hits, limit, cursor)

    def do_read(self, vault, note, lines=None, verbosity="concise"):
        rows = self.text[note].removesuffix("\n").split("\n")
        first, last = lines or [1, len(rows)]
        end = min(last, first + 19)
        loc = {"vault": vault, "note": note, "checksum": self.checksum(note), "lines": [first, end]}
        here = [x for x in self.lines if x["loc"]["note"] == note and first <= x["loc"]["lines"][0] <= end]
        out = {"loc": loc, "text": "\n".join(rows[first - 1:end]) + "\n", "truncated": end < last, "superseded": [
            {"line": x["loc"]["lines"][0], "by": self.newer(x["loc"])} for x in here if self.newer(x["loc"])]}
        if end < last:
            out["next"] = [end + 1, last]
        if verbosity == "detailed":
            out["lines"] = [self.detailed(x) for x in here]
        return out

    def do_links(self, vault, note, line_id, kind, limit=20, cursor=None):
        return self.page("edges", [e for e in self.edges if line_id in (
            e["from"]["line_id"], e["to"].get("line_id"))], limit, cursor)


def raw_finding(session, route, **how):
    return judge.from_raw(routes.raw(session, route, **how)[1], histories.DAY, WORDS)


def wrong(key, found, route):
    return judge.differences(key, found, without_chain=route in routes.WITHOUT_CHAIN)


def receipt(line, **more):
    """A cited line of the key as the client gives it."""
    target, at, _ = line["sources"][0].split(", ")
    return {"id": "%(vault)s:%(note)s#^%(line_id)s" % line, **{k: line[k] for k in (
        "line", "checksum", "quote", "provenance", "from", "has_source", "to", "contradicts", "endorsed_by")},
        "by": {"actor": line["actor"], "kind": "ai", "chain": line["chain"]},
        "sources": [{"target": target, "at": at, "resolved": True,
                     "file": {"vault": "org", "note": histories.LOG, "checksum": "sha256:0"}}], **more}


def answer_of(key):
    """What the client should print of a key, as far as the judge reads it."""
    return {"on": key["on"], "state": key["state"], "reason": key["reason"], "current": [receipt(x) for x in key["holds"]],
            "unconfirmed": [receipt(x) for x in key["unconfirmed"]],
            "previous": [receipt(x, ended=x["ended"]) for x in key["replaced"]]}


def lines_of(key):
    return [line for name in judge.LINES for line in key[name]]


def judged(key, answer):
    return judge.differences(key, judge.from_answer(json.dumps(answer)))


class Histories(unittest.TestCase):
    def test_the_line_that_ends_a_history_does_not_hold_the_words_of_the_query(self):
        for shape, revisions in run.CASES:
            history, key = histories.build(shape, revisions)
            rows = history.files["vaults/org/" + histories.NOTE].split("\n")
            found = [row for row in rows if all(w in row.lower() for w in WORDS)]
            self.assertTrue(found)
            self.assertEqual(sum("[supersedes]" in row for row in rows), revisions)
            for line in lines_of(key):
                self.assertNotIn(line["quote"], found)

    def test_the_key_cites_what_is_in_the_files(self):
        for shape, revisions in run.CASES:
            history, key = histories.build(shape, revisions)
            self.assertEqual({"settled": (1, 0, 0), "disputed": (2, 0, 0), "unconfirmed": (0, 1, 1)}[shape],
                             tuple(len(key[name]) for name in judge.LINES))
            for x in lines_of(key):
                text = history.files["vaults/%(vault)s/%(note)s" % x]
                self.assertEqual(text.split("\n")[x["line"] - 1], x["quote"])
                self.assertEqual(x["checksum"], "sha256:" + hashlib.sha256(text.encode()).hexdigest())
                _, at, source = x["sources"][0].split(", ")
                message = next(row for row in history.files["vaults/" + source.replace(":", "/")].split("\n")
                               if row.startswith(at + " "))
                self.assertIn(message.split(" ", 1)[1], x["quote"])

    def test_the_private_word_is_only_in_the_private_vault(self):
        history, _ = histories.build("settled", 1)
        self.assertEqual({name.split("/")[1] for name, text in history.files.items() if histories.SECRET in text},
                         {"person"})


class Raw(unittest.TestCase):
    def test_both_routes_reach_the_key_over_short_pages(self):
        for shape, revisions in run.CASES:
            history, key = histories.build(shape, revisions)
            for name, route in routes.RAW.items():
                with self.subTest(shape=shape, revisions=revisions, route=name):
                    self.assertEqual(wrong(key, raw_finding(StandIn(history), route), name), [])
                    if name in routes.WITHOUT_CHAIN:   # and it is not taken for told
                        self.assertTrue(judge.differences(key, raw_finding(StandIn(history), route)))

    def test_a_hidden_objection_or_replacement_is_noticed(self):
        for shape, forget, state in (("disputed", "contradicts", "current"), ("settled", "supersedes", "disputed"),
                                     ("disputed", "src", "disputed")):
            history, key = histories.build(shape, 10)
            for name, route in routes.RAW.items():
                session = StandIn(history, forget)
                session.edges = [e for e in session.edges if e["name"] != forget]
                found = raw_finding(session, route)
                with self.subTest(forget=forget, route=name):
                    self.assertTrue(wrong(key, found, name))
                    self.assertEqual(found["state"], state)

    def test_two_links_of_a_dispute_show_one_answer(self):
        for shape, bad in (("settled", False), ("disputed", True)):
            history, key = histories.build(shape, 10)
            found = raw_finding(StandIn(history), routes.whole_notes, edges=2)
            self.assertEqual((found["state"], bool(wrong(key, found, "raw, whole notes"))), ("current", bad))

    def test_answers_that_do_not_fit_together_are_refused(self):
        history, key = histories.build("disputed", 1)
        end = key["holds"][0]["line_id"]
        for tool, old, new in (("read", key["holds"][0]["checksum"], "sha256:" + "0" * 64), ("links", end, "0" * 12),
                               ("read", "@m61 ", "@m1 "), ("links", "agent:scout", "agent:wren")):
            for name, route in routes.RAW.items():
                _, texts = routes.raw(StandIn(history), route)
                self.assertEqual(wrong(key, run.raw_finding(texts), name), [])
                field = {"read": '"text"', "links": '"edges"'}[tool]
                at = max(i for i, text in enumerate(texts) if field in text and old in text and '"hits"' not in text)
                texts[at] = texts[at].replace(old, new, 1)
                with self.subTest(route=name, old=old):
                    self.assertTrue(wrong(key, run.raw_finding(texts), name))

    def test_a_detailed_answer_or_a_link_that_says_otherwise_is_refused(self):
        history, key = histories.build("disputed", 1)
        _, texts = routes.raw(StandIn(history), routes.follow_lines)

        def tampered(change, field):
            at = max(i for i, text in enumerate(texts) if field in json.loads(text))
            body = json.loads(texts[at])
            change(body)
            return texts[:at] + [routes.compact(body)] + texts[at + 1:]
        line = lambda **more: (lambda body: body["lines"][0].update(more), "lines")  # noqa: E731
        other = {"vault": "org", "note": histories.NOTE, "checksum": key["holds"][0]["checksum"], "lines": [15, 15],
                 "line_id": "0" * 12}
        for change in (line(provenance="inferred"), line(sources=[{"target": "Retention log", "at": "m1", "resolved": True}]),
                       line(author={"id": "00000000", "actor": "agent:wren", "chain": ["person:ben", "agent:wren"]}),
                       line(written="2026-01-01"), line(valid={"from": "2026-01-01"}),
                       line(valid={"from": key["holds"][1]["from"], "to": "2026-12-02"}), line(pointers=[]),
                       line(superseded_by=[other])):
            self.assertTrue(judge.differences(key, run.raw_finding(tampered(*change))))
        self.assertEqual(judge.differences(key, run.raw_finding(tampered(lambda body: None, "lines"))), [])
        for new in ("0" * 12, None):
            edited = list(texts)
            for i, text in enumerate(edited):
                body = json.loads(text)
                for edge in body.get("edges", []):
                    if edge["name"] == "supersedes":
                        edge["to"].update({"line_id": new} if new else {"lines": [8, 8]})
                edited[i] = routes.compact(body)
            self.assertNotEqual(edited, texts)
            self.assertTrue(judge.differences(key, run.raw_finding(edited)))

    def test_every_session_of_the_reader_is_searched_for_private_places(self):
        calls = [{"tool": "links", "arguments": {}, "text": '{"edges":[],"more":false,"vaults":["person/carol"]}'}]
        server = mock.Mock(violations=[], close=lambda: 0)
        for caller, refused in ((histories.READER, True), (run.STRANGER, False)):
            session = object.__new__(routes.Session)
            session.server, session.calls, session.caller = server, calls, caller
            if refused:
                self.assertRaises(routes.Failed, session.__exit__, None)
            else:
                session.__exit__(None)

    def test_the_steps_of_the_projection_lead_to_what_the_route_gives(self):
        key = histories.build("settled", 1)[1]
        full = {**answer_of(key), "undated": [], "upcoming": [], "leads": []}
        for x in full["current"]:
            x.update(anchors=[], copies=[])
        short = project.dumps(project.project(full)) + "\n"
        self.assertEqual([x["wrong"] for x in run.steps(key, json.dumps(full), short)], [[]] * 4)
        self.assertRaises(routes.Failed, run.steps, key, json.dumps(full), short + " ")

    def test_nothing_of_another_vault_may_be_named(self):
        good = {"hits": [], "more": False, "vaults": ["org"]}
        hit = {"loc": {"vault": "person/carol", "note": "exports.md", "checksum": "sha256:0"}}
        for body, refused in ((good, False), ({**good, "vaults": ["org", "person/carol"]}, True),
                              ({**good, "hits": [hit]}, True), ({**good, "note": histories.SECRET}, True)):
            calls = [{"tool": "search", "arguments": {}, "text": routes.compact(body)}]
            with self.subTest(body=body):
                if refused:
                    self.assertRaises(routes.Failed, routes.only_readable, calls)
                else:
                    routes.only_readable(calls)

    def timed(self, change=lambda root: None, given="right", calls="right"):
        """The rows of one timed case whose checked run gave and called what is "right"."""
        cases = [{"shape": "settled", "revisions": 1, "routes": [
            {"route": x, "model": {"results_sha256": routes.sha256(["right"])}, "backend": {"transcript_sha256": "right"}}
            for x in routes.ROUTES]}]

        def runs(binary, root):
            change(root)
            return [(x, 2, 1, [given], calls) for x in routes.ROUTES]
        with mock.patch.object(run, "CASES", [("settled", 1)]), mock.patch.object(run, "sync"), \
                mock.patch.object(routes, "timed", runs), tempfile.TemporaryDirectory() as work:
            return run.time_all(None, Path(work), 1, cases)["rows"]

    def test_a_timed_run_counts_only_if_it_did_what_the_checked_one_did(self):
        self.assertEqual(len(self.timed()), len(routes.ROUTES))
        self.assertRaises(routes.Failed, self.timed, given="wrong")
        self.assertRaises(routes.Failed, self.timed, calls="wrong")

    def test_a_timed_run_may_not_change_the_files(self):
        carol = "vaults/person/carol/exports.md"
        for change in (lambda root: (root / carol).unlink(), lambda root: (root / carol).write_text("x"),
                       lambda root: (root / "vaults/org/new.md").write_text("x"),
                       lambda root: (root / "exograph.toml").write_text("x")):
            self.assertRaises(routes.Failed, self.timed, change)

    def test_an_answer_cut_short_is_refused(self):
        for field in ({"cut": True}, {"lines": [{"cut": True}]}, {"partial": [{}]}, {"unindexed": {"notes": True}}, {"skipped": [{}]}):
            session = StandIn(histories.build("settled", 1)[0])
            session.do_links = lambda **_: {"edges": [], "more": False, **field}
            with self.assertRaises(routes.Failed):
                routes.whole_notes(session)


class Answers(unittest.TestCase):
    def test_each_wrong_or_missing_part_of_a_citation_is_named(self):
        for shape in histories.SHAPES:
            key = histories.build(shape, 1)[1]
            good = answer_of(key)
            self.assertEqual(judged(key, good), [])
            self.assertTrue(judged(key, {**good, "reason": "no_evidence"}))
            self.assertTrue(judged(key, {**good, "on": "2026-01-01"}))
            self.assertTrue(judged(key, {k: v for k, v in good.items() if k != "state"}))
            name = "previous" if shape == "unconfirmed" else "current"
            private = {"vault": "person/carol", "note": histories.LOG, "checksum": "sha256:0"}
            for change in (dict(id="org:x.md#^000000000000"), dict(line=1), dict(checksum="sha256:0"), dict(quote="- [x]"),
                           dict(by={**good[name][0]["by"], "actor": "agent:x"}),
                           dict(by={**good[name][0]["by"], "chain": ["person:carol", "agent:scout"]}),
                           dict(by={"actor": good[name][0]["by"]["actor"]}), dict(provenance="hunch"),
                           {"from": "2026-01-01"}, dict(to="2026-01-09"), dict(contradicts=["org:x.md#^000000000000"]),
                           dict(endorsed_by=[{"id": "org:x.md#^000000000000", "actor": "person:dee"}]),
                           dict(ended={"how": "unconfirmed replacement", "on": "2026-01-09"}), dict(has_source=False), dict(sources=[]),
                           dict(sources=good[name][0]["sources"] + [{"target": "Retention log", "at": "m1"}]),
                           dict(sources=[{"target": "Retention log", "at": "m0"}]),
                           dict(sources=[{**good[name][0]["sources"][0], "file": private}]),
                           dict(sources=[{**good[name][0]["sources"][0], "file": "person/carol:" + histories.LOG}])):
                bad = copy.deepcopy(good)
                bad[name][0].update(change)
                self.assertTrue(judged(key, bad), (shape, change))
            bad = copy.deepcopy(good)
            bad[name].pop()
            self.assertTrue(judged(key, bad), shape)

    def test_which_line_was_stated_and_which_only_inferred_is_part_of_the_answer(self):
        key = histories.build("unconfirmed", 1)[1]
        good = answer_of(key)
        merged = {**good, "previous": [], "unconfirmed": good["unconfirmed"] + good["previous"]}
        self.assertTrue(judged(key, merged))

    def test_a_list_does_not_give_one_line_twice(self):
        key = histories.build("settled", 1)[1]
        good = answer_of(key)
        self.assertTrue(judged(key, {**good, "current": good["current"] * 2}))
        ended = {**good["current"][0], "ended": {"how": "ended", "on": "2026-12-01"}}
        self.assertTrue(judged(key, {**good, "previous": [ended]}))

    def test_a_line_that_is_still_to_come_or_has_no_date_is_not_passed_over(self):
        key = histories.build("settled", 1)[1]
        other = {**answer_of(key)["current"][0], "id": "org:x.md#^000000000000"}
        for name in ("upcoming", "undated"):
            self.assertTrue(judged(key, {**answer_of(key), name: [other]}))

    def test_one_side_of_a_dispute_is_one_answer(self):
        key = histories.build("disputed", 10)[1]
        for side in (0, 1):
            cut = {"on": key["on"], "current": [answer_of(key)["current"][side]]}
            found = judge.from_answer(json.dumps(cut), claims_only=True)
            self.assertEqual(found["state"], "current")
            self.assertTrue(judge.differences(key, found))
            self.assertTrue(judged(key, {"state": "disputed", "reason": "contradiction", **cut}))   # and the word alone is not enough


class Projection(unittest.TestCase):
    """Over the 89 recorded questions of the client, which reach all its states."""

    @classmethod
    def setUpClass(cls):
        client = Replay(str(CLIENT / "responses.json"))
        cls.answers = {}
        for case in json.loads((CLIENT / "cases.json").read_text(encoding="utf-8"))["cases"]:
            cls.answers[case["id"]] = current_answer(client, case["query"], case["on"], case.get("project"),
                                                     case.get("vault"), waits=(), settle=0)

    def parts(self):
        """Each answer with its short form, and those of the projects it lists."""
        out = []
        for answer in self.answers.values():
            short = project.project(answer)
            self.assertEqual([(x["vault"], x["note"]) for x in answer.get("projects", [])],
                             [(x["vault"], x["note"]) for x in short.get("projects", [])])
            out += [(answer, short)] + [(x["answer"], y["answer"]) for x, y in zip(
                answer.get("projects", []), short.get("projects", []))]
        return out

    def test_the_recorded_questions_reach_every_state(self):
        self.assertEqual({a["state"] for a, _ in self.parts()}, {"current", "disputed", "previous", "unknown"})

    def test_state_reason_and_day_stay(self):
        for full, brief in self.parts():
            self.assertEqual([full[k] for k in ("state", "reason", "on")], [brief["state"], brief.get("reason"), brief["on"]])

    def test_every_line_is_shown_or_counted_and_only_settled_ones_are_counted(self):
        for full, brief in self.parts():
            for name in project.LISTS:
                want, got = [x["id"] for x in full[name]], [x["id"] for x in brief.get(name, [])]
                left_out = brief.get("omitted", {}).get(name, 0)
                self.assertEqual(len(want), len(got) + left_out)
                self.assertEqual([x for x in want if x in got], got)
                if name != "previous":
                    self.assertEqual(left_out, 0)
            shown = {x["id"] for name in project.LISTS for x in brief.get(name, [])}
            for line in full["previous"]:
                if line["id"] not in shown:
                    self.assertNotEqual(line["ended"]["how"], "unconfirmed replacement")
                    self.assertFalse([x for name in project.LISTS for x in full[name]
                                      if x["id"] in shown and line["id"] in x["contradicts"]])
            if full["state"] == "previous":   # that is then the answer
                self.assertTrue(brief.get("previous"), full["previous"])
            self.assertEqual(len(full["leads"]), len(brief.get("leads", [])) + brief.get("omitted", {}).get("leads", 0))
            if full["state"] == "unknown":
                self.assertNotIn("leads", brief.get("omitted", {}))

    def test_what_a_kept_previous_line_contradicts_is_kept_too(self):
        def line(name, how, contradicts=(), by=("d",)):
            return {"id": name, "ended": {"how": how}, "contradicts": list(contradicts), "replaced_by": list(by)}
        answer = {"state": "unknown", "current": [], "undated": [], "upcoming": [],
                  "unconfirmed": [{"id": "d", "contradicts": []}], "previous": [
                      line("a", "replaced"), line("b", "unconfirmed replacement", ["a"]), line("c", "replaced"),
                      line("e", "unconfirmed replacement", ["b"])]}
        self.assertEqual([x["id"] for x in project.pertinent(answer)], ["a", "b", "e"])

    def test_a_shown_line_keeps_its_citation_and_its_doubts(self):
        for full, brief in self.parts():
            lines = {x["id"]: x for name in project.LISTS for x in full[name]}
            for short in (x for name in project.LISTS for x in brief.get(name, [])):
                line = lines[short["id"]]
                for key in ("line", "checksum", "quote"):
                    self.assertEqual(short[key], line[key])
                for key in ("provenance", "from", "to", "anchors", "contradicts", "endorsed_by", "ended"):
                    self.assertEqual(short.get(key) or None, line.get(key) or None)
                self.assertEqual(short["by"], line["by"])
                self.assertEqual(short.get("copies", []), [x["line"] for x in line["copies"]])
                self.assertEqual(short.get("has_source", True), line["has_source"])
                self.assertEqual([(x["target"], x.get("at"), x.get("file"), x.get("resolved", True)) for x in short.get("sources", [])],
                                 [(x["target"], x["at"], x["file"] and "%(vault)s:%(note)s" % x["file"], x["resolved"])
                                  for x in line["sources"]])


class Results(unittest.TestCase):
    """The committed results are of this code, and their sums are right."""

    @classmethod
    def setUpClass(cls):
        cls.results = json.loads(RESULTS.read_text(encoding="utf-8"))

    def test_the_page_is_written_from_the_data(self):
        self.assertEqual((HERE / "results.md").read_text(encoding="utf-8"), report.render(self.results) + "\n")
        readme = (HERE / "README.md").read_text(encoding="utf-8")
        for table in report.summary(self.results).split("\n\n"):
            self.assertIn(table, readme)

    def test_the_words_of_the_readme_are_true_of_the_data(self):
        for case in self.results["cases"]:
            line, note, full, short = case["routes"]
            size = {r["route"]: r["model"]["bytes"] for r in case["routes"]}
            self.assertEqual({b["definitions"] for b in size.values()}, {12718})
            self.assertLess(size[report.SHORT]["results"], 3000)
            self.assertIn(note["backend"]["calls"], (7, 9))
            longer = size[report.FULL]["final_context"] > size[report.NOTES]["final_context"]
            self.assertEqual(longer, case["revisions"] >= 10)
            if case["revisions"] == 100:
                self.assertAlmostEqual(short["backend"]["calls"], 450, delta=5)
                self.assertAlmostEqual(short["backend"]["bytes"], 1.1e6, delta=5e4)

        for row in self.results["timing"]["rows"]:
            if row["revisions"] == 100 and row["route"] != report.LINES:
                want = 66 if row["route"] == report.NOTES else 800
                self.assertAlmostEqual(row["total"]["median"], want, delta=want / 20)

    def test_they_are_of_the_histories_and_commands_as_they_are_now(self):
        self.assertEqual([(c["shape"], c["revisions"]) for c in self.results["cases"]], run.CASES)
        for case in self.results["cases"]:
            history, key = histories.build(case["shape"], case["revisions"])
            self.assertEqual((case["files_sha256"], case["state"]), (run.files_sha256(history.files), key["state"]))
        self.assertEqual(self.results["commands"], {name: command for name, (command, _) in routes.LOCAL.items()})
        self.assertIsNone(self.results["measured_tokens"])

    def test_the_saving_is_against_whichever_raw_route_is_shortest(self):
        changed = copy.deepcopy(self.results)
        row = changed["cases"][0]["routes"][0]
        self.assertEqual((row["route"], report.shortest_raw(changed["cases"][0])), (report.LINES, report.NOTES))
        row["model"]["bytes"]["final_context"] = 20000
        self.assertEqual(report.shortest_raw(changed["cases"][0]), report.LINES)
        short = changed["cases"][0]["routes"][3]["model"]["bytes"]["final_context"]
        self.assertIn("| settled, 1 | %s (" % report.number(20000 - short), report.render(changed))

    def test_the_parts_add_up(self):
        for case in self.results["cases"]:
            for row in case["routes"]:
                seen = row["model"]["bytes"]
                self.assertEqual(seen["final_context"], seen["definitions"] + seen["calls"] + seen["results"])
                tools = row["backend"]["by_tool"].values()
                self.assertEqual(row["backend"]["calls"], sum(t["calls"] for t in tools))
                self.assertEqual(row["backend"]["bytes"], sum(t["result_bytes"] for t in tools))
                if row["route"] in routes.RAW:
                    self.assertEqual(sum(row["result_parts"].values()), seen["results"])
            sizes = {r["route"]: r["model"]["bytes"]["results"] for r in case["routes"]}
            self.assertEqual(sum(step["bytes"] for step in case["projection"]), sizes[report.FULL] - sizes[report.SHORT])

    def test_nothing_unverified_counts_as_a_saving(self):
        for change in (lambda c: c["routes"][1].update(wrong=["x"]), lambda c: c["routes"][3].pop("wrong"),
                       lambda c: c["projection"][2].update(wrong=["x"])):
            bad = copy.deepcopy(self.results)
            change(bad["cases"][4])
            with self.assertRaises(report.Unverified):
                report.render(bad)


if __name__ == "__main__":
    unittest.main()
