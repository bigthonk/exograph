"""When may a program act on an answer? Offline, over real stdio. Set EXOGRAPH to the portable Rust executable."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import unittest
from unittest.mock import patch

import decide
import test_resolve
from cases import LISTS, load_cases
from current_answer import Moved, REASONS, current_answer
from fixture_root import FIXTURE, fixture_root, id_of
from tool_client import Session

HERE = Path(__file__).resolve().parent
EVAL = HERE.parents[1] / "eval"
sys.path.insert(0, str(EVAL / "disagreement"))
from fixtures import seed  # noqa: E402

PAGED = str(EVAL / "resolution_cases/tool_server.py")   # a server whose pages can get lost, or a recording of one
BINARY = str(Path(shutil.which(test_resolve.BINARY) or test_resolve.BINARY).resolve())
DEE = ("--as", "agent:reader", "--for", "person:dee")
OWNER = ("--as", "person:dee")   # whom PAGED can stand in for
NOVEMBER = "2026-11-04"
# Stands in for `exograph serve`, on a copy of the root that it was given. When it has answered what the links of
# one line are, it takes the row of that line out of its note: an edit between two readings of the record.
EDITOR = """#!%s
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

binary, note, row, line_id, log = json.loads(%r)
events = []
with tempfile.TemporaryDirectory() as work:
    root = shutil.copytree(sys.argv[3], Path(work, "root"))
    proc = subprocess.Popen([binary, "serve", "--root", root, *sys.argv[4:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    for line in sys.stdin.buffer:
        proc.stdin.write(line)
        proc.stdin.flush()
        message = json.loads(line)
        if "id" not in message:
            continue
        answer = proc.stdout.readline()
        while answer and json.loads(answer).get("id") != message["id"]:
            answer = proc.stdout.readline()
        sys.stdout.buffer.write(answer)
        sys.stdout.buffer.flush()
        asked = message["params"].get("arguments", {})
        text = (root / note).read_text(encoding="utf-8")
        there = row + "\\n" in text
        events.append([message["params"].get("name"), asked.get("line_id"), there])
        if there and events[-1][:2] == ["links", line_id]:
            (root / note).write_text(text.replace(row + "\\n", ""), encoding="utf-8")
    proc.stdin.close()
    proc.wait()
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps(events) + "\\n")
"""


def ask(script, asked, root, who, binary=BINARY):
    """The answers of one server process to [{query, ...}], in order. It takes eight at a time."""
    calls = [{"id": 0, "method": "initialize", "params": test_resolve.INIT},
             {"method": "notifications/initialized"}]
    calls += [{"id": i, "method": "tools/call", "params": {"name": "resolve", "arguments": args}}
              for i, args in enumerate(asked, 1)]
    output = subprocess.check_output(
        [sys.executable, HERE / script, "--root", root, "--binary", binary, *who], timeout=120, text=True,
        input="".join(json.dumps(dict(call, jsonrpc="2.0")) + "\n" for call in calls), stderr=subprocess.DEVNULL)
    answers = []
    for i, line in enumerate(output.splitlines()[1:], 1):
        reply = json.loads(line)
        answer = reply["result"]["structuredContent"]
        if (reply["id"], json.loads(reply["result"]["content"][0]["text"])) != (i, answer):
            raise AssertionError(reply)
        answers.append(answer)
    if len(answers) != len(asked):
        raise AssertionError(output)
    return answers


class OldClient(test_resolve.Resolve):
    """Every test that server.py passes, unchanged."""

    SERVER = HERE / "decide.py"


class Decide(unittest.TestCase):
    def decisions(self, asked, root, who=DEE, binary=BINARY):
        """Each answer, after the checks that hold for all: the old fields are those of server.py, and there
        is a line to act on just when the status is supported."""
        with ThreadPoolExecutor() as pool:
            answers, old = pool.map(lambda script: ask(script, asked, root, who, binary), ("decide.py", "server.py"))
        self.assertEqual([{k: v for k, v in a.items() if k != "decision"} for a in answers], old)
        for answer in answers:
            decision = answer["decision"]
            self.assertEqual(set(decision), {"status", "answer", "references", "uncertainty", "next_question"})
            supported = decision["status"] == "supported"
            self.assertEqual((decision["answer"] is not None, decision["next_question"] is None),
                             (supported, supported), decision)
            self.assertEqual(bool(decision["references"]), decision["status"] in ("supported", "conflict", "ended"))
            if supported:
                self.assertEqual(decision["uncertainty"], [])
                self.assertEqual([x["id"] for x in answer["current"]], [decision["answer"]])
                self.assertEqual(decision["references"][0], decision["answer"])
            if decision["status"] == "uncertain":
                self.assertTrue(decision["uncertainty"])
        return answers

    def one(self, root, who=DEE, binary=BINARY, **asked):
        answer, = self.decisions([asked], root, who, binary)
        return answer, answer["decision"]

    def codes(self, decision):
        return {x["code"]: x["references"] for x in decision["uncertainty"]}

    def ferries(self, extra=()):
        """A root with the five ferries, and `extra` rows (category, text, day, source or None) in a note of their own."""
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name, "root")
        root.mkdir()
        key = seed(root)
        rows = [f"- [{category}] {text} #stated (by:ana 2026-11-{day:02}){source and ' ' + source} (2026-11-{day:02})"
                for category, text, day, source in extra]
        if rows:
            with (root / "exograph.toml").open("a", encoding="utf-8") as config:
                config.write('[legacy]\nana = "human"\n')   # whose endorsements count
            (root / "vaults/org/pier.md").write_text("# Pier\n\n" + "\n".join(rows) + "\n", encoding="utf-8")
        subprocess.run([BINARY, "sync", "--root", root, "--no-fetch"], check=True, stdout=subprocess.DEVNULL)
        return root, key, ["org:pier.md#^" + id_of(row) for row in rows]

    def test_ferries(self):
        root, key, _ = self.ferries()
        answers = self.decisions([{"query": ferry, "day": NOVEMBER} for ferry in key], root)
        for (ferry, want), answer in zip(key.items(), answers):
            with self.subTest(ferry=ferry):
                claims = sorted("%(vault)s:%(note)s#^%(line_id)s" % x["loc"] for x in want["current"])
                decision = answer["decision"]
                self.assertEqual(sorted(x["id"] for x in answer["current"]), claims)
                if want["status"] == "disputed":
                    self.assertEqual((decision["status"], decision["answer"], decision["references"]),
                                     ("conflict", None, claims))
                    self.assertIn("Which one holds", decision["next_question"])
                else:
                    self.assertEqual((decision["status"], decision["answer"], decision["references"]),
                                     ("supported", *claims, [*claims, "org:sources/radio.md"]))
        self.assertEqual([a["decision"]["status"] for a in answers], ["conflict"] * 3 + ["supported"] * 2)

    def test_a_conflict_stays_until_a_line_resolves_it(self):
        _, key, _ = self.ferries()
        points = {ferry: [" [[%s#^%s]]" % (Path(x["loc"]["note"]).stem, x["loc"]["line_id"])
                          for x in key[ferry]["current"]] for ferry in ("Alder", "Birch", "Cedar")}
        radio = "src:[[Radio]] @m1"
        root, _, ids = self.ferries([
            ("supersedes", "Birch leaves at 12:30." + "".join(points["Birch"]), 3, radio),   # both sides
            ("supersedes", "Alder leaves at 10:30." + points["Alder"][0], 3, radio),   # one side
            # the newest line, written three times, sides with one claim and points at none
            *[("decision", "Cedar leaves at 14:00.", 4, radio)] * 3])
        birch, alder, cedar = self.decisions(
            [{"query": ferry, "day": NOVEMBER} for ferry in ("Birch", "Alder", "Cedar")], root)
        self.assertEqual((birch["decision"]["status"], birch["decision"]["answer"]), ("supported", ids[0]))
        self.assertEqual(len(birch["previous"]), 2)
        self.assertEqual(alder["decision"]["status"], "conflict")
        self.assertIn(ids[1], alder["decision"]["references"])
        self.assertEqual(cedar["decision"]["status"], "conflict")
        self.assertEqual(len(cedar["decision"]["references"]), 3)
        newest, = [x for x in cedar["current"] if x["id"] == ids[2]]
        self.assertEqual(len(newest["copies"]), 2)
        # the day before the resolution, the conflict is still there
        before, = self.decisions([{"query": "Birch", "day": "2026-11-02"}], root)
        self.assertEqual(before["decision"]["status"], "conflict")

    def test_withdrawal(self):
        radio = "src:[[Radio]] @m1"
        first = ("decision", "Fir leaves at 08:00.", 1, radio)
        plan = ("decision", "@effective[2026-11-10,) Yew leaves at 07:00.", 1, radio)
        _, _, ids = self.ferries([first, plan])
        root, _, ids = self.ferries([
            first, plan, ("supersedes", f"The Fir sailing is withdrawn. [[Pier#^{ids[0][-12:]}]]", 2, radio),
            ("supersedes", f"@effective[2026-11-02,2026-11-03) No Yew sailing. [[Pier#^{ids[1][-12:]}]]", 2, radio),
            ("decision", "@effective[2026-11-01,2026-11-03) Oak leaves at 06:00.", 1, radio)])
        fir, yew, oak, was = self.decisions([{"query": "Fir", "day": NOVEMBER}, {"query": "Yew", "day": NOVEMBER},
                                             {"query": "Oak", "day": NOVEMBER}, {"query": "Oak", "day": "2026-11-02"}], root)
        # A withdrawal in words is itself the line that holds. What it withdrew is history.
        self.assertEqual(fir["decision"]["answer"], ids[2])
        self.assertIn("withdrawn", fir["current"][0]["quote"])
        self.assertEqual([x["id"] for x in fir["previous"]], [ids[0]])
        # A plan dropped before its first day, by a line that is over too.
        self.assertEqual((yew["decision"]["status"], yew["decision"]["references"]), ("ended", sorted((ids[1], ids[3]))))
        self.assertIn("withdrawn", [x["ended"]["how"] for x in yew["previous"]])
        self.assertEqual((oak["decision"]["status"], oak["decision"]["references"]), ("ended", [ids[4]]))
        self.assertEqual(was["decision"]["answer"], ids[4])

    def record(self, root, query, who=OWNER, day=NOVEMBER, **more):
        """What one run of the resolver is told, in a file that PAGED can answer from."""
        log, source = root.parent / "log.json", root.parent / "source.json"
        source.write_text(json.dumps({"binary": BINARY, "root": str(root), "as": who[1], "record": str(log), **more}))
        with patch.dict(os.environ, EXOGRAPH_CASES_LIVE="1"):
            ask("decide.py", [{"query": query, "day": day}], str(source), who, PAGED)
        return log

    def test_cut_answers(self):
        """One of two claims on a page that arrives and the other on one that does not, or both without all links."""
        root, key, _ = self.ferries()
        for tool, kept, ferry, arrive in (("search", 0, "Alder", 1), ("search", 0, "Birch", 1), ("search", 1, "Cedar", 1),
                                          ("search", 0, "Drift", 1), ("links", 0, "Birch", 2), ("links", 0, "Drift", 2)):
            with self.subTest(tool=tool, ferry=ferry):
                log = self.record(root, ferry, paging={"tool": tool, "size": 1, "lost_after": 1, "kept": kept})
                recording = json.loads(log.read_text())
                field = {"search": "hits", "links": "edges"}[tool]
                told, whole = ({json.dumps(x, sort_keys=True) for row in recording[name] if row["tool"] == tool
                                for x in row["body"][field]} for name in ("responses", "uncut"))
                self.assertLess(told, whole)
                claims = {x["loc"]["line_id"] for x in key[ferry]["current"] + key[ferry]["previous"]}
                came, there = ({hit["loc"].get("line_id") for row in recording[name] if row["tool"] == "search"
                                for hit in row["body"]["hits"]} & claims for name in ("responses", "uncut"))
                self.assertEqual((len(came), there), (arrive, claims))
                answer, decision = self.one(str(log), OWNER, PAGED, query=ferry, day=NOVEMBER)
                self.assertEqual((answer["state"], answer["reason"]), ("unknown", "incomplete"))
                self.assertEqual((decision["status"], self.codes(decision)), ("uncertain", {"partial_coverage": []}))
                self.assertLessEqual(came, {x.get("line_id") for x in answer["leads"]})   # as a lead only
        _, decision = self.one(root, binary="", query="Alder", day=NOVEMBER)   # no server at all
        self.assertEqual(self.codes(decision), {"partial_coverage": []})

    def test_malformed_answers(self):
        """The server says what no server should. The program stops, and its next question is answered."""
        root, key, _ = self.ferries()
        rows = {}
        for ferry in ("Alder", "Birch", "Elm"):
            for row in json.loads(self.record(root, ferry).read_text())["responses"]:
                for hit in row["body"].get("hits", []) if "as_of" in row["args"] else []:
                    if ferry == "Alder":
                        hit["line"]["loc"]["line_id"] = []
                    elif ferry == "Birch":   # shortened, more than a line may be
                        hit["line"]["cut"] = True
                        del hit["line"]["pointers"]
                rows.setdefault(json.dumps([row["tool"], row["args"]], sort_keys=True), row)
        every = root.parent / "every.json"
        every.write_text(json.dumps({"as": "person:dee", "responses": list(rows.values())}))
        broken, short, sound = self.decisions([{"query": ferry, "day": NOVEMBER} for ferry in ("Alder", "Birch", "Elm")],
                                              str(every), OWNER, PAGED)
        for answer in (broken, short):
            self.assertEqual(self.codes(answer["decision"]), {"partial_coverage": []})
        self.assertEqual(len([x for x in short["leads"] if "line_id" in x]), 2)   # the other search told of both claims
        self.assertEqual(sound["decision"]["status"], "supported")
        # A line that has no part in the answer, without its category. Only the decision looks at that.
        log = self.record(root, "Drift")
        recording = json.loads(log.read_text())
        alder = [line for row in recording["responses"] if row["tool"] == "read" for line in row["body"].get("lines", [])
                 if line["loc"]["line_id"] == key["Alder"]["current"][0]["loc"]["line_id"]]
        self.assertTrue(alder)
        for line in alder:
            del line["category"]
        log.write_text(json.dumps(recording))
        answer, decision = self.one(str(log), OWNER, PAGED, query="Drift", day=NOVEMBER)
        self.assertEqual((answer["state"], self.codes(decision)), ("current", {"partial_coverage": []}))
        # Whatever else goes wrong with a decision, there is one, and it says stop.
        plain = {"structuredContent": {"state": "current"}}
        with patch.object(decide, "plain", return_value=plain), patch.object(decide, "decide", side_effect=TypeError):
            result = decide.resolve(None, {})
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        decision = result["structuredContent"]["decision"]
        self.assertEqual((decision["status"], decision["answer"], self.codes(decision)),
                         ("uncertain", None, {"partial_coverage": []}))

    def test_pointers_and_evidence(self):
        radio, gone = "src:[[Radio]] @m1", "[[Pier#^0123456789ab]]"
        rows = [("supersedes", f"Ash leaves at 05:00. {gone}", 1, radio),   # what did it replace?
                ("supersedes", "Bay leaves at 05:00.", 1, radio),   # it does not say
                ("decision", "Elder leaves at 05:00.", 1, "src:[[Nowhere]] @m1"),
                ("decision", "Hazel leaves at 05:00.", 1, "(unsourced - harbour call)"),
                ("decision", "Holly leaves at 05:00.", 1, "src:[[Radio]] @m1 src:[[Nowhere]] @m2"),
                ("decision", "Larch leaves at 05:00.", 1, "src:[[Quay]]"),   # Quay cites Pier
                ("decision", f"Maple leaves at 05:00, see {gone}.", 1, radio),   # a mention settles nothing
                ("decision", "Poplar leaves at 05:00.", 1, "src:[[Radio#^0123456789ab]]")]   # Radio is there, that line is not
        root, _, ids = self.ferries(rows)
        (root / "vaults/org/quay.md").write_text(
            "# Quay\n\n- [decision] Larches at 05:00 #stated (by:ben 2026-11-01) src:[[Pier]] (2026-11-01)\n", encoding="utf-8")
        want = [{"unresolved_pointer": [ids[0]]}, {"unresolved_pointer": [ids[1]]},
                {"unresolved_pointer": [ids[2]], "missing_evidence": [ids[2]]}, {"missing_evidence": [ids[3]]},
                {"unresolved_pointer": [ids[4]]}, {"missing_evidence": [ids[5]]}, {},
                {"unresolved_pointer": [ids[7]], "missing_evidence": [ids[7]]}]
        answers = self.decisions([{"query": x, "project": "Pier", "day": NOVEMBER}
                                  for x in ("Ash", "Bay", "Elder", "Hazel", "Holly", "Larch", "Maple", "Poplar")], root)
        for row, codes, answer in zip(rows, want, answers):
            with self.subTest(row=row):
                self.assertEqual((answer["state"], self.codes(answer["decision"])), ("current", codes))
                self.assertEqual(answer["decision"]["status"], "uncertain" if codes else "supported")

    def test_code_as_evidence(self):
        """Code is evidence, changed or not, deleted code is none, and code nobody can find is an open pointer."""
        cls = test_resolve.Resolve
        cls.setUpClass()
        self.addCleanup(cls.doClassCleanups)
        root = Path(cls.root)
        nowhere = "code://example.test/team/nowhere/plan#L1@0123456"
        _, _, deliver = (root / "vaults/org/desk.md").read_text(encoding="utf-8").partition("Deliver north ")
        rows = [f"- [decision] {text} src:[[Desk log]] #stated (by:alice 2026-01-01) (2026-01-01)"
                for text in ("Collect at noon " + nowhere, "Return at dusk " + deliver.split()[0])]
        head = subprocess.check_output(["git", "--git-dir", root / "mirrors/example.test/team/desk.git", "rev-parse", "main"], text=True,
                                       env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")}).strip()
        rows.append(f"- [decision] Repeat weekly code://example.test/team/desk/schedule#L1@{head} "
                    "#stated (by:alice 2026-01-01) (2026-01-01)")
        (root / "vaults/org/sources").mkdir(exist_ok=True)
        (root / "vaults/org/sources/desk-log.md").write_text("# Desk log\n\nNoon it is.\n", encoding="utf-8")
        with (root / "vaults/org/desk.md").open("a", encoding="utf-8") as note:
            note.write("\n".join(rows) + "\n")
        subprocess.run([BINARY, "sync", "--root", cls.root, "--no-fetch"], check=True, stdout=subprocess.DEVNULL)
        changed, gone, lost, logged, same = self.decisions(
            [{"query": word, "project": "Desk", "day": "2026-12-10"} for word in ("Dispatch", "Deliver", "Collect", "Return", "Repeat")],
            cls.root, test_resolve.ALICE)
        self.assertEqual([a["current"][0]["anchors"][0]["drift"] for a in (changed, gone, lost, logged, same)],
                         ["changed", "gone", "unresolved", "gone", "none"])
        for answer in (changed, same):
            line = answer["current"][0]
            self.assertEqual((answer["decision"]["status"], answer["decision"]["references"]),
                             ("supported", [line["id"], line["anchors"][0]["anchor"]]))
        self.assertEqual(self.codes(gone["decision"]), {"missing_evidence": [gone["current"][0]["id"]]})
        self.assertTrue(lost["current"][0]["has_source"])   # what else it cites does not make up for it
        self.assertEqual(self.codes(lost["decision"]), {"unresolved_pointer": ["org:desk.md#^" + id_of(rows[0])]})
        self.assertEqual((logged["decision"]["status"], logged["decision"]["references"]),
                         ("supported", ["org:desk.md#^" + id_of(rows[1]), "org:sources/desk-log.md"]))

        log = self.record(root, "Repeat", test_resolve.ALICE, "2026-12-10")
        anchor = json.dumps(same["current"][0]["anchors"][0]["anchor"])
        text = log.read_text()
        self.assertIn('"anchor": ' + anchor, text)
        for nameless in ("null", '""'):
            log.write_text(text.replace('"anchor": ' + anchor, '"anchor": ' + nameless))
            answer, decision = self.one(str(log), test_resolve.ALICE, PAGED, query="Repeat", day="2026-12-10")
            self.assertTrue(answer["current"][0]["has_source"])
            self.assertEqual((decision["status"], self.codes(decision)), ("uncertain", {"partial_coverage": []}))

    def test_unresolved_objection(self):
        """An inference that points at no line disputes nothing, and still has to be looked at."""
        root, _, ids = self.ferries([("decision", "Pine leaves at 05:00.", 1, "src:[[Radio]] @m1")])
        row = "- [contradiction] Pine leaves later. [[Pier#^0123456789ab]] #inferred (by:ana 2026-11-02) (2026-11-02)"
        with (root / "vaults/org/pier.md").open("a", encoding="utf-8") as note:
            note.write(row + "\n")
        answer, decision = self.one(root, query="Pine", day=NOVEMBER)
        self.assertEqual((answer["state"], [x["id"] for x in answer["current"]]), ("current", ids))
        self.assertEqual((decision["status"], self.codes(decision)),
                         ("uncertain", {"unresolved_pointer": ["org:pier.md#^" + id_of(row)]}))

    def test_circle(self):
        """No note can hold one, so the server's answers are changed: each of Drift's lines replaces the other."""
        root, key, _ = self.ferries()
        log = self.record(root, "Drift")
        new, old = (key["Drift"][name][0]["loc"] for name in ("current", "previous"))
        recording = json.loads(log.read_text())
        replaced = [{"by": [old], "line": new["lines"][0]}]
        for row in recording["responses"]:
            body = row["body"]
            hits = body.get("hits", [])
            for line in body.get("lines", []) + [hit["line"] for hit in hits if "line" in hit]:
                if line["loc"] == old:
                    line["pointers"] = [{"type": "supersedes", "target": "wren", "line_id": new["line_id"], "resolved": True}]
                elif line["loc"] == new:
                    line["superseded_by"] = [old]
            for hit in hits:
                if hit["loc"] == new:
                    hit["superseded_by"] = [old]
            if row["tool"] == "links" and row["args"]["line_id"] in (new["line_id"], old["line_id"]):
                body["edges"].append({"by": {"actor": "agent:reed", "kind": "ai"}, "depth": 1, "from": old,
                                      "kind": "relation", "name": "supersedes", "to": new})
            if row["tool"] == "read" and body["loc"]["note"] == new["note"] and body["loc"].get("lines") != [1, 1]:
                body["superseded"] = replaced + [x for x in body.get("superseded", []) if x["line"] != new["lines"][0]]
        log.write_text(json.dumps(recording))
        # The changed answers agree with each other: the resolver gets as far as the circle, and stops there.
        with Session(PAGED, str(log), OWNER) as client:
            try:
                stopped = current_answer(client, "Drift", NOVEMBER, waits=(), settle=0)
            except Moved as moved:
                stopped = traceback.extract_tb(moved.__traceback__)[-1].name
        self.assertEqual(stopped, "remembered")
        answer, decision = self.one(str(log), OWNER, PAGED, query="Drift", day=NOVEMBER)
        self.assertEqual((answer["state"], decision["status"]), ("unknown", "uncertain"))
        self.assertEqual(self.codes(decision)["cycle"],
                         sorted("org:%(note)s#^%(line_id)s" % loc for loc in (new, old)))
        self.assertIn("circle", decision["next_question"])

    def test_only_lines_on_a_circle_are_named(self):
        """Two circles, the way between them, a line that leads to them, and one with the text of a line on a circle,
        in another note, which nothing points at. A mention is no replacement."""
        ways = [("n.md", "a", "b"), ("n.md", "b", "a"), ("n.md", "b", "x"), ("n.md", "x", "c"), ("n.md", "c", "d"),
                ("n.md", "d", "c"), ("n.md", "e", "a"), ("copy.md", "a", "b"), ("n.md", "s", "s")]

        def edge(note, one, other, name):
            return {"name": name, "from": {"vault": "org", "note": note, "line_id": one},
                    "to": {"vault": "org", "note": "n.md", "line_id": other}}
        edges = [edge(*way, "supersedes") for way in ways] + [edge("n.md", *ends, "contradicts") for ends in ("uv", "vu")]
        for ok, circle in ((True, "abcds"), (False, "")):   # what comes with an error is no answer
            with patch.object(Session, "__init__", return_value=None), \
                    patch.object(Session, "call", return_value=(ok, {"edges": edges})):
                watched = decide.Watched()
                watched.call("links", edges[0]["from"])
            self.assertEqual((watched.circle(), watched.failed), (["org:n.md#^" + own for own in circle], False))
        # What was cut short is no failure: the resolver asks for less at a time, or gives no answer.
        with patch.object(Session, "__init__", return_value=None), \
                patch.object(Session, "call", return_value=(True, {"lines": [{}], "cut": True})):
            watched = decide.Watched()
            watched.call("read", {})
        self.assertFalse(watched.failed)

    def test_endorsements(self):
        """A person's endorsement makes an inference count. So where it points matters, and it is part of the support."""
        radio = "src:[[Radio]] @m1"
        guess = "- [decision] %s leaves at 05:00. #inferred (by:ana 2026-11-01) src:[[Radio]] @m1 (2026-11-01)"
        pine, rowan = (id_of(guess % tree) for tree in ("Pine", "Rowan"))
        root, _, ids = self.ferries([("endorsed", f"Checked. [[Pier#^{pine}]] [[Pier#^0123456789ab]]", 2, radio),
                                     ("endorsed", f"Checked too. [[Pier#^{rowan}]]", 2, radio)])
        with (root / "vaults/org/pier.md").open("a", encoding="utf-8") as note:
            note.write(guess % "Pine" + "\n" + guess % "Rowan" + "\n")
        astray, sound = self.decisions([{"query": tree, "day": NOVEMBER} for tree in ("Pine", "Rowan")], root)
        self.assertEqual([x["id"] for x in astray["current"]], ["org:pier.md#^" + pine])
        self.assertEqual(self.codes(astray["decision"]), {"unresolved_pointer": [ids[0]]})
        self.assertEqual(sound["decision"]["references"], ["org:pier.md#^" + rowan, ids[1], "org:sources/radio.md"])

    def test_endorsement_of_a_change_to_come(self):
        """The question finds a change that starts later. Only its endorsement leads on to what holds until then."""
        tail = "src:[[Radio]] @m1 (2026-11-01)"
        rows, ends, ids = [], [], []
        for now, later in (("Spruce", "Juniper"), ("Alnus", "Rowan")):
            rows.append(f"- [decision] {now} leaves at 05:00. #stated (by:ana 2026-11-01) {tail}")
            rows.append(f"- [supersedes] @effective[2026-11-10,) {later} leaves at 07:00. [[Pier#^{id_of(rows[-1])}]] "
                        f"#inferred (by:ana 2026-11-01) {tail}")
            ends.append(id_of(rows[-1]))
        root, _, ids = self.ferries([
            ("endorsed", f"Checked. [[Pier#^{ends[0]}]] [[Pier#^0123456789ab]]", 2, "src:[[Radio]] @m1"),
            ("endorsed", f"Checked too. [[Pier#^{ends[1]}]]", 2, "src:[[Radio]] @m1")])
        with (root / "vaults/org/pier.md").open("a", encoding="utf-8") as note:
            note.write("\n".join(rows) + "\n")
        astray, sound = self.decisions([{"query": x, "day": NOVEMBER} for x in ("Juniper", "Rowan")], root)
        for answer, held in ((astray, rows[0]), (sound, rows[2])):
            self.assertEqual((answer["state"], [x["id"] for x in answer["current"]]),
                             ("current", ["org:pier.md#^" + id_of(held)]))
        self.assertEqual((astray["decision"]["status"], self.codes(astray["decision"])),
                         ("uncertain", {"unresolved_pointer": [ids[0]]}))
        self.assertEqual(sound["decision"]["status"], "supported")

    def test_every_line_on_the_way_counts(self):
        """A pointer or citation that leads nowhere keeps an answer back on any line that was examined for it."""
        tail, lost = "src:[[Radio]] @m1 (2026-11-01)", "src:[[Nowhere]] @m1 (2026-11-01)"
        by, rows = "(by:ana 2026-11-01)", []

        def write(row):
            rows.append(row)
            return f"[[Pier#^{id_of(row)}]]"
        want = {}
        for fine, tree, other in ((False, "Acacia", "Bamboo"), (True, "Cypress", "Dogwood")):
            # a change to come, and a decision long replaced
            at = write(f"- [decision] {tree} leaves at 05:00. #stated {by} {tail}")
            late = write(f"- [supersedes] @effective[2026-11-10,) {tree} leaves at 07:00. {at} #stated {by} {tail if fine else lost}")
            old = write(f"- [decision] {other} leaves at 05:00. #stated {by} {tail if fine else lost}")
            write(f"- [supersedes] {other} leaves at 07:00. {old} #stated (by:ana 2026-11-02) src:[[Radio]] @m1 (2026-11-02)")
            # an inferred endorsement answers for the line it is about just because a person endorsed it
            pine = write(f"- [decision] Pine {'east' if fine else 'west'} leaves at 05:00. #stated {by} {tail}")
            check = write(f"- [endorsed] Spotcheck {other}. {pine} #inferred {by} {tail}")
            person = write(f"- [endorsed] Checked. {check} {'' if fine else '[[Pier#^0123456789ab]] '}#stated {by} {tail}")
            # an inference counts because a person endorsed it
            guess = write(f"- [decision] Laurel {'east' if fine else 'west'} leaves at 05:00. #inferred {by} {tail}")
            seen = write(f"- [endorsed] Seen. {guess} #stated {by} {tail if fine else lost}")
            want[f"Laurel {'east' if fine else 'west'}"] = fine, seen
            want.update({f"{tree} 05:00": (fine, late), f"{other} 07:00": (fine, old), f"Spotcheck {other}": (fine, person)})
        write(f"- [rule] Acorn leaves at 06:00. #inferred {by} {tail}")   # another matter than the decision
        root, _, _ = self.ferries([("decision", "Acorn leaves at 05:00.", 1, "src:[[Radio]] @m1")])
        with (root / "vaults/org/pier.md").open("a", encoding="utf-8") as note:
            note.write("\n".join(rows) + "\n")
        for (query, (fine, line)), answer in zip(want.items(), self.decisions([{"query": q, "day": NOVEMBER} for q in want], root)):
            with self.subTest(query=query):
                self.assertEqual(answer["state"], "current")
                self.assertEqual((answer["decision"]["status"], self.codes(answer["decision"])),
                                 ("supported", {}) if fine else
                                 ("uncertain", {"unresolved_pointer": ["org:pier.md#^" + line[8:20]]}))
        answer, decision = self.one(root, query="Acorn", day=NOVEMBER)
        self.assertEqual((len(answer["unconfirmed"]), decision["status"]), (1, "supported"))

    def test_an_edit_between_two_readings(self):
        """A change to come that cites nothing is taken out while the resolver reads. It reads again, and the
        decision is about the record as it is then: a line that is gone keeps nothing back, and is not named."""
        tail, by = "src:[[Radio]] @m1 (2026-11-01)", "(by:ana 2026-11-01)"
        now = f"- [decision] Acacia leaves at 05:00. #stated {by} {tail}"
        late = (f"- [supersedes] @effective[2026-11-10,) Acacia leaves at 07:00. [[Pier#^{id_of(now)}]] #stated {by} "
                "src:[[Nowhere]] @m1 (2026-11-01)")
        root, _, _ = self.ferries([("decision", "Acorn leaves at 05:00.", 1, "src:[[Radio]] @m1")])
        with (root / "vaults/org/pier.md").open("a", encoding="utf-8") as note:
            note.write(now + "\n" + late + "\n")
        held, gone = ("org:pier.md#^" + id_of(row) for row in (now, late))
        answer, decision = self.one(root, query="Acacia 05:00", day=NOVEMBER)
        self.assertEqual(([x["id"] for x in answer["current"]], [x["id"] for x in answer["upcoming"]]), ([held], [gone]))
        self.assertEqual((decision["status"], self.codes(decision)), ("uncertain", {"unresolved_pointer": [gone]}))

        editor, log = root.parent / "editor.py", root.parent / "edits.json"
        editor.write_text(EDITOR % (sys.executable, json.dumps([BINARY, "vaults/org/pier.md", late, id_of(late), str(log)])),
                          encoding="utf-8")
        editor.chmod(0o700)
        answer, decision = self.one(root, binary=str(editor), query="Acacia 05:00", day=NOVEMBER)
        runs = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(runs), 2)   # of decide.py and of server.py, each with a copy of its own
        for events in runs:
            edit = events.index(["links", id_of(late), True])   # the line was read and examined, and then taken out
            self.assertEqual([there for _, _, there in events], [True] * (edit + 1) + [False] * (len(events) - edit - 1))
            # and the record was read again without it, twice at least: the line that holds is examined each time
            again = [line for tool, line, _ in events[edit + 1:] if tool == "links"]
            self.assertEqual((again[:2], set(again)), ([id_of(now)] * 2, {id_of(now)}))
        self.assertEqual((answer["state"], [x["id"] for x in answer["current"]], answer["upcoming"]), ("current", [held], []))
        self.assertEqual((decision["status"], decision["answer"], decision["uncertainty"]), ("supported", held, []))
        self.assertEqual(decision["references"], [held, "org:sources/radio.md"])
        self.assertNotIn(id_of(late), json.dumps(answer))
        self.assertIn(late, (root / "vaults/org/pier.md").read_text(encoding="utf-8"))   # the root itself is as it was

    def test_an_endorsement_cites_a_line_that_is_not_there(self):
        """Of a citation of a line the server says that its note is there. Only the links tell whether the line is.
        An inference counts because of its endorsement, so that is examined, and what it cites has to be found."""
        guess = "- [decision] %s leaves at 05:00. #inferred (by:ana 2026-11-01) src:[[Radio]] @m1 (2026-11-01)"
        fact = "- [decision] Sorrel leaves at 05:00. #stated (by:ana 2026-11-01) src:[[Radio]] @m1 (2026-11-01)"
        there, lost = f"src:[[Pier#^{id_of(fact)}]]", "src:[[Radio#^0123456789ab]]"
        # the line of another note than the one named, and the same line in a second note that holds it too
        astray, copy = f"src:[[Radio#^{id_of(fact)}]]", f"src:[[Dock#^{id_of(fact)}]]"
        cited = {"Rowan": lost, "Tansy": f"src:[[Radio]] @m1 {lost}", "Umbel": f"{there} src:[[Pier#^0123456789ab]]",
                 "Vetch": astray,
                 # beside a citation that is found: the links lead to the line once, whichever comes first
                 "Aster": f"{there} {astray}", "Briar": f"{astray} {there}", "Clary": f"{there} {copy} {astray}",
                 "Willow": there, "Yarrow": f"src:[[Radio]] @m1 {there}", "Zinnia": f"{there} {copy}"}
        root, _, ids = self.ferries([("endorsed", f"Checked {tree}. [[Pier#^{id_of(guess % tree)}]]", 2, source)
                                     for tree, source in cited.items()])
        with (root / "vaults/org/pier.md").open("a", encoding="utf-8") as note:
            note.write("".join(guess % tree + "\n" for tree in cited) + fact + "\n")
        (root / "vaults/org/dock.md").write_text("# Dock\n\n" + fact + "\n", encoding="utf-8")
        asked = [{"query": tree + " 05:00", "day": NOVEMBER} for tree in cited]
        answers = [answer for at in range(0, len(asked), 8) for answer in self.decisions(asked[at:at + 8], root)]
        self.assertEqual(len(answers), len(cited))
        for tree, endorsement, answer in zip(cited, ids, answers):
            with self.subTest(tree=tree):
                line, decision = "org:pier.md#^" + id_of(guess % tree), answer["decision"]
                self.assertEqual((answer["state"], [x["id"] for x in answer["current"]]), ("current", [line]))
                self.assertEqual([x["id"] for x in answer["current"][0]["endorsed_by"]], [endorsement])
                if tree in ("Willow", "Yarrow", "Zinnia"):
                    self.assertEqual((decision["status"], decision["answer"], decision["references"]),
                                     ("supported", line, [line, endorsement, "org:sources/radio.md"]))
                else:
                    self.assertEqual((decision["status"], decision["answer"], self.codes(decision)),
                                     ("uncertain", None, {"unresolved_pointer": [endorsement]}))

    def test_nothing_found_is_not_nothing_readable(self):
        cls = test_resolve.Resolve
        cls.setUpClass()
        self.addCleanup(cls.doClassCleanups)
        day = "2026-12-10"
        asked = [{"query": "cobalt", "day": day}, {"query": "cobalt", "vault": "person/alice", "day": day},
                 {"query": "cobalt", "vault": "person/nobody", "day": day}, {"query": "cobalt", "project": "Ledger", "day": day},
                 {"query": "launch date", "project": "Launch", "day": day}, {"query": "queue", "day": day}]
        found, hidden, absent, note, same, cut = (a["decision"] for a in self.decisions(asked, cls.root, test_resolve.BOB))
        self.assertEqual((found["status"], found["uncertainty"]), ("not_found", []))
        self.assertEqual((hidden["status"], self.codes(hidden)), ("uncertain", {"no_vault": []}))
        self.assertEqual(hidden, absent)
        self.assertEqual(self.codes(note), {"no_such_project": []})
        self.assertGreater(len(self.codes(same)["same_name"]), 1)
        self.assertEqual(self.codes(cut), {"partial_coverage": []})
        mine, = self.decisions(asked[:1], cls.root, test_resolve.ALICE)
        self.assertEqual(self.codes(mine["decision"]), {"missing_evidence": [mine["current"][0]["id"]]})
        for word in ("winter", "ledger.md", "person/alice", mine["current"][0]["checksum"]):
            self.assertNotIn(word, json.dumps([found, hidden, note]))

    def wanted(self, case, document, astray, endorsements):
        """All of a case's decision but its question, worked out from its expected lines, their citations and the notes."""
        expect, on = case["expect"], case["on"]
        lines = {name: [document["lines"][x] for x in expect.get(name, [])] for name in LISTS}
        listed = [ident for name in LISTS for ident in lines[name]]
        files = {document["lines"][x]: [c["file"] for c in document["cites"].get(x, [])] for x in expect.get("current", [])}
        endorsed_by = {ident: [end for end, start, ends in endorsements if start and ident in ends and start <= on] for ident in listed}
        codes = {}
        if expect["state"] == "unknown" and expect["reason"] != "no_evidence":
            codes[{"incomplete": "partial_coverage", "damaged_text": "partial_coverage"}.get(expect["reason"], expect["reason"])] = (
                list(expect.get("projects", [])) or listed)
        examined, more = set(), set(listed)   # an endorsement is, whoever wrote it, and those of an endorsement
        while more:
            examined |= more
            more = {end for end, _, ends in endorsements if examined & set(ends)} - examined
        unresolved = astray & examined | {x for x, cited in files.items() if None in cited}
        if unresolved:
            codes["unresolved_pointer"] = unresolved
        # no line of the fixture has a code anchor
        missing = [x for x, cited in files.items() if not any(":sources/" in (file or "") for file in cited)]
        if missing:
            codes["missing_evidence"] = missing
        codes = {code: sorted(idents) for code, idents in codes.items()}
        if expect["state"] == "disputed":
            return "conflict", None, sorted(lines["current"]), codes
        if codes:
            return "uncertain", None, [], codes
        if expect["state"] == "current":
            answer, = lines["current"]
            return "supported", answer, sorted({answer, *endorsed_by[answer], *files[answer]}), codes
        return {"previous": "ended", "unknown": "not_found"}[expect["state"]], None, sorted(lines["previous"]), codes

    def test_every_case_of_the_client(self):
        """The 89 questions of examples/current-answer, whose expected lines and citations know nothing of this server."""
        document = load_cases()
        counts, some = {}, [document["cases"][at:at + 8] for at in range(0, len(document["cases"]), 8)]
        rows = {}
        for note in Path(FIXTURE, "vaults").rglob("*.md"):
            parts = note.relative_to(Path(FIXTURE, "vaults")).parts
            deep = 1 if parts[0] == "org" else 2   # org, or team/<name>
            for row in note.read_text(encoding="utf-8").splitlines():
                rows["/".join(parts[:deep]), "/".join(parts[deep:]), id_of(row)] = row
        named = {"%s:%s#^%s" % key: key for key in rows}
        self.assertLessEqual(set(document["lines"].values()), set(named))

        titles = {}
        for (vault, note, _), row in rows.items():
            if row.startswith("# "):
                titles.setdefault((vault, row[2:]), []).append(note)

        def ends(key, link):
            """What a row points at, or cites: each by the title of its note. None for one that is not there."""
            for title, at in re.findall(link + r"\[\[([^\]#]+)(?:#\^([0-9a-f]{12}))?\]\]", rows[key]):
                note, = titles.get((key[0], title), [None])
                there = note and (key[0], note, at) in rows if at else note
                yield "%s:%s%s" % (key[0], note, at and "#^" + at) if there else None
        kinds = {ident: re.match(r"- \[(\w+)\]", rows[key]) for ident, key in named.items()}
        points = {ident: list(ends(named[ident], "(?<!src:)")) for ident, kind in kinds.items() if kind}
        astray = {ident for ident, to in points.items() if None in [*to, *ends(named[ident], "src:")]
                  or kinds[ident][1] in ("supersedes", "contradiction", "endorsed") and not to}
        self.assertEqual(len(astray), 2)
        endorsements = []   # with the day from which it counts, if a person wrote it. None has an end.
        for ident, to in points.items():
            if kinds[ident][1] == "endorsed":
                by = re.search(r"#stated \(by:(?:alice|bob) ([0-9-]{10})\)", rows[named[ident]])
                endorsements.append((ident, by and by[1], to))
        self.assertEqual([len(endorsements), len([x for x in endorsements if x[1]])], [6, 5])

        def answers(cases):
            asked = [{"day": c["on"], **{k: c[k] for k in ("query", "project", "vault") if k in c}} for c in cases]
            return self.decisions(asked, root, ("--as", document["as"]))
        with fixture_root(BINARY) as root, ThreadPoolExecutor(4) as pool:
            for cases, answered in zip(some, pool.map(answers, some)):
                for case, answer in zip(cases, answered):
                    with self.subTest(case=case["id"]):
                        decision, want = answer["decision"], self.wanted(case, document, astray, endorsements)
                        self.assertEqual((decision["status"], decision["answer"], sorted(decision["references"]),
                                          {code: sorted(idents) for code, idents in self.codes(decision).items()}), want)
                        status = want[0]
                        counts[status] = counts.get(status, 0) + 1
        self.assertEqual(sum(counts.values()), 89)
        print("89 questions:", counts)

    def test_a_question_for_every_reason(self):
        disputes = {"contradiction", "open_objection", "no_replacement"}
        self.assertEqual({decide.CODES.get(r, r) for r in REASONS.keys() - disputes - {"no_evidence"}}
                         | {"cycle", "unresolved_pointer", "missing_evidence"}, set(decide.QUESTIONS))
        for question in decide.QUESTIONS.values():
            self.assertRegex(question, re.compile(r"\?$"))


if __name__ == "__main__":
    unittest.main()
